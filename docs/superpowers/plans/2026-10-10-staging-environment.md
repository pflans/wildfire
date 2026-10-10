# Staging Environment Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Automatically redeploy a Docker-based staging copy of the Flask app on push to `main`, via the existing self-hosted GitHub Actions runner, and expose the currently-live commit/deploy time on an `/info` route.

**Architecture:** A new `Dockerfile` builds the Flask app (including Playwright/Chromium for PDF export). A new GitHub Actions workflow, running on the existing self-hosted runner, builds that image on every push to `main`, stops the previous `wildfire-staging` container, and starts a new one from a host-local `.env` file. A new `/info` Flask route reads the commit SHA and build timestamp (baked into the image as env vars at build time) so you can always tell what's currently live.

**Tech Stack:** Flask, Docker, GitHub Actions (self-hosted runner), pytest.

**Spec:** `docs/superpowers/specs/2026-10-10-staging-environment-design.md`

## Global Constraints

- Container name: `wildfire-staging`. Image tag: `wildfire-staging:latest`.
- Host port `5051` maps to the container's port `5050`.
- No persistent Docker volumes — `wildfire.db` and `storage/` are ephemeral, recreated every deploy.
- The container runs without Flask debug mode, regardless of local `.flaskenv`.
- Secrets come from a host-local file at `/opt/wildfire-staging/.env` (created manually, once, outside this plan — see "Manual Prerequisite" below). Never committed, never a GitHub secret.
- No automatic rollback on a failed deploy or failed smoke test.
- Base image: `python:3.12-slim`.

## Manual Prerequisite (not a task — do this yourself on the server, any time before or after this plan merges)

Create `/opt/wildfire-staging/.env` on the Proxmox/Portainer host with real values for: `ARCGIS_CLIENT_ID`, `ARCGIS_CLIENT_SECRET`, `ARCGIS_FEATURE_LAYER_URL`, `FLASK_SECRET_KEY`, `AZURE_MAPS_KEY`, `GOOGLE_MAPS_KEY`, `GPXZ_API_KEY`. This requires access to the physical host and cannot be done from this repo/session. Note that, unlike the other six keys, `FLASK_SECRET_KEY` has a code-level default (`config.py`) and won't cause a visible startup error if accidentally omitted — double-check it's actually set to a real random value, not left on the default.

---

### Task 1: `/info` route reporting commit and deploy time

**Files:**
- Modify: `app.py:373-385` (add a view function near the other view functions, register it in the `app.add_url_rule(...)` block)
- Test: `tests/test_app.py`

**Interfaces:**
- Consumes: the existing `client` fixture in `tests/test_app.py:33-39` (a Flask test client backed by a temp SQLite DB).
- Produces: `GET /info` — a plain-text, 200 response with two lines:
  ```
  deployed commit: <value of GIT_SHA env var, default "unknown">
  deployed at: <value of DEPLOY_TIME env var, default "unknown">
  ```
  Later tasks (the Dockerfile and the GitHub Actions workflow) rely on this exact route path and these exact env var names (`GIT_SHA`, `DEPLOY_TIME`).

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_app.py` (near the other route tests; `client` fixture is already defined at the top of the file):

```python
def test_info_route_reports_commit_and_deploy_time(client, monkeypatch):
    monkeypatch.setenv("GIT_SHA", "abc123")
    monkeypatch.setenv("DEPLOY_TIME", "2026-10-10T12:00:00Z")

    resp = client.get("/info")

    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "deployed commit: abc123" in body
    assert "deployed at: 2026-10-10T12:00:00Z" in body


def test_info_route_defaults_to_unknown(client, monkeypatch):
    monkeypatch.delenv("GIT_SHA", raising=False)
    monkeypatch.delenv("DEPLOY_TIME", raising=False)

    resp = client.get("/info")

    body = resp.get_data(as_text=True)
    assert "deployed commit: unknown" in body
    assert "deployed at: unknown" in body
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_app.py -k test_info_route -v`
Expected: FAIL with `404 != 200` (route doesn't exist yet) for both tests.

- [ ] **Step 3: Implement the route**

In `app.py`, add a view function alongside the other view functions (e.g. directly above `def index():` at `app.py:182`):

```python
def info():
    body = (
        f"deployed commit: {os.environ.get('GIT_SHA', 'unknown')}\n"
        f"deployed at: {os.environ.get('DEPLOY_TIME', 'unknown')}\n"
    )
    return body, 200, {"Content-Type": "text/plain"}
