variable "project_id" {
  description = "GCP project that hosts PaperLoom."
  type        = string
  default     = "sheiksadi-dev"
}

variable "region" {
  description = "Region for Cloud Run, Firestore, GCS, and Cloud KMS."
  type        = string
  default     = "us-central1"
}

variable "min_instances" {
  description = "Cloud Run minimum instances. Stay at 0 so the service scales to zero."
  type        = number
  default     = 0
}

variable "max_instances" {
  description = "Cloud Run maximum instances for each service."
  type        = number
  default     = 4
}

variable "api_image" {
  description = "Artifact Registry image for the FastAPI service."
  type        = string
  default     = "us-central1-docker.pkg.dev/sheiksadi-dev/paperloom/api:latest"
}

variable "web_image" {
  description = "Artifact Registry image for the Next.js service."
  type        = string
  default     = "us-central1-docker.pkg.dev/sheiksadi-dev/paperloom/web:latest"
}

variable "allow_unauthenticated" {
  description = "Grant roles/run.invoker to allUsers. Org policy may forbid this."
  type        = bool
  default     = true
}

variable "domain" {
  description = "Public hostname served by Cloudflare in front of Cloud Run."
  type        = string
  default     = "research.ai4pbd.com"
}
