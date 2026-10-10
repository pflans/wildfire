# Staging Environment Design

## Goal

Automatically redeploy a staging copy of the Flask app on a local server
whenever `main` is pushed, with no manual `git pull` step, and make it
possible to tell which commit is currently live on staging.

## Context

The repo already has a self-hosted GitHub Actions runner on a local
server (Proxmox host, Docker managed via Portainer). This is proven
working today: `.github/workflows/agent-pickup.yml` runs
`runs-on: self-hosted` and execs directly into a `paseo` container via
`docker exec`, which means the runner process already has Docker socket
access on the host without `sudo`.

Staging does not need durable data: persistence of `wildfire.db` /
`storage/` across deploys is explicitly not required. Each deploy starts
fresh; whoever wants data in staging triggers `/sync` manually afterward,
the same way they would on a fresh local checkout. Note that `/sync`
only populates ArcGIS feature records into `wildfire.db` — it does not
produce the parcels GeoJSON file that `/generate-report` depends on
(`config.PARCELS_GEOJSON_PATH`, which defaults to a path that is
untracked in git and therefore absent from both a fresh checkout and the
built image). As a result, `/generate-report` will fail on a fresh
staging deploy for a reason unrelated to the deploy pipeline itself;
supplying that file to staging is out of scope for this plan.

## Decisions

- **Trigger:** push to `main` (not a separate staging branch, not manual
  dispatch).
- **Run method:** Docker container on the same host as the self-hosted
  runner, built and swapped by a GitHub Actions workflow — not a
  webhook listener (would need inbound exposure the runner already
  avoids) and not a polling/cron script (adds latency, duplicates what
  push-triggered Actions gives for free).
- **Persistence:** none. No Docker volume for `wildfire.db` or
  `storage/`; both live inside the ephemeral container and are
  recreated on every deploy. `db.init_db()` (already called at
  `app.py:373`) creates the schema fresh on container startup, same as
  any new checkout.
- **Secrets:** a `.env` file at a fixed host path
  (`/opt/wildfire-staging/.env`), created once manually by the user with
  real API keys (`ARCGIS_CLIENT_ID`, `ARCGIS_CLIENT_SECRET`,
  `ARCGIS_FEATURE_LAYER_URL`, `FLASK_SECRET_KEY`, `AZURE_MAPS_KEY`,
  `GOOGLE_MAPS_KEY`, `GPXZ_API_KEY`). Never stored in GitHub, never
  committed. The deploy workflow passes this file to the container via
  `--env-file`.
- **Access:** direct port on the LAN — host port `5051` mapped to the
  container's `5050` (no reverse proxy, no hostname).
- **Naming:** container name `wildfire-staging`, image tag
  `wildfire-staging:latest`.
- **No automatic rollback.** If a deploy breaks staging, the fix is to
  push another commit to `main`. Keeping a previous image/container
  around to auto-revert to is deliberately out of scope given staging's
  low stakes.
- **Debug mode off in the container.** Local dev's `.flaskenv` sets
  `FLASK_DEBUG=1`; staging is reachable on the LAN, so the container's
  `CMD` runs `flask run` explicitly without that flag.

## Components

### 1. `Dockerfile` (new, repo root)

- Base image: `python:3.12-slim` (matches the Python version
  `report-preview.yml` already uses in CI).
- `COPY requirements.txt .` then `pip install -r requirements.txt`.
- `playwright install --with-deps chromium` — required at runtime by
  `pdf_export.py` for headless PDF rendering, same as the
  `report-preview.yml` workflow already installs for CI.
