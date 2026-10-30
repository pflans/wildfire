#!/bin/bash
# Runs on an environment's EC2 instance through SSM Run Command, sent by
# .github/workflows/deploy.yml. Replaces the web and worker containers with IMAGE.
# Host layout: docs/aws.md.
set -euo pipefail

: "${ENV_NAME:?}" "${IMAGE:?}" "${GIT_SHA:?}" "${AWS_REGION:?}"

HOST_DIR=/opt/wildfire-$ENV_NAME
WEB=wildfire-$ENV_NAME
WORKER=wildfire-$ENV_NAME-worker
mkdir -p "$HOST_DIR/state"

echo "== Writing .env from /wildfire/$ENV_NAME/"
# Parameters still at Terraform's placeholder value are left out.
umask 077
# shellcheck disable=SC2016  # backticks are a JMESPath literal
aws ssm get-parameters-by-path --region "$AWS_REGION" --path "/wildfire/$ENV_NAME/" \
  --with-decryption --query 'Parameters[?Value!=`unset`].[Name,Value]' --output text \
  | awk -F'\t' '{ name = $1; sub(/.*\//, "", name); print name "=" $2 }' > "$HOST_DIR/.env.new"
mv "$HOST_DIR/.env.new" "$HOST_DIR/.env"
umask 022
echo "$(wc -l < "$HOST_DIR/.env") variables set"

echo "== Pulling $IMAGE"
aws ecr get-login-password --region "$AWS_REGION" \
  | docker login --username AWS --password-stdin "${IMAGE%%/*}"
docker pull -q "$IMAGE"

echo "== Backing up the database"
# Images built before scripts/backup_db.py existed cannot run it.
if docker run --rm "$IMAGE" test -f scripts/backup_db.py; then
  docker run --rm -v "$HOST_DIR/state:/var/lib/wildfire" "$IMAGE" \
    python scripts/backup_db.py --db /var/lib/wildfire/wildfire.db \
      --dest /var/lib/wildfire/backups --keep 14
else
  echo "scripts/backup_db.py is not in this image; skipped"
fi

echo "== Replacing containers"
# The worker finishes or abandons its current job on SIGTERM; an abandoned job is
# requeued by the next worker's stale-job sweep.
docker stop -t 60 "$WORKER" 2>/dev/null || true
docker rm -f "$WORKER" "$WEB" 2>/dev/null || true
common=(
  --env-file "$HOST_DIR/.env"
  -e DATABASE=/var/lib/wildfire/wildfire.db
  -e STORAGE_DIR=/var/lib/wildfire/storage
  -v "$HOST_DIR/state:/var/lib/wildfire"
  --restart unless-stopped
  --log-opt max-size=10m --log-opt max-file=5
)
# Published on localhost only until the Caddy auth gate (#197) is in front of it.
docker run -d --name "$WEB" "${common[@]}" -p 127.0.0.1:5050:5050 "$IMAGE"
docker run -d --name "$WORKER" "${common[@]}" "$IMAGE" python -m worker
docker image prune -af > /dev/null

echo "== Checking $WEB is up"
for _ in $(seq 1 30); do
  if curl -sf http://localhost:5050/api/v1/health > /dev/null \
      && curl -sf http://localhost:5050/info | grep -q "deployed commit: $GIT_SHA" \
      && [ "$(docker inspect -f '{{.State.Running}}' "$WORKER")" = true ]; then
    curl -s http://localhost:5050/info
    echo "web and worker are up"
    exit 0
  fi
  sleep 2
done
echo "$WEB did not come up; container logs:"
docker logs --tail 100 "$WEB" 2>&1 || true
docker logs --tail 100 "$WORKER" 2>&1 || true
exit 1
