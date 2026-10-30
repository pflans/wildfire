variable "environment" {
  description = "Environment name, used in resource names and the /wildfire/<env>/ parameter path."
  type        = string

  validation {
    condition     = contains(["test", "prod"], var.environment)
    error_message = "environment must be test or prod."
  }
}

variable "github_environment" {
  description = "GitHub environment whose OIDC token may assume this environment's deploy role."
  type        = string
}

variable "github_repository" {
  # The repository uses immutable OIDC subjects (owner@id/repo@id), so a renamed or
  # recreated repository with the same name cannot assume the deploy role. Check with
  # gh api repos/pflans/wildfire/actions/oidc/customization/sub (sub_claim_prefix).
  description = "Repository part of the GitHub OIDC token subject."
  type        = string
  default     = "pflans@923620/wildfire@1399256194"
}

variable "region" {
  type    = string
  default = "us-east-2"
}

variable "availability_zone" {
  description = "AZ for the instance and its state volume (they must match)."
  type        = string
  default     = "us-east-2a"
}

variable "instance_type" {
  type    = string
  default = "t3.medium"
}

variable "root_volume_gb" {
  description = "Root volume, holds the OS and Docker images."
  type        = number
  default     = 20
}

variable "state_volume_gb" {
  description = "Volume mounted at /opt/wildfire-<env>/state (SQLite database and storage/)."
  type        = number
  default     = 30
}

variable "site_domain" {
  description = "Public hostname Caddy serves and gets a certificate for, e.g. test.wildfire.patfm.com."
  type        = string
}

variable "app_secret_names" {
  description = "App env vars stored as SecureStrings under /wildfire/<env>/. Values are set by hand."
  type        = list(string)
  default = [
    "ARCGIS_API_KEY",
    "ARCGIS_CLIENT_ID",
    "ARCGIS_CLIENT_SECRET",
    "ARCGIS_FEATURE_LAYER_URL",
    "AZURE_MAPS_KEY",
    "GOOGLE_MAPS_KEY",
    "GPXZ_API_KEY",
    "FLASK_SECRET_KEY",
    "ANTHROPIC_API_KEY",
  ]
}

variable "stop_schedule_enabled" {
  description = "Stop the instance on a schedule. Nothing starts it again; the deploy workflow does."
  type        = bool
  default     = false
}

variable "stop_schedule_expression" {
  description = "EventBridge Scheduler expression for the stop. The default stops it every night, weekends included."
  type        = string
  default     = "cron(0 20 * * ? *)"
}

variable "stop_schedule_timezone" {
  type    = string
  default = "America/Denver"
}

# Prod-only hooks, off by default. Prod 1/3 (#157) adds the resources behind them.
variable "backup_bucket_enabled" {
  description = "Create the versioned S3 bucket for nightly database backups (prod only)."
  type        = bool
  default     = false
}

variable "snapshot_policy_enabled" {
  description = "Create a DLM policy with daily snapshots of the state volume (prod only)."
  type        = bool
  default     = false
}