- `COPY . .` (after dependency install, so dependency layers cache
  across commits that don't touch `requirements.txt`).
- Two build args baked in as env vars for the `/info` endpoint (see
  Component 3):
  ```dockerfile
  ARG GIT_SHA=unknown
  ARG DEPLOY_TIME=unknown
  ENV GIT_SHA=${GIT_SHA}
  ENV DEPLOY_TIME=${DEPLOY_TIME}
  ```
- `CMD ["flask", "run", "--host=0.0.0.0", "--port=5050"]` — debug
  mode intentionally not enabled.
- `EXPOSE 5050`.

### 2. `.dockerignore` (new, repo root)

Excludes everything not needed in the image, to keep the build fast and
avoid baking in local data:

```
venv/
.git/
.github/
wildfire.db
storage/
data/*.geojson
docs/
tests/
.claude/
.superpowers/
__pycache__/
.pytest_cache/
*.pyc
```

### 3. `/info` route (modify `app.py`)

Add a view function and route registration following the existing
pattern (`app.add_url_rule(...)` calls already at `app.py:378-385`):

```python
def info():
    return (
        f"deployed commit: {os.environ.get('GIT_SHA', 'unknown')}\n"
        f"deployed at: {os.environ.get('DEPLOY_TIME', 'unknown')}\n"
    ), 200, {"Content-Type": "text/plain"}
```

```python
app.add_url_rule("/info", view_func=info)
```

`os` is already imported at the top of `app.py`. Outside a deployed
container (e.g. local dev), `GIT_SHA`/`DEPLOY_TIME` are unset, so the
route prints `unknown` for both — harmless, not gated behind any flag.

This lets you load `http://<server-ip>:5051/info` at any time to see
exactly which commit and deploy time is currently live, independent of
whether the most recent deploy attempt succeeded — useful for spotting
a stale deploy after a build failure (see Error Handling below).

### 4. `.github/workflows/staging-deploy.yml` (new)

Mirrors the trigger style of the existing `report-preview.yml`
(`push: branches: [main]`), but runs on the self-hosted runner instead
of `ubuntu-latest`:

```yaml
name: Staging deploy

on:
  push:
    branches: [main]

concurrency:
  group: staging-deploy
  cancel-in-progress: true

jobs:
  deploy:
    runs-on: self-hosted
    steps:
      - uses: actions/checkout@v4

      - name: Build image
        run: |
          docker build \
            --build-arg GIT_SHA=${{ github.sha }} \
            --build-arg DEPLOY_TIME=$(date -u +%Y-%m-%dT%H:%M:%SZ) \
            -t wildfire-staging:latest .

      - name: Replace running container
        run: |
          docker rm -f wildfire-staging || true
          docker run -d \
            --name wildfire-staging \
            --env-file /opt/wildfire-staging/.env \
            -p 5051:5050 \
            --restart unless-stopped \
            wildfire-staging:latest

      - name: Smoke test
        run: |
          for i in $(seq 1 10); do
            if curl -sf http://localhost:5051/info > /dev/null; then
              echo "staging is up"
              exit 0
            fi
            sleep 2
          done
          echo "staging did not come up; container logs:"
          docker logs wildfire-staging
          exit 1
```

## Data Flow

1. A commit is pushed to (or merged into) `main`.
2. GitHub notifies the self-hosted runner, which picks up the
   `staging-deploy` workflow.
3. The runner checks out the new commit and runs `docker build`,
   baking in the commit SHA and build timestamp.
4. **If the build fails**, the workflow stops here. The previous
   `wildfire-staging` container is untouched and keeps serving the last
   successfully deployed commit — nobody loses a working staging site
   over a broken build. `/info` on the still-running container will
   show the *previous* commit, which is how you'd notice the deploy is
   stale.
5. **If the build succeeds**, the old container is removed and a new
   one is started from the new image, with the host `.env` file and
   port mapping.
6. The smoke-test step polls `/info` for up to ~20 seconds. If the new
   container never responds, the workflow fails and prints
   `docker logs wildfire-staging` into the run output for debugging.
   At this point the *old* container is already gone, so staging is
   down until the next successful push — an accepted tradeoff given
   staging's low stakes (no automatic rollback, per Decisions above).
7. The new container starts with an empty SQLite DB; `db.init_db()`
   creates the schema on startup. No feature data is present until
   someone hits `/sync`.

## One-Time Manual Server Setup (not automated by this spec)

Done once, by hand, on the Proxmox/Portainer host:

1. Create `/opt/wildfire-staging/.env` with real values for
   `ARCGIS_CLIENT_ID`, `ARCGIS_CLIENT_SECRET`, `ARCGIS_FEATURE_LAYER_URL`,
   `FLASK_SECRET_KEY`, `AZURE_MAPS_KEY`, `GOOGLE_MAPS_KEY`,
   `GPXZ_API_KEY` (the env vars `config.py` requires via
   `os.environ[...]` with no default).
2. Confirm the self-hosted runner's user can read that file and talk to
   the Docker daemon — already implied by `agent-pickup.yml` working
   today on the same runner.

## Testing Plan

This is infrastructure, not application logic, so there are no new
unit tests. Verification is behavioral:

- Push a commit to `main`, watch the `Staging deploy` Action run green.
- Load `http://<server-ip>:5051/` and confirm the app renders.
- Load `http://<server-ip>:5051/info` and confirm the commit SHA
  matches `main`'s latest commit, and the timestamp is recent.
- Deliberately push a commit that breaks the build (e.g. a syntax
  error) and confirm: the workflow run goes red, and
  `http://<server-ip>:5051/info` still shows the *previous* (good)
  commit rather than erroring.

## Out of Scope

- Zero-downtime / blue-green deploys.
- Automatic rollback on failed smoke test.
- Persistent staging data across deploys.
- Reverse proxy / hostname-based access.
- GitHub-stored secrets for the staging API keys.
