resource "google_kms_key_ring" "paperloom" {
  project  = var.project_id
  name     = "paperloom"
  location = var.region

  depends_on = [google_project_service.services]
}

resource "google_kms_crypto_key" "byok" {
  name            = "byok-envelope"
  key_ring        = google_kms_key_ring.paperloom.id
  purpose         = "ENCRYPT_DECRYPT"
  rotation_period = "7776000s"

  lifecycle {
    prevent_destroy = true
  }
}
