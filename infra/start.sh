#!/usr/bin/env bash
# Runs the four processes of the single container. If any one exits, the rest are stopped and the
# container exits with an error so the host restarts it. On SIGTERM the API drains its live
# sockets while Caddy is still routing them, then the router and web server stop.
set -u
APP_DIR="${APP_DIR:-/app}"
DRAIN_S="${DRAIN_S:-18}"   # must stay under the host's shutdown delay (Render: 30 s)

echo "starting build=${RENDER_GIT_COMMIT:-local}"

cd "$APP_DIR/backend" || exit 1
uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log \
  --proxy-headers --forwarded-allow-ips 127.0.0.1 \
  --timeout-graceful-shutdown "$((DRAIN_S - 5))" &
api=$!
python -m app.worker &
worker=$!
(cd "$APP_DIR/web/frontend" && HOSTNAME=127.0.0.1 PORT=3000 exec node server.js) &
web=$!
caddy run --config "$APP_DIR/infra/Caddyfile" --adapter caddyfile &
edge=$!

stop() {  # stop "$@" politely, then by force after DRAIN_S
  kill -TERM "$@" 2>/dev/null
  (sleep "$DRAIN_S"; kill -KILL "$@" 2>/dev/null) &
  local watchdog=$!
  wait "$@" 2>/dev/null
  kill "$watchdog" 2>/dev/null
}

asked=
trap 'asked=1' TERM INT
wait -n "$api" "$worker" "$web" "$edge"
code=$?

if [ -n "$asked" ]; then
  echo "stopping: draining"
  code=0
else
  echo "a process exited (status $code); stopping the container" >&2
  code=1
fi
trap '' TERM INT
# A grading job cut off here is claimed again once its lease expires.
stop "$api" "$worker"
stop "$edge" "$web"
exit "$code"
