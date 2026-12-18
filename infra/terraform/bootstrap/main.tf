resource "google_project_service" "storage" {
  project            = var.project_id
  service            = "storage.googleapis.com"
  disable_on_destroy = false
}

# State for infra/terraform and infra/terraform/dns.
# paperloom-api and paperloom-web are not granted any role on this bucket.
# Their IAM is limited to the papers bucket, Firestore, KMS, and Secret Manager.
resource "google_storage_bucket" "tfstate" {
  project                     = var.project_id
  name                        = var.bucket_name
  location                    = var.region
  storage_class               = "STANDARD"
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = false

  versioning {
    enabled = true
  }

  lifecycle_rule {
    condition {
      num_newer_versions = 30
    }
    action {
      type = "Delete"
    }
  }

  depends_on = [google_project_service.storage]

  lifecycle {
    prevent_destroy = true
  }
}
