# AWS infrastructure

Terraform for the AWS environments (test and prod) in `us-east-2`. See the test environment
epic (#194) and the production epic (#156) for the design.

```
infra/
  backend.hcl      # S3 state settings shared by both roots
  shared/          # created once: GitHub OIDC provider, ECR repository
```

Each root keeps its own state in the S3 bucket, one key per root and environment:

| Root | State key |
|---|---|
| `shared` | `shared/terraform.tfstate` |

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
