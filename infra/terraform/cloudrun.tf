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
        startup_cpu_boost = true
      }

      startup_probe {
        timeout_seconds   = 2
        period_seconds    = 5
        failure_threshold = 12
        http_get {
          path = "/healthz"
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
        name  = "GCP_PROJECT_ID"
        value = var.project_id
      }
      env {
        name  = "GCP_REGION"
        value = var.region
      }
      env {
        name  = "VERTEX_LOCATION"
        value = var.vertex_location
      }
      env {
        name  = "GEMINI_MODEL"
        value = var.gemini_model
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
        name  = "KMS_KEY_RESOURCE"
        value = google_kms_crypto_key.byok.id
      }
      env {
        name  = "PUBLIC_APP_URL"
        value = "https://${var.domain}"
      }
      env {
        name  = "CORS_ORIGINS"
        value = "https://${var.domain}"
      }
      env {
        name  = "FREE_DAILY_MANAGED_TURNS"
        value = tostring(var.free_daily_managed_turns)
      }
      env {
        name  = "ALLOWED_GEMINI_EMAILS"
        value = var.allowed_gemini_emails
      }
      env {
        name  = "ALLOWLIST_DAILY_MANAGED_TURNS"
        value = tostring(var.allowlist_daily_managed_turns)
      }
      env {
        name  = "ADMIN_EMAILS"
        value = var.admin_emails
      }
      env {
        name  = "MANAGED_MARGIN_PCT"
        value = tostring(var.managed_margin_pct)
      }
      env {
        name  = "MANAGED_AI_SPEND_CAP_USD"
        value = tostring(var.managed_ai_spend_cap_usd)
      }
      env {
        name  = "MANAGED_AI_SPEND_BLOCK_RATIO"
        value = tostring(var.managed_ai_spend_block_ratio)
      }
      env {
        name  = "PAID_AI_GLOBAL_SPEND_CAP_USD"
        value = tostring(var.paid_ai_global_spend_cap_usd)
      }
      env {
        name  = "BDT_PER_USD"
        value = tostring(var.bdt_per_usd)
      }
      env {
        name  = "BKASH_MERCHANT_NUMBER"
        value = var.bkash_merchant_number
      }
      env {
        name  = "NAGAD_MERCHANT_NUMBER"
        value = var.nagad_merchant_number
      }
      env {
        name  = "ADMIN_NOTIFY_EMAIL"
        value = var.admin_notify_email
      }
      env {
        name  = "RESEND_FROM_EMAIL"
        value = var.resend_from_email
      }
      env {
        name = "TOPUP_SLACK_WEBHOOK_URL"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.placeholders["topup_slack"].secret_id
            version = "latest"
          }
        }
      }
      env {
        name = "RESEND_API_KEY"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.placeholders["resend"].secret_id
            version = "latest"
          }
        }
      }
      env {
        name  = "SLACK_ADMIN_USER_IDS"
        value = var.slack_admin_user_ids
      }
      env {
        name = "SLACK_SIGNING_SECRET"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.placeholders["slack_signing"].secret_id
            version = "latest"
          }
        }
      }
      env {
        name = "TOPUP_ACTION_SIGNING_SECRET"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.placeholders["topup_action"].secret_id
            version = "latest"
          }
        }
      }
      env {
        name = "POLAR_WEBHOOK_SECRET"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.placeholders["polar"].secret_id
            version = "latest"
          }
        }
      }
      env {
        name = "POLAR_ACCESS_TOKEN"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.placeholders["polar_token"].secret_id
            version = "latest"
          }
        }
      }
      env {
        name = "POLAR_PRODUCT_MAP_JSON"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.placeholders["polar_catalog"].secret_id
            version = "latest"
          }
        }
      }
      env {
        name  = "GEMINI_MAX_OUTPUT_TOKENS"
        value = tostring(var.gemini_max_output_tokens)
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
      env {
        name = "INTERNAL_AUTH_SECRET"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.internal_auth.secret_id
            version = "latest"
          }
        }
      }
    }
  }

  depends_on = [
    google_project_service.services,
    google_secret_manager_secret_version.placeholders,
    google_secret_manager_secret_version.internal_auth,
    google_secret_manager_secret_iam_member.api_secrets,
    google_secret_manager_secret_iam_member.api_internal_auth,
    google_kms_crypto_key_iam_member.api_byok,
    google_project_iam_member.api_vertex,
    google_project_iam_member.api_firestore,
    google_storage_bucket_iam_member.api_papers,
    google_project_iam_member.api_logging,
    google_firestore_database.paperloom,
    google_firestore_index.chunk_embedding,
    google_storage_bucket.papers,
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
        startup_cpu_boost = true
      }

      startup_probe {
        timeout_seconds   = 2
        period_seconds    = 5
        failure_threshold = 12
        http_get {
          path = "/api/health"
        }
      }

      env {
        name  = "API_URL"
        value = google_cloud_run_v2_service.api.uri
      }
      env {
        name  = "PAPERLOOM_API_URL"
        value = google_cloud_run_v2_service.api.uri
      }
      env {
        name  = "STORAGE"
        value = "gcp"
      }
      env {
        name  = "AUTH_URL"
        value = "https://${var.domain}"
      }
      env {
        name  = "AUTH_ORIGIN"
        value = "https://${var.domain}"
      }
      env {
        name  = "PAPERLOOM_PUBLIC_URL"
        value = "https://${var.domain}"
      }
      env {
        name = "INTERNAL_AUTH_SECRET"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.internal_auth.secret_id
            version = "latest"
          }
        }
      }
      env {
        name = "GOOGLE_CLIENT_ID"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.google_oauth_client_id.secret_id
            version = "latest"
          }
        }
      }
      env {
        name = "GOOGLE_CLIENT_SECRET"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.google_oauth_client_secret.secret_id
            version = "latest"
          }
        }
      }
    }
  }

  depends_on = [
    google_project_service.services,
    google_secret_manager_secret_version.internal_auth,
    google_secret_manager_secret_version.google_oauth_client_id,
    google_secret_manager_secret_version.google_oauth_client_secret,
    google_secret_manager_secret_iam_member.web_internal_auth,
    google_secret_manager_secret_iam_member.web_oauth_client_id,
    google_secret_manager_secret_iam_member.web_oauth_client_secret,
  ]
}

# Google-managed certificate. Cloudflare must CNAME the hostname to
# ghs.googlehosted.com with proxied = false until this certificate is issued.
resource "google_cloud_run_domain_mapping" "web" {
  project  = var.project_id
  location = var.region
  name     = var.domain

  metadata {
    namespace = var.project_id
  }

  spec {
    route_name = google_cloud_run_v2_service.web.name
  }

  depends_on = [
    google_project_service.services,
    google_cloud_run_v2_service.web,
    google_cloud_run_v2_service_iam_member.web_public,
  ]
}
