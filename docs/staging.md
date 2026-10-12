# Staging

Every push to `main` redeploys staging on the self-hosted runner host
(`.github/workflows/staging-deploy.yml`). Staging is at `http://<server-ip>:5051/`, and
`http://<server-ip>:5051/info` shows the deployed commit and time.

## Containers

Both containers run the `wildfire-staging:latest` image with the same `.env` and data volume.

| Container | Command | Role |
|---|---|---|
| `wildfire-staging` | `gunicorn app:app` (image default) | Web app and API, host port 5051 |
| `wildfire-staging-worker` | `python -m worker` | Runs queued jobs: batch sync, report generation, summary sheets |

Logs: `docker logs -f wildfire-staging` and `docker logs -f wildfire-staging-worker`.
Gunicorn writes an access log line per request; the worker logs each job failure with
its traceback.

## Data

The named Docker volume `wildfire-staging-data` is mounted at `/data` in both containers
and survives redeploys:

- `/data/wildfire.db`: the SQLite database (`DATABASE`).
- `/data/storage/`: report images and summary sheets (`STORAGE_DIR`).
- `/data/parcels/Parcels_Summit_County.geojson`: the Summit County parcels
  (`PARCELS_GEOJSON_PATH`). The file is too large for git, so the first deploy downloads it
  from UGRC's public `Parcels_Summit` layer with `scripts/fetch_parcels.py`. Later deploys
  reuse it. To refresh it, delete the file from the volume and redeploy.

The workflow sets these three paths with `-e`, which overrides any `DATABASE` line in the
`.env` file.

## Backups

Before it replaces the containers, each deploy runs `scripts/backup.py`. The script writes
`/opt/wildfire-staging/backups/wildfire-<UTC time>.tar.gz` with the database and the
storage directory, and keeps the newest 14 archives.

To restore an archive:

```bash
docker stop wildfire-staging wildfire-staging-worker
docker run --rm -v wildfire-staging-data:/data -v /opt/wildfire-staging/backups:/backups \
  wildfire-staging:latest tar -xzf /backups/wildfire-<time>.tar.gz -C /data
docker start wildfire-staging wildfire-staging-worker
```

## Deploy steps

1. Build the image.
2. Download the parcel data into the volume if it is missing.
3. Smoke test on a throwaway stack: start a web and a worker container with an empty
   database on a private network, then run `scripts/smoke_test.py`. The script creates the
   Eagle Cove batch, waits for its sync, generates the first report and downloads its PDF.
   The live containers are still running. If this step fails, the deploy stops and the
   workflow prints the smoke stack's logs.
4. Back up the live data.
5. Replace the live web and worker containers.
6. Check that `/info` responds and the worker container is running.

The smoke test uses its own database because an Eagle Cove property can only be in one
batch. A new Eagle Cove batch on the live database would have no reports. The smoke test
calls the real ArcGIS, imagery and elevation services, so an outage of one of them stops
the deploy. Rerun the workflow when the service is back.

## One-time host setup

Create `/opt/wildfire-staging/.env` with the keys that `config.py` reads:
`ARCGIS_CLIENT_ID`, `ARCGIS_CLIENT_SECRET`, `ARCGIS_FEATURE_LAYER_URL`, `FLASK_SECRET_KEY`,
`AZURE_MAPS_KEY`, `GOOGLE_MAPS_KEY` and `GPXZ_API_KEY`. Also add
`WILDWOODRISK_CLIENT_ID` and `WILDWOODRISK_CLIENT_SECRET`; the Eagle Cove batch sync needs
them. Docker creates the volume and the backups directory on the first deploy.

## Not covered yet

- Authentication. Staging is open to anyone on the LAN until #12.
- Error monitoring and alerts. Check the container logs.
- Off-host backups. The archives are on the same host as the volume.
