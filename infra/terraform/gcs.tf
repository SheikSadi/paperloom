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

  depends_on = [google_project_service.services]
}
