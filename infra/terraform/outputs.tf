output "api_url" {
  description = "Cloud Run URI for paperloom-api."
  value       = google_cloud_run_v2_service.api.uri
}

output "web_url" {
  description = "Cloud Run URI for paperloom-web, before the custom domain."
  value       = google_cloud_run_v2_service.web.uri
}

output "artifact_registry_repo" {
  description = "Docker host path for the paperloom Artifact Registry repository."
  value       = "${var.region}-docker.pkg.dev/${var.project_id}/paperloom"
}

output "gcs_bucket" {
  description = "Private bucket that caches shared PDFs and extracted Markdown."
  value       = google_storage_bucket.papers.name
}

output "kms_key_resource" {
  description = "Full resource id of the BYOK envelope key."
  value       = google_kms_crypto_key.byok.id
}

output "domain_mapping_records" {
  description = "DNS records reported by the Cloud Run domain mapping. The Cloudflare module publishes a CNAME to ghs.googlehosted.com with proxied = false."
  value = [
    for record in try(google_cloud_run_domain_mapping.web.status[0].resource_records, []) : {
      name   = record.name
      type   = record.type
      rrdata = record.rrdata
    }
  ]
}

# Previous names, kept so a caller that still reads them keeps working.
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
