# Partial GCS backend. CI runs `terraform init -backend=false` and does not
# need a bucket. Live deploy passes the bucket and prefix:
#   terraform init -backend-config="bucket=..." -backend-config="prefix=..."
# See backend.hcl.example. Runtime service accounts have no access to that bucket.
terraform {
  backend "gcs" {}
}

locals {
  services = toset([
    "run.googleapis.com",
    "artifactregistry.googleapis.com",
    "cloudbuild.googleapis.com",
    "firestore.googleapis.com",
    "storage.googleapis.com",
    "cloudkms.googleapis.com",
    "secretmanager.googleapis.com",
    "aiplatform.googleapis.com",
    "iam.googleapis.com",
    "cloudresourcemanager.googleapis.com",
  ])
}

resource "google_project_service" "services" {
  for_each           = local.services
  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}

# API enablement returns before the control plane will accept creates.
# One wait, on the first apply only, keeps Firestore, KMS, Secret Manager,
# and Artifact Registry from racing that propagation.
resource "time_sleep" "after_apis" {
  create_duration = "45s"

  depends_on = [google_project_service.services]
}

resource "google_artifact_registry_repository" "paperloom" {
  project       = var.project_id
  location      = var.region
  repository_id = "paperloom"
  format        = "DOCKER"
  description   = "PaperLoom web and api images"

  depends_on = [time_sleep.after_apis]
}
