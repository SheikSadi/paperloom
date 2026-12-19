# Placeholder secrets. Versions are replace-me markers so a later Cloud Run
# revision can mount them. Rotate the values before any real traffic.
# ignore_changes keeps a console rotation from being overwritten.

locals {
  placeholder_secrets = {
    exa           = "paperloom-exa-api-key"
    x             = "paperloom-x-bearer-token"
    polar         = "paperloom-polar-webhook-secret"
    polar_token   = "paperloom-polar-access-token"
    polar_catalog = "paperloom-polar-product-map"
    topup_slack   = "paperloom-topup-slack-webhook-url"
    resend        = "paperloom-resend-api-key"
    slack_signing = "paperloom-slack-signing-secret"
    topup_action  = "paperloom-topup-action-signing-secret"
  }
}

resource "google_secret_manager_secret" "placeholders" {
  for_each  = local.placeholder_secrets
  project   = var.project_id
  secret_id = each.value

  replication {
    auto {}
  }

  depends_on = [time_sleep.after_apis]
}

resource "google_secret_manager_secret_version" "placeholders" {
  for_each    = google_secret_manager_secret.placeholders
  secret      = each.value.id
  secret_data = "replace-me"

  lifecycle {
    ignore_changes = [secret_data]
  }
}

resource "random_password" "internal_auth" {
  length  = 48
  special = false
}

resource "google_secret_manager_secret" "internal_auth" {
  project   = var.project_id
  secret_id = "paperloom-internal-auth-secret"

  replication {
    auto {}
  }

  depends_on = [time_sleep.after_apis]
}

resource "google_secret_manager_secret_version" "internal_auth" {
  secret      = google_secret_manager_secret.internal_auth.id
  secret_data = random_password.internal_auth.result

  lifecycle {
    ignore_changes = [secret_data]
  }
}

resource "google_secret_manager_secret" "google_oauth_client_id" {
  project   = var.project_id
  secret_id = "paperloom-google-oauth-client-id"

  replication {
    auto {}
  }

  depends_on = [time_sleep.after_apis]
}

resource "google_secret_manager_secret_version" "google_oauth_client_id" {
  secret      = google_secret_manager_secret.google_oauth_client_id.id
  secret_data = var.google_oauth_client_id

  lifecycle {
    ignore_changes = [secret_data]
  }
}

resource "google_secret_manager_secret" "google_oauth_client_secret" {
  project   = var.project_id
  secret_id = "paperloom-google-oauth-client-secret"

  replication {
    auto {}
  }

  depends_on = [time_sleep.after_apis]
}

resource "google_secret_manager_secret_version" "google_oauth_client_secret" {
  secret      = google_secret_manager_secret.google_oauth_client_secret.id
  secret_data = var.google_oauth_client_secret

  lifecycle {
    ignore_changes = [secret_data]
  }
}
