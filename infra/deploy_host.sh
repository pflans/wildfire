#!/bin/bash
# Runs on an environment's EC2 instance through SSM Run Command, sent by
# .github/workflows/deploy.yml. Replaces the web and worker containers with IMAGE, and
# the Caddy container that puts a login and HTTPS in front of the web container.
# Host layout: docs/aws.md.
set -euo pipefail

: "${ENV_NAME:?}" "${IMAGE:?}" "${GIT_SHA:?}" "${AWS_REGION:?}"

HOST_DIR=/opt/wildfire-$ENV_NAME
WEB=wildfire-$ENV_NAME
WORKER=wildfire-$ENV_NAME-worker
CADDY=wildfire-$ENV_NAME-caddy
CADDY_IMAGE=caddy:2.11
NETWORK=wildfire-$ENV_NAME
mkdir -p "$HOST_DIR/state/caddy" "$HOST_DIR/caddy"

echo "== Writing .env from /wildfire/$ENV_NAME/"
# Parameters still at Terraform's placeholder value are left out. The caddy/ parameters
# are one level down, so this non-recursive read skips them.
umask 077
# shellcheck disable=SC2016  # backticks are a JMESPath literal
aws ssm get-parameters-by-path --region "$AWS_REGION" --path "/wildfire/$ENV_NAME/" \
  --with-decryption --query 'Parameters[?Value!=`unset`].[Name,Value]' --output text \
  | awk -F'\t' '{ name = $1; sub(/.*\//, "", name); print name "=" $2 }' > "$HOST_DIR/.env.new"
mv "$HOST_DIR/.env.new" "$HOST_DIR/.env"
umask 022
echo "$(wc -l < "$HOST_DIR/.env") variables set"

echo "== Pulling $IMAGE and $CADDY_IMAGE"
aws ecr get-login-password --region "$AWS_REGION" \
  | docker login --username AWS --password-stdin "${IMAGE%%/*}"
docker pull -q "$IMAGE"
docker pull -q "$CADDY_IMAGE"

echo "== Writing the Caddyfile from /wildfire/$ENV_NAME/caddy/"
DOMAIN=$(aws ssm get-parameter --region "$AWS_REGION" \
  --name "/wildfire/$ENV_NAME/caddy/SITE_DOMAIN" --query Parameter.Value --output text)
# One SecureString per user, /wildfire/<env>/caddy/users/<name>, holding a bcrypt hash.
users=$(aws ssm get-parameters-by-path --region "$AWS_REGION" \
  --path "/wildfire/$ENV_NAME/caddy/users/" --with-decryption \
  --query 'Parameters[].[Name,Value]' --output text \
  | awk -F'\t' '{ name = $1; sub(/.*\//, "", name); print "\t\t" name " " $2 }')
if [ -z "$users" ]; then
  echo "no users under /wildfire/$ENV_NAME/caddy/users/; add one as in docs/aws.md"
  exit 1
fi
umask 077
# X-Remote-User replaces any value the client sent, so the app can trust it (#55).
# /api/v1/health is the one path without a login, so an external monitor can probe it. It
# returns only a status and the schema version, and ignores X-Remote-User.
cat > "$HOST_DIR/caddy/Caddyfile.new" <<EOF
$DOMAIN {
	handle /api/v1/health {
		reverse_proxy $WEB:5050
	}
	handle {
		basic_auth {
$users
		}
		reverse_proxy $WEB:5050 {
			header_up X-Remote-User {http.auth.user.id}
		}
	}
}
EOF
umask 022
docker run --rm -v "$HOST_DIR/caddy:/etc/caddy:ro" "$CADDY_IMAGE" \
  caddy validate --adapter caddyfile --config /etc/caddy/Caddyfile.new
mv "$HOST_DIR/caddy/Caddyfile.new" "$HOST_DIR/caddy/Caddyfile"
echo "$DOMAIN with $(echo "$users" | wc -l) users"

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
docker rm -f "$WORKER" "$WEB" "$CADDY" 2>/dev/null || true
docker network inspect "$NETWORK" > /dev/null 2>&1 || docker network create "$NETWORK"
common=(
  --env-file "$HOST_DIR/.env"
  -e DATABASE=/var/lib/wildfire/wildfire.db
  -e STORAGE_DIR=/var/lib/wildfire/storage
  -v "$HOST_DIR/state:/var/lib/wildfire"
  --restart unless-stopped
  --log-opt max-size=10m --log-opt max-file=5
)
# No published port: the web container is reached only through Caddy.
docker run -d --name "$WEB" "${common[@]}" --network "$NETWORK" "$IMAGE"
docker run -d --name "$WORKER" "${common[@]}" "$IMAGE" python -m worker
# Certificates and the ACME account are kept on the state volume, so a redeploy or a new
# instance does not request new certificates.
docker run -d --name "$CADDY" --network "$NETWORK" \
  -p 80:80 -p 443:443 \
  -v "$HOST_DIR/caddy:/etc/caddy:ro" \
  -v "$HOST_DIR/state/caddy/data:/data" -v "$HOST_DIR/state/caddy/config:/config" \
  --restart unless-stopped --log-opt max-size=10m --log-opt max-file=5 \
  "$CADDY_IMAGE"
docker image prune -af > /dev/null

# The web port is not published, so fetch from inside the container.
web_get() {
  docker exec "$WEB" python -c 'import sys, urllib.request
sys.stdout.write(urllib.request.urlopen(sys.argv[1], timeout=5).read().decode())' \
    "http://localhost:5050$1" 2>/dev/null
}

echo "== Checking $WEB and $CADDY are up"
for _ in $(seq 1 30); do
  if web_get /api/v1/health > /dev/null \
      && web_get /info | grep -q "deployed commit: $GIT_SHA" \
      && [ "$(docker inspect -f '{{.State.Running}}' "$WORKER")" = true ] \
      && [ "$(curl -s -o /dev/null -w '%{http_code}' -H "Host: $DOMAIN" http://localhost/)" = 308 ]; then
    web_get /info
    echo "web, worker and Caddy are up"
    # Not a failure: the first certificate needs DNS pointing here and can take a minute.
    https_code=$(curl -s -o /dev/null -w '%{http_code}' --resolve "$DOMAIN:443:127.0.0.1" \
      "https://$DOMAIN/") || true
    echo "https://$DOMAIN/ without a login: $https_code (expect 401; 000 means no certificate yet)"
    exit 0
  fi
  sleep 2
done
echo "$WEB did not come up; container logs:"
docker logs --tail 100 "$WEB" 2>&1 || true
docker logs --tail 100 "$WORKER" 2>&1 || true
docker logs --tail 100 "$CADDY" 2>&1 || true
exit 1
