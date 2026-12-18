variable "project_id" {
  description = "GCP project that hosts PaperLoom."
  type        = string
  default     = "sheiksadi-dev"
}

variable "region" {
  description = "Location of the Terraform state bucket."
  type        = string
  default     = "us-central1"
}

variable "bucket_name" {
  description = "Private, versioned bucket for Terraform state. Runtime service accounts are not members."
  type        = string
  default     = "sheiksadi-dev-paperloom-tfstate"
}
