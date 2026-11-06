# AWS environments

The AWS test environment (and later prod, #156) is deployed by hand with
`.github/workflows/deploy.yml`. The Terraform that creates each environment is in `infra/`
(see `infra/README.md`). The self-hosted staging server (`docs/staging.md`) is separate and
still deploys every push to `main`.

| | test | production |
|---|---|---|
| URL | `https://test.wildfire.patfm.com` | set in `prod.tfvars` (#156) |
| GitHub environment | `test` | `production` |
| Terraform environment | `test` | `prod` |
| Instance (`Name` tag) | `wildfire-test` | `wildfire-prod` |
| Deploy role | `wildfire-test-deploy` | `wildfire-prod-deploy` |
| Secrets | `/wildfire/test/` | `/wildfire/prod/` |
| Approval | none | required reviewers (#158) |

## What runs

Two containers from the same image, as on staging, behind Caddy:

| Container | Command | Purpose |
|---|---|---|
| `wildfire-<env>` | `gunicorn ... app:app` (the image's default) | Web app and API, on port 5050 of the `wildfire-<env>` Docker network |
| `wildfire-<env>-worker` | `python -m worker` | Queued jobs: project sync, report generation, summary sheets |
| `wildfire-<env>-caddy` | `caddy:2.11` | HTTPS on ports 80 and 443, login, proxy to the web container |

The web container publishes no port; every request goes through Caddy. Caddy gets a Let's
Encrypt certificate for the environment's domain, redirects HTTP to HTTPS, and asks for a
user name and password (HTTP basic auth) on every path, `/files/*` included, except
`/api/v1/health`, which is open so an external monitor can probe it (it returns only a status
and the schema version). Caddy passes the signed-in user to the app in the `X-Remote-User`
header, replacing any value the client sent.

Host layout:

```
/opt/wildfire-<env>/
  .env              # written from Parameter Store on every deploy
  caddy/Caddyfile   # written from Parameter Store on every deploy (mode 600)
  state/            # separate EBS volume, survives redeploys and instance replacement
    wildfire.db     # DATABASE
    storage/        # STORAGE_DIR
    backups/        # database backups, one per deploy, 14 kept
    caddy/          # Caddy's certificates and ACME account, so redeploys reuse them
```

## Secrets

App secrets are SecureString parameters under `/wildfire/<env>/`. Set them as described in
`infra/README.md`, step 4. Each deploy writes every parameter whose value is not `unset` to
`.env` (mode 600), using the last part of the name as the variable name. To change a
secret, update the parameter and redeploy. Do not set `DATABASE` or `STORAGE_DIR`; the
deploy sets them to the mounted paths.

Caddy's settings are one level down, under `/wildfire/<env>/caddy/`, so they are not
copied into `.env`:

| Parameter | Set by |
|---|---|
| `/wildfire/<env>/caddy/SITE_DOMAIN` | Terraform, from `site_domain` in the environment's tfvars |
| `/wildfire/<env>/caddy/users/<name>` | hand, one SecureString per user (below) |

## DNS

The domain's DNS is in Cloudflare. Once per environment, after `terraform apply`, add an
`A` record for the environment's host name (`test.wildfire` in the `patfm.com` zone) with
the value of `terraform output -raw public_ip`. Set its proxy status to **DNS only** (grey
cloud). Caddy answers the Let's Encrypt HTTP challenge itself, which fails behind
Cloudflare's proxy.

Caddy requests the certificate when it starts, so a deploy before the record resolves still
succeeds but serves no valid certificate yet. Caddy keeps retrying; nothing needs to be
redeployed once DNS is in place. Check with `curl -I https://test.wildfire.patfm.com`,
which should return `401`.

## Users

Every request needs a user name and password. Each user is a SecureString parameter holding
a bcrypt hash of the password; no password or hash is in git. The deploy fails if the
environment has no users.

To add a user, or change their password:

```bash
# Prompts for the password twice and prints its bcrypt hash
docker run --rm -it caddy:2.11 caddy hash-password
# Paste the hash
read -rs HASH && aws ssm put-parameter --overwrite --type SecureString \
  --name /wildfire/test/caddy/users/jane --value "$HASH"; unset HASH
```

The last part of the name (`jane`) is the user name. Use letters, digits, `.`, `-` and `_`.
With Caddy installed locally, `caddy hash-password` works the same without Docker.

To remove a user:

```bash
aws ssm delete-parameter --name /wildfire/test/caddy/users/jane
```

Both take effect on the next deploy, which rewrites the Caddyfile. Redeploy the SHA that is
running (from `/info`) to apply a change without changing the app.

## One-time GitHub setup

After `terraform apply` for the environment:

1. In the repository's **Settings > Environments**, create the `test` environment. Leave
   **Required reviewers** off and **Deployment branches and tags** set to "No restriction",
   so any branch can be deployed to test.
2. In that environment, add the variable `AWS_DEPLOY_ROLE_ARN` with the value of
   `terraform output -raw deploy_role_arn`.

Before the first deploy, also add the DNS record and at least one user (above).

There are no AWS keys in GitHub. The job gets short-lived credentials through GitHub OIDC,
and the deploy role trusts only jobs that run in its own GitHub environment. The repository
uses immutable OIDC subjects, so the trusted subject has the owner and repository IDs in it
(`repo:pflans@923620/wildfire@1399256194:environment:test`). If a deploy fails with "Not
authorized to perform sts:AssumeRoleWithWebIdentity", compare `sub_claim_prefix` from
`gh api repos/pflans/wildfire/actions/oidc/customization/sub` with `github_repository` in
`infra/env/variables.tf`.

## Deploy

**Actions > Deploy > Run workflow**, pick the environment and enter a branch, tag or SHA
(default `main`). From the command line:

```bash
gh workflow run deploy.yml -f environment=test -f ref=my-feature-branch
gh run watch
```

Nothing deploys on push. A run:

1. Checks out the ref and resolves it to a commit SHA.
2. Builds the image on a GitHub-hosted runner and pushes it to ECR as `wildfire:<sha>`.
   If that SHA is already in ECR, the build is skipped and the existing image is used.
3. Starts the instance if the stop schedule has stopped it, and waits for its SSM agent.
4. Runs `infra/deploy_host.sh` on the instance through SSM Run Command, which writes
   `.env` and the Caddyfile, pulls the images, backs up the database (skipped for images
   without `scripts/backup_db.py`), stops the worker with a 60 s grace period, starts new
   web, worker and Caddy containers, and waits until `/api/v1/health` responds, `/info`
   shows the new SHA, the worker is running and Caddy redirects HTTP to HTTPS. Otherwise it
   prints the containers' logs and the run fails. It also prints the status of an HTTPS
   request without a login (`401` once the certificate is in place), which does not fail
   the run.

The deploy steps always come from the branch the workflow runs from ("Use workflow from",
normally `main`); only the app comes from the `ref` input. Runs for the same environment
queue instead of overlapping.

`/info`'s "deployed at" is the time the image was built, so it does not change when the
same SHA is deployed again.

## Roll back

Run the workflow again with the older SHA as `ref`. ECR keeps the 10 newest images; an
older SHA is rebuilt. Rolling back does not restore the database. If a migration has to be
undone, copy a backup from `state/backups/` over `state/wildfire.db` with both containers
stopped.

## Reach the app and the host

The app is at the environment's URL, for example `https://test.wildfire.patfm.com`; sign in
with a Caddy user. For a shell on the instance (needs the session-manager-plugin):

```bash
ID=$(aws ec2 describe-instances --filters Name=tag:Name,Values=wildfire-test \
  Name=instance-state-name,Values=running \
  --query 'Reservations[0].Instances[0].InstanceId' --output text)
aws ssm start-session --target "$ID"
#   then: sudo docker ps && sudo docker logs --tail 100 wildfire-test
#   Caddy's log, including certificate requests: sudo docker logs wildfire-test-caddy
```

The deploy's own output, including the host script's, is in the workflow run's log.

## Seed test data

The test database starts empty, and test data is disposable. Either create a project in the
app and run its sync (uses the real ArcGIS and imagery APIs), or load the deterministic
demo data, which needs no API keys. The demo seed replaces the database, so stop both
containers first. In a shell on the instance:

```bash
sudo docker stop -t 60 wildfire-test-worker && sudo docker stop wildfire-test
sudo docker run --rm -v /opt/wildfire-test/state:/var/lib/wildfire \
  "$(sudo docker inspect -f '{{.Config.Image}}' wildfire-test)" \
  python scripts/seed_demo_reports.py --db /var/lib/wildfire/wildfire.db --count 300 --force
sudo docker start wildfire-test wildfire-test-worker
```
