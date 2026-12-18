# Partial backend, same bucket as the Cloud Run stack, different prefix.
# CI uses `terraform init -backend=false`. Live deploy passes bucket and prefix.
terraform {
  backend "gcs" {}
}

resource "cloudflare_record" "research" {
  zone_id = var.cloudflare_zone_id
  name    = var.hostname
  type    = "CNAME"
  content = var.target
  proxied = var.proxied
  comment = "PaperLoom on Cloud Run (research.ai4pbd.com)"
}
