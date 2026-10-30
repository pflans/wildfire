# AWS environments

The AWS test environment (and later prod, #156) is deployed by hand with
`.github/workflows/deploy.yml`. The Terraform that creates each environment is in `infra/`
(see `infra/README.md`). The self-hosted staging server (`docs/staging.md`) is separate and
still deploys every push to `main`.

| | test | production |
|---|---|---|
| GitHub environment | `test` | `production` |
| Terraform environment | `test` | `prod` |
| Instance (`Name` tag) | `wildfire-test` | `wildfire-prod` |
| Deploy role | `wildfire-test-deploy` | `wildfire-prod-deploy` |
| Secrets | `/wildfire/test/` | `/wildfire/prod/` |
| Approval | none | required reviewers (#158) |

## What runs

Two containers from the same image, as on staging:

| Container | Command | Purpose |
|---|---|---|
| `wildfire-<env>` | `gunicorn ... app:app` (the image's default) | Web app and API, on `127.0.0.1:5050` |
| `wildfire-<env>-worker` | `python -m worker` | Queued jobs: project sync, report generation, summary sheets |

The web container is published on localhost only. The Caddy auth gate (#197) will put it
behind a login on ports 80 and 443; until then, reach it through Session Manager (below).

Host layout:

```
/opt/wildfire-<env>/
  .env              # written from Parameter Store on every deploy
  state/            # separate EBS volume, survives redeploys and instance replacement
    wildfire.db     # DATABASE
    storage/        # STORAGE_DIR
    backups/        # database backups, one per deploy, 14 kept
```

## Secrets

App secrets are SecureString parameters under `/wildfire/<env>/`. Set them as described in
`infra/README.md`, step 4. Each deploy writes every parameter whose value is not `unset` to
`.env` (mode 600), using the last part of the name as the variable name. To change a
secret, update the parameter and redeploy. Do not set `DATABASE` or `STORAGE_DIR`; the
deploy sets them to the mounted paths.

## One-time GitHub setup

After `terraform apply` for the environment:

1. In the repository's **Settings > Environments**, create the `test` environment. Leave
   **Required reviewers** off and **Deployment branches and tags** set to "No restriction",
   so any branch can be deployed to test.
2. In that environment, add the variable `AWS_DEPLOY_ROLE_ARN` with the value of
   `terraform output -raw deploy_role_arn`.

There are no AWS keys in GitHub. The job gets short-lived credentials through GitHub OIDC,
and the deploy role trusts only jobs that run in its own GitHub environment.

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
   `.env`, pulls the image, backs up the database (skipped for images without
   `scripts/backup_db.py`), stops the worker with a 60 s grace period, starts the new web
   and worker containers, and waits until `/api/v1/health` responds, `/info` shows the new
   SHA and the worker is running. Otherwise it prints both containers' logs and the run
   fails.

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

```bash
ID=$(aws ec2 describe-instances --filters Name=tag:Name,Values=wildfire-test \
  Name=instance-state-name,Values=running \
  --query 'Reservations[0].Instances[0].InstanceId' --output text)

# The web app on http://localhost:5050 (needs the session-manager-plugin)
aws ssm start-session --target "$ID" --document-name AWS-StartPortForwardingSession \
  --parameters portNumber=5050,localPortNumber=5050
curl http://localhost:5050/info

# A shell on the instance
aws ssm start-session --target "$ID"
#   then: sudo docker ps && sudo docker logs --tail 100 wildfire-test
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
