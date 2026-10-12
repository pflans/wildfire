# Staging

Every push to `main` deploys to staging with `.github/workflows/staging-deploy.yml`, on a
self-hosted GitHub Actions runner that has Docker. The app is served at port 5051 on that host.

## What runs

Two containers from the same image (`wildfire-staging:latest`):

| Container | Command | Purpose |
|---|---|---|
| `wildfire-staging` | `gunicorn ... app:app` (the image's default) | Web app and API, published on host port 5051 |
| `wildfire-staging-worker` | `python -m worker` | Runs queued jobs: batch sync, report generation, summary sheets |

Both use `--restart unless-stopped`, read the same env file, and share the same mounted
directories. SQLite handles the concurrent access; both run on the same host.

## Host setup (one time)

Everything lives under `/opt/wildfire-staging` on the runner host:

```
/opt/wildfire-staging/
  .env                     # app secrets, passed with --env-file
  parcels/
    Parcels_Summit_County-1708208589039504075.geojson
  state/                   # created by Docker on the first deploy if missing
    wildfire.db            # DATABASE
    storage/               # STORAGE_DIR (report versions, maps, photos, summary sheets)
    backups/               # database backups, one per deploy
```

1. Create `.env` with the variables from the README's Setup section (`ARCGIS_*`,
   `AZURE_MAPS_KEY`, `GOOGLE_MAPS_KEY`, `GPXZ_API_KEY`, `FLASK_SECRET_KEY`), plus
   `WILDWOODRISK_CLIENT_ID` and `WILDWOODRISK_CLIENT_SECRET` for the Eagle Cove import.
   Do not set `DATABASE`, `STORAGE_DIR` or `PARCELS_GEOJSON_PATH` there; the workflow
   sets them to the mounted paths and overrides the env file.
2. Copy the Summit County parcel file (see "Parcel data" in the README) to
   `/opt/wildfire-staging/parcels/`. It is too large for git and is not in the image.
   It is mounted read-only at `/app/data/parcels`.

The deploy fails at "Check host setup" if `.env` or the parcel file is missing.

## Deploy steps

1. Check that `.env` and the parcel file exist.
2. Build the image.
3. Back up the database (see below).
4. Stop the worker (60 s grace period), remove both containers, and start new ones.
   A job that was running is requeued by the new worker's stale-job sweep.
5. Smoke test: `/api/v1/health` and `/info` respond, and the worker container is running.

`state/` is a host directory, so the database and report files survive every redeploy.

## Backups

Before each deploy, `scripts/backup_db.py` copies `state/wildfire.db` to
`state/backups/wildfire-<UTC timestamp>.db` with SQLite's online backup API, and keeps the
14 newest. To take one by hand while the app runs:

```bash
docker exec wildfire-staging python scripts/backup_db.py \
  --db /var/lib/wildfire/wildfire.db --dest /var/lib/wildfire/backups
```

To restore, stop both containers, copy a backup over `state/wildfire.db` (and delete any
`wildfire.db-wal` and `wildfire.db-shm` next to it), then start them again with
`docker start wildfire-staging wildfire-staging-worker`.

The backups are on the same disk as the database, so they protect against bad deploys and
mistakes, not disk loss. `state/storage/` is not backed up by the deploy; reports can be
regenerated from the database, but copy `state/` off the host if older report versions
must be kept.

## Logs

```bash
docker logs -f wildfire-staging          # gunicorn access and error log
docker logs -f wildfire-staging-worker   # job claims, failures and retries
```

Docker keeps up to 5 log files of 10 MB per container. There is no error monitoring or
auth yet.
