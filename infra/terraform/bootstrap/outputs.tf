output "bucket_name" {
  description = "GCS bucket holding Terraform state. Runtime Cloud Run service accounts have no binding here."
  value       = google_storage_bucket.tfstate.name
}
