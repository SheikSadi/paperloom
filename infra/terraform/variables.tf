variable "project_id" {
  description = "GCP project that hosts PaperLoom."
  type        = string
  default     = "sheiksadi-dev"
}

variable "region" {
  description = "Region for Cloud Run, Firestore, GCS, and Cloud KMS."
  type        = string
  default     = "us-central1"
}

variable "min_instances" {
  description = "Cloud Run minimum instances. Stay at 0 so the service scales to zero."
  type        = number
  default     = 0
}

variable "max_instances" {
  description = "Cloud Run maximum instances for each service."
  type        = number
  default     = 4
}

variable "api_image" {
  description = "Artifact Registry image for the FastAPI service. scripts/deploy-gcp.sh passes the digest of the git SHA tag. Do not deploy a floating :latest tag."
  type        = string
  default     = "us-central1-docker.pkg.dev/sheiksadi-dev/paperloom/api:unset"
}

variable "web_image" {
  description = "Artifact Registry image for the Next.js service. scripts/deploy-gcp.sh passes the digest of the git SHA tag. Do not deploy a floating :latest tag."
  type        = string
  default     = "us-central1-docker.pkg.dev/sheiksadi-dev/paperloom/web:unset"
}

variable "allow_unauthenticated_web" {
  description = "Grant roles/run.invoker on the web service to allUsers."
  type        = bool
  default     = true
}

variable "allow_unauthenticated_api" {
  description = "Grant roles/run.invoker on the API to allUsers. Leave false: the web service account calls the API with an identity token. Opening the API publicly exposes BYOK settings before Milestone 2 auth."
  type        = bool
  default     = false
}

variable "domain" {
  description = "Public hostname served by Cloudflare in front of Cloud Run."
  type        = string
  default     = "research.ai4pbd.com"
}

variable "google_oauth_client_id" {
  description = "Google OAuth client id for the hosted desk. Replace the placeholder before sign-in traffic."
  type        = string
  default     = "replace-me"
}

variable "google_oauth_client_secret" {
  description = "Google OAuth client secret. Stored in Secret Manager; replace the placeholder before sign-in traffic."
  type        = string
  sensitive   = true
  default     = "replace-me"
}

variable "free_daily_managed_turns" {
  description = "UTC-day cap on managed Gemini turns for plan=free accounts."
  type        = number
  default     = 20
}

variable "allowed_gemini_emails" {
  description = "Comma-separated emails that may use Gemini Pro under the allowlist daily safety cap, for example \"biis.saadi@gmail.com\" or \"a@example.com,b@example.com\". Pass a string via TF_VAR_allowed_gemini_emails. Empty allows no exemptions."
  type        = string
  default     = ""
}

variable "allowlist_daily_managed_turns" {
  description = "UTC-day safety cap for ALLOWED_GEMINI_EMAILS. These accounts are not credit-metered."
  type        = number
  default     = 200
}

variable "admin_emails" {
  description = "Comma-separated emails that may approve a bKash or Nagad top-up, for example \"biis.saadi@gmail.com\" or \"a@example.com,b@example.com\". Pass a string via TF_VAR_admin_emails. Empty allows nobody. ALLOWED_GEMINI_EMAILS does not grant this."
  type        = string
  default     = ""
}

variable "managed_margin_pct" {
  description = "Markup added to managed Gemini and hosted tool list prices, as a percent."
  type        = number
  default     = 25
}

variable "managed_ai_spend_cap_usd" {
  description = "Hard ceiling on managed Vertex / Gemini spend in USD. Enforced per user and globally."
  type        = number
  default     = 1.00
}

variable "managed_ai_spend_block_ratio" {
  description = "Fraction of MANAGED_AI_SPEND_CAP_USD at which managed Gemini is hard-blocked."
  type        = number
  default     = 0.90
}

variable "paid_ai_global_spend_cap_usd" {
  description = "Optional global ceiling on credit-paid managed Vertex spend in USD. 0 disables the paid ceiling."
  type        = number
  default     = 0
}

variable "bdt_per_usd" {
  description = "BDT per USD used when a bKash or Nagad top-up is submitted."
  type        = number
  default     = 120
}

variable "bkash_merchant_number" {
  description = "bKash merchant or personal number shown in the Buy more credits modal. Empty hides the live number."
  type        = string
  default     = ""
}

variable "nagad_merchant_number" {
  description = "Nagad merchant or personal number shown in the Buy more credits modal. Empty hides the live number."
  type        = string
  default     = ""
}

variable "admin_notify_email" {
  description = "Inbox that receives Resend alerts for a new pending bKash or Nagad top-up. Empty falls back to the first ADMIN_EMAILS address."
  type        = string
  default     = ""
}

variable "resend_from_email" {
  description = "From address for Resend top-up alerts. Used only when RESEND_API_KEY is configured."
  type        = string
  default     = "PaperLoom <noreply@ai4pbd.com>"
}

variable "slack_admin_user_ids" {
  description = "Comma-separated Slack user IDs allowed to tap Confirm & Credit. Must be populated for Slack button approvals; empty rejects every Slack approval."
  type        = string
  default     = ""
}

variable "gemini_max_output_tokens" {
  description = "Hard cap on managed Gemini output tokens for a chat turn."
  type        = number
  default     = 4096
}

variable "vertex_location" {
  description = "Vertex AI location for managed Gemini. Gemini 3.8 Flash and Gemini 4 Hydrogen are served from global. Cloud Run, KMS, GCS, and Firestore keep var.region."
  type        = string
  default     = "global"
}

variable "gemini_model" {
  description = "Default managed Gemini model on the hosted desk."
  type        = string
  default     = "gemini-3.8-flash"
}

variable "firestore_vector_dimension" {
  description = "Dimension of the Firestore vector index on papers/{id}/chunks.embedding."
  type        = number
  default     = 768
}
