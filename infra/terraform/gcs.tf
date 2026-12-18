resource "google_storage_bucket" "papers" {
  project                     = var.project_id
  name                        = "${var.project_id}-paperloom-papers"
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = false

  versioning {
    enabled = true
  }

  depends_on = [time_sleep.after_apis]

  lifecycle {
    prevent_destroy = true
  }
}

# Source staging for `gcloud builds submit --gcs-source-staging-dir`.
# paperloom-api and paperloom-web are not members. paperloom-builder is.
resource "google_storage_bucket" "cloudbuild_source" {
  project                     = var.project_id
  name                        = "${var.project_id}-paperloom-cloudbuild-source"
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = false

  depends_on = [time_sleep.after_apis]
}
