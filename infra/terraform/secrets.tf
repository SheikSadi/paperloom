# Placeholder secrets. Versions are replace-me markers so a later Cloud Run
# revision can mount them. Rotate the values before any real traffic.
# ignore_changes keeps a console rotation from being overwritten.

locals {
  placeholder_secrets = {
    openai = "paperloom-openai-api-key"
    exa    = "paperloom-exa-api-key"
    x      = "paperloom-x-bearer-token"
    polar  = "paperloom-polar-webhook-secret"
  }
}

resource "google_secret_manager_secret" "placeholders" {
  for_each  = local.placeholder_secrets
  project   = var.project_id
  secret_id = each.value

  replication {
    auto {}
  }

  depends_on = [google_project_service.services]
}

resource "google_secret_manager_secret_version" "placeholders" {
  for_each    = google_secret_manager_secret.placeholders
  secret      = each.value.id
  secret_data = "replace-me"

  lifecycle {
    ignore_changes = [secret_data]
  }
}
