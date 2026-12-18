resource "google_cloud_run_v2_service" "api" {
  project  = var.project_id
  name     = "paperloom-api"
  location = var.region
  # Public ingress so Cloud Run web can reach the API URL. Invoker IAM is the
  # paperloom-web service account, not allUsers, unless allow_unauthenticated_api is set.
  # Milestone 2 must attach a Google identity token on that proxy hop.
  ingress             = "INGRESS_TRAFFIC_ALL"
  deletion_protection = false

  template {
    service_account = google_service_account.api.email
    timeout         = "300s"

    scaling {
      min_instance_count = var.min_instances
      max_instance_count = var.max_instances
    }

    containers {
      image = var.api_image

      ports {
        container_port = 8080
      }

      resources {
        limits = {
          cpu    = "1"
          memory = "1Gi"
        }
      }

      env {
        name  = "STORAGE"
        value = "gcp"
      }
      env {
        name  = "GCP_PROJECT"
        value = var.project_id
      }
      env {
        name  = "GCP_REGION"
        value = var.region
      }
      env {
        name  = "GCS_BUCKET"
        value = google_storage_bucket.papers.name
      }
      env {
        name  = "KMS_KEY"
        value = google_kms_crypto_key.byok.id
      }
      env {
        name = "OPENAI_API_KEY"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.placeholders["openai"].secret_id
            version = "latest"
          }
        }
      }
      env {
        name = "EXA_API_KEY"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.placeholders["exa"].secret_id
            version = "latest"
          }
        }
      }
      env {
        name = "X_BEARER_TOKEN"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.placeholders["x"].secret_id
            version = "latest"
          }
        }
      }
    }
  }

  depends_on = [
    google_project_service.services,
    google_secret_manager_secret_version.placeholders,
    google_secret_manager_secret_iam_member.api_secrets,
  ]
}

resource "google_cloud_run_v2_service" "web" {
  project             = var.project_id
  name                = "paperloom-web"
  location            = var.region
  ingress             = "INGRESS_TRAFFIC_ALL"
  deletion_protection = false

  template {
    service_account = google_service_account.web.email
    timeout         = "300s"

    scaling {
      min_instance_count = var.min_instances
      max_instance_count = var.max_instances
    }

    containers {
      image = var.web_image

      ports {
        container_port = 8080
      }

      resources {
        limits = {
          cpu    = "1"
          memory = "512Mi"
        }
      }

      env {
        name  = "API_URL"
        value = google_cloud_run_v2_service.api.uri
      }
    }
  }

  depends_on = [google_project_service.services]
}
