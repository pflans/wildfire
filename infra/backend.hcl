# Shared S3 backend settings for both roots. Each root passes its own `key` at init
# (see README.md). The bucket is created by hand once; it is not managed by Terraform.
bucket       = "pflans-wildfire-tfstate"
region       = "us-east-2"
encrypt      = true
use_lockfile = true
