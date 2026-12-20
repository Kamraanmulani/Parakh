# Parakh - AI Voice Interviewer

## Run locally

```powershell
.\run-local.ps1
```

## Deploy (free plans)

One Docker web service on Render (Singapore) runs Caddy, Next.js, FastAPI and the worker, with a
MongoDB Atlas free cluster. Nothing here needs a paid plan.

1. Atlas: create a free cluster in Singapore and a database user with `readWrite` and `dbAdmin` on
   `gnani_interviewer`.
2. From this machine, run `.\infra\bootstrap-atlas.ps1` once to create the collections, the preset
   roles and your reviewer sign-in.
3. Render: New, Web Service, this repository, language Docker, region Singapore, instance type Free,
   health check path `/api/v1/health/live`. Add the variables listed in `infra/render.yaml`.
4. Add the service's outbound IP ranges (Connect, Outbound tab) to Atlas Network Access.

Free-plan limits: the service sleeps after 15 idle minutes and takes about a minute to wake,
it has 512 MB of memory and a fraction of a CPU, and there is exactly one instance. While it
sleeps, scoring and transcript deletion wait until the next visit. Running everything in one
container trades failure isolation and independent scaling for zero cost.

