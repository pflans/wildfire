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
RUN playwright install --with-deps chromium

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
