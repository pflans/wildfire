# AWS infrastructure

Terraform for the AWS environments (test and prod) in `us-east-2`. See the test environment
epic (#194) and the production epic (#156) for the design.

```
infra/
  backend.hcl      # S3 state settings shared by both roots
  shared/          # created once: GitHub OIDC provider, ECR repository
  env/             # one environment: EC2, state volume, Elastic IP, roles, parameters
    test.tfvars
```

Each root keeps its own state in the S3 bucket, one key per root and environment:

| Root | State key |
|---|---|
| `shared` | `shared/terraform.tfstate` |
| `env` with `test.tfvars` | `env/test/terraform.tfstate` |
| `env` with `prod.tfvars` | `env/prod/terraform.tfstate` |

You need Terraform 1.10 or newer and AWS credentials with admin rights in the account.

## 1. Bootstrap the state bucket (once per account)

The state bucket is not managed by Terraform. Create it by hand with versioning on and
public access blocked:

```bash
BUCKET=pflans-wildfire-tfstate
aws s3api create-bucket --bucket $BUCKET --region us-east-2 \
  --create-bucket-configuration LocationConstraint=us-east-2
aws s3api put-bucket-versioning --bucket $BUCKET \
  --versioning-configuration Status=Enabled
aws s3api put-public-access-block --bucket $BUCKET \
  --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
```

If you use a different bucket name, change `bucket` in `backend.hcl`. State locking uses a
lock file in the same bucket (`use_lockfile`), so no DynamoDB table is needed.

## 2. Shared resources (once per account)

```bash
cd infra/shared
terraform init -backend-config=../backend.hcl -backend-config=key=shared/terraform.tfstate
terraform apply
```

This creates the GitHub OIDC provider and the `wildfire` ECR repository, which keeps the 10
newest images. If the account already has a GitHub OIDC provider, import it first:
`terraform import aws_iam_openid_connect_provider.github arn:aws:iam::<account>:oidc-provider/token.actions.githubusercontent.com`.

## 3. An environment

```bash
cd infra/env
terraform init -reconfigure -backend-config=../backend.hcl -backend-config=key=env/test/terraform.tfstate
terraform plan -var-file=test.tfvars
terraform apply -var-file=test.tfvars
```

Always pass the state key and the tfvars file of the same environment. Use `-reconfigure`
when you switch from one environment to another in the same checkout.

This creates, per environment:

- An EC2 `t3.medium` (Amazon Linux 2023) in the default VPC. Its first-boot user data
  installs and starts Docker and mounts a separate 30 GB gp3 volume at
  `/opt/wildfire-<env>/state`. The volume is not part of the instance, so it survives an
  instance replacement.
- An Elastic IP and a security group with only ports 80 and 443 open. There is no SSH;
  use SSM Session Manager.
- An instance role with Session Manager and Run Command, ECR pull, and read access to
  `/wildfire/<env>/*` only.
- A deploy role (`wildfire-<env>-deploy`) that only GitHub Actions jobs in the
  `github_environment` GitHub environment can assume. It can push to ECR, and run commands
  on and start this environment's instance only.
- SecureString parameters under `/wildfire/<env>/` for the app secrets (see step 4).
- The `/wildfire/<env>/caddy/SITE_DOMAIN` parameter, from `site_domain` in the tfvars
  (`test.wildfire.patfm.com` in `test.tfvars`). Caddy serves that domain. Its users and the
  DNS record are set up by hand; see `docs/aws.md`.
- With `stop_schedule_enabled = true` (off in every environment; set it to save cost): an EventBridge Scheduler
  schedule that stops the instance every night at 20:00 Mountain time. Nothing starts it
  again on a schedule, so it stays off over weekends; the deploy workflow starts it.

`terraform output` shows the instance ID, Elastic IP and deploy role ARN.

`backup_bucket_enabled` and `snapshot_policy_enabled` are placeholders for the prod-only
backup bucket and snapshot policy (#157). They are off by default and do nothing yet.

## 4. Set the secret values

Terraform creates each parameter in `app_secret_names` with the value `unset` and never
changes it again, so no secret is in git or in the Terraform state. Set each value by hand,
without putting it in your shell history:

```bash
read -rs VALUE && aws ssm put-parameter --overwrite --type SecureString \
  --name /wildfire/test/GOOGLE_MAPS_KEY --value "$VALUE"; unset VALUE
```

Use different third-party API keys for test and prod where the provider allows it. A
parameter that is not needed (for example `ANTHROPIC_API_KEY`) can stay `unset`. For
ArcGIS, set either `ARCGIS_API_KEY` or `ARCGIS_CLIENT_ID` and `ARCGIS_CLIENT_SECRET`; the
client credentials only see public layers, so private layers need the API key (see the main
`README.md`).

## 5. Check the environment

```bash
ID=$(terraform output -raw instance_id)

# Shell on the instance through Session Manager (needs the session-manager-plugin)
aws ssm start-session --target "$ID"
#   then: sudo docker info && df -h /opt/wildfire-test/state

# The deploy role may send commands to this instance only (expect "allowed", then
# "implicitDeny" for any other instance ID)
ROLE=$(terraform output -raw deploy_role_arn)
for INSTANCE in "$ID" i-00000000000000000; do
  aws iam simulate-principal-policy --policy-source-arn "$ROLE" \
    --action-names ssm:SendCommand \
    --resource-arns "arn:aws:ec2:us-east-2:$(aws sts get-caller-identity --query Account --output text):instance/$INSTANCE" \
    --query 'EvaluationResults[0].EvalDecision' --output text
done
```

User data runs only on the first boot. Its log is in `/var/log/cloud-init-output.log`.

## Tests

`env/tests/` has plan checks with a mocked AWS provider. They need no credentials:

```bash
cd infra/env
terraform init -backend=false && terraform test
```
