output "api_uri" {
  value = google_cloud_run_v2_service.api.uri
}

output "web_uri" {
  value = google_cloud_run_v2_service.web.uri
}

output "papers_bucket" {
  value = google_storage_bucket.papers.name
}

output "kms_key" {
  value = google_kms_crypto_key.byok.id
}

output "artifact_registry" {
  value = google_artifact_registry_repository.paperloom.id
}
