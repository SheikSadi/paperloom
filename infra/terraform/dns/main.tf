resource "cloudflare_record" "research" {
  zone_id = var.cloudflare_zone_id
  name    = var.hostname
  type    = "CNAME"
  content = var.target
  proxied = var.proxied
  comment = "PaperLoom on Cloud Run (research.ai4pbd.com)"
}
