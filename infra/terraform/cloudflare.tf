# Cloudflare DNS placeholder for research.ai4pbd.com.
#
# This root module does not configure the Cloudflare provider, so
# `terraform plan` does not need a Cloudflare token. The record itself lives
# in ./dns and stays unapplied until the ai4pbd.com zone token exists.
#
# Intended record, once that module is applied:
#   research.ai4pbd.com  CNAME  ghs.googlehosted.com  (proxied = false)
# Google-managed TLS for the Cloud Run domain mapping needs that CNAME
# to answer directly. proxied stays false until the certificate is issued.

output "dns_placeholder" {
  description = "Hostname the Cloudflare module will publish. Not applied here."
  value       = var.domain
}
