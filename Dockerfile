# One image for the free single-service deployment: Caddy, Next.js, FastAPI and the worker.
# Build from the repository root:  docker build -t parakh .
# No secret is read at build time; configuration arrives as environment variables at run time.

FROM python:3.12-slim-bookworm AS backend
RUN pip install --no-cache-dir uv==0.9.26
WORKDIR /app/backend
COPY backend/pyproject.toml backend/uv.lock ./
RUN UV_PYTHON_DOWNLOADS=never uv sync --frozen --no-dev --no-install-project
COPY backend/app ./app
# contracts/ is not in git, so it is generated from the API models (deterministic).
RUN .venv/bin/python -m app.export_contracts

FROM node:24-bookworm-slim AS web
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend ./
COPY --from=backend /app/contracts /app/contracts
ENV NEXT_TELEMETRY_DISABLED=1 NEXT_STANDALONE=1
RUN npm run build && npm run check:prod \
 && mkdir -p /out && cp -r .next/standalone/. /out/ \
 && cp -r public /out/frontend/ && cp -r .next/static /out/frontend/.next/

FROM caddy:2.10.2-alpine AS caddy
# A plain copy drops the file capability, which some hosts refuse to execute as a normal user.
RUN cp /usr/bin/caddy /caddy

FROM python:3.12-slim-bookworm
COPY --from=caddy /caddy /usr/local/bin/caddy
COPY --from=web /usr/local/bin/node /usr/local/bin/node
WORKDIR /app
COPY --from=backend /app/backend/.venv ./backend/.venv
COPY backend/app ./backend/app
COPY --from=web /out ./web
COPY infra/Caddyfile infra/start.sh ./infra/
# Also strips CRLF, in case the files were checked out on Windows.
RUN sed -i 's/\r$//' infra/start.sh infra/Caddyfile && useradd --system --uid 10001 app
USER app
ENV PATH=/app/backend/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 MALLOC_ARENA_MAX=2 \
    NODE_ENV=production NODE_OPTIONS=--max-old-space-size=96 NEXT_TELEMETRY_DISABLED=1 \
    XDG_CONFIG_HOME=/tmp XDG_DATA_HOME=/tmp \
    MONGODB_MAX_POOL=8 PROVIDER_MAX_CONNECTIONS=8 \
    PORT=10000
EXPOSE 10000
CMD ["bash", "/app/infra/start.sh"]