```

`os` is already imported at the top of `app.py` — no new import needed.

Then register it in the existing block of `app.add_url_rule(...)` calls at `app.py:378-385`, e.g. right after the `"/"` rule:

```python
app.add_url_rule("/", view_func=index)
app.add_url_rule("/info", view_func=info)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_app.py -k test_info_route -v`
Expected: PASS (2 passed)

- [ ] **Step 5: Run the full test suite to check for regressions**

Run: `pytest`
Expected: all tests pass (same pass count as before, plus the 2 new ones)

- [ ] **Step 6: Commit**

```bash
git add app.py tests/test_app.py
git commit -m "feat: add /info route reporting deployed commit and build time"
```

---

### Task 2: Dockerfile and .dockerignore

**Files:**
- Create: `Dockerfile`
- Create: `.dockerignore`

**Interfaces:**
- Consumes: `/info` route from Task 1 (used here only for local manual verification of the image).
- Produces: a buildable image tagged `wildfire-staging:latest` that Task 3's workflow invokes via `docker build --build-arg GIT_SHA=... --build-arg DEPLOY_TIME=... -t wildfire-staging:latest .` and runs via `docker run ... -p 5051:5050 ...`. The exact build-arg names `GIT_SHA` and `DEPLOY_TIME` must match Task 1's env var names.

- [ ] **Step 1: Write `.dockerignore`**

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

- [ ] **Step 2: Write `Dockerfile`**

```dockerfile
FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN playwright install --with-deps chromium

COPY . .

ARG GIT_SHA=unknown
ARG DEPLOY_TIME=unknown
ENV GIT_SHA=${GIT_SHA}
ENV DEPLOY_TIME=${DEPLOY_TIME}

EXPOSE 5050

CMD ["flask", "run", "--host=0.0.0.0", "--port=5050"]
```

- [ ] **Step 3: Build the image locally**

Run:
```bash
docker build \
  --build-arg GIT_SHA=test-sha-001 \
  --build-arg DEPLOY_TIME=2026-10-10T00:00:00Z \
  -t wildfire-staging:test .
```
Expected: build completes successfully (this will take a few minutes the first time, mostly for the Playwright/Chromium install).

- [ ] **Step 4: Create a throwaway env file for local verification**

```bash
cat > /tmp/test-staging.env <<'EOF'
ARCGIS_CLIENT_ID=test-client-id
ARCGIS_CLIENT_SECRET=test-client-secret
ARCGIS_FEATURE_LAYER_URL=https://example.com/FeatureServer/0
FLASK_SECRET_KEY=test-secret
AZURE_MAPS_KEY=test-azure-maps-key
GOOGLE_MAPS_KEY=test-google-maps-key
GPXZ_API_KEY=test-gpxz-key
EOF
```

- [ ] **Step 5: Run the container and verify `/info`**

```bash
docker run -d --name wildfire-staging-test \
  --env-file /tmp/test-staging.env \
  -p 5051:5050 \
  wildfire-staging:test

sleep 3
curl -s http://localhost:5051/info
```

Expected output:
```
deployed commit: test-sha-001
deployed at: 2026-10-10T00:00:00Z
```

If it doesn't respond, run `docker logs wildfire-staging-test` to see why before proceeding.

- [ ] **Step 6: Clean up the local verification container**

```bash
docker rm -f wildfire-staging-test
rm /tmp/test-staging.env
```

- [ ] **Step 7: Commit**

```bash
git add Dockerfile .dockerignore
git commit -m "feat: add Dockerfile for staging deploys"
```

---

### Task 3: Staging deploy workflow

**Files:**
- Create: `.github/workflows/staging-deploy.yml`

**Interfaces:**
- Consumes: the `Dockerfile` from Task 2 (build-arg names `GIT_SHA`/`DEPLOY_TIME`), and the `/info` route from Task 1 (used as the smoke-test endpoint). Reads the host file `/opt/wildfire-staging/.env` at deploy time (see Manual Prerequisite above) — this file does not need to exist for this task's own verification step, only for a real deploy on the actual runner.

- [ ] **Step 1: Write the workflow file**

Create `.github/workflows/staging-deploy.yml`:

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

- [ ] **Step 2: Verify the YAML is well-formed**

Run:
```bash
python3 -m pip install --quiet pyyaml
python3 -c "import yaml; yaml.safe_load(open('.github/workflows/staging-deploy.yml')); print('valid yaml')"
```
Expected: `valid yaml` printed, no exception.

- [ ] **Step 3: Commit**

```bash
git add .github/workflows/staging-deploy.yml
git commit -m "feat: add self-hosted staging deploy workflow"
```

---

## Final Verification (after all tasks, on the actual server — not part of this repo/session)

Once this plan is merged to `main` and the Manual Prerequisite (`/opt/wildfire-staging/.env`) exists on the server:
1. Push a commit to `main` and watch the "Staging deploy" Action run go green.
2. Load `http://<server-ip>:5051/` — the app renders.
3. Load `http://<server-ip>:5051/info` — commit SHA matches `main`'s latest commit, timestamp is recent.
4. Push a commit with a deliberate build-breaking error, confirm the Action run goes red, and `/info` still shows the *previous* (good) commit rather than erroring.
5. Known limitation: `/generate-report` will likely 500 on a fresh deploy because `config.PARCELS_GEOJSON_PATH` is untracked in git and therefore not present in the built image — this is a separate, pre-existing limitation, not a sign the deploy pipeline is broken.
6. Exercise the PDF export path (the most install-time-expensive part of the image, via Playwright/Chromium): generate a report on staging and hit `/report.pdf` or `/export-report` for it, confirming it returns a real PDF rather than erroring.
