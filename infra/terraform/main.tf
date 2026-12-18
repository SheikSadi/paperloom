# Configure a restricted GCS backend (a bucket the PaperLoom service accounts
# cannot administer) in versions.tf before the first live `terraform apply`.
# Local state is only for `terraform validate` in CI.

locals {
  services = toset([
    "run.googleapis.com",
    "firestore.googleapis.com",
    "storage.googleapis.com",
    "cloudkms.googleapis.com",
    "secretmanager.googleapis.com",
    "artifactregistry.googleapis.com",
    "iam.googleapis.com",
    "aiplatform.googleapis.com",
  ])
}

resource "google_project_service" "services" {
  for_each           = local.services
  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}

resource "google_artifact_registry_repository" "paperloom" {
  project       = var.project_id
  location      = var.region
  repository_id = "paperloom"
  format        = "DOCKER"
  description   = "PaperLoom web and api images"

  depends_on = [google_project_service.services]
}
