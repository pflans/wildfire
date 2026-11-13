FROM node:22-slim AS frontend

WORKDIR /frontend

COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci

COPY frontend/ .
RUN npm run build


FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# Playwright's bundled node needs libatomic.so.1, which python:3.12-slim lacks. It must be
# present before `playwright install` runs, so --with-deps can't provide it.
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 \
    && rm -rf /var/lib/apt/lists/*
RUN playwright install --with-deps chromium

# Summit County parcels (~50 MB, too large for git). Docker re-downloads it when the
# object changes. The path matches config.PARCELS_GEOJSON_PATH's default.
ARG PARCELS_URL=https://wildfire-report-393584246683-us-east-2-an.s3.us-east-2.amazonaws.com/Parcels_Summit_County-1708208589039504075.geojson
ADD ${PARCELS_URL} data/Parcels_Summit_County-1708208589039504075.geojson
# Wasatch County parcels (~35 MB, for Deer Crest). The path matches
# config.WASATCH_PARCELS_GEOJSON_PATH's default.
ARG WASATCH_PARCELS_URL=https://wildfire-report-393584246683-us-east-2-an.s3.us-east-2.amazonaws.com/Parcels_Wasatch_-497765299433314507.geojson
ADD ${WASATCH_PARCELS_URL} data/Parcels_Wasatch_-497765299433314507.geojson

COPY . .
COPY --from=frontend /frontend/dist frontend/dist

ARG GIT_SHA=unknown
ARG DEPLOY_TIME=unknown
ENV GIT_SHA=${GIT_SHA}
ENV DEPLOY_TIME=${DEPLOY_TIME}

EXPOSE 5050

# Web process. The job worker runs from the same image as a second container with
# `python -m worker` (see .github/workflows/staging-deploy.yml).
# --preload runs create_app() (and its migrations) once, before forking workers.
CMD ["gunicorn", "--bind", "0.0.0.0:5050", "--workers", "4", "--timeout", "120", \
     "--preload", "--access-logfile", "-", "app:app"]
