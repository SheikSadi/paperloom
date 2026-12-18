variable "cloudflare_api_token" {
  description = "Token with DNS edit on the ai4pbd.com zone."
  type        = string
  sensitive   = true
}

variable "cloudflare_zone_id" {
  description = "Zone id for ai4pbd.com."
  type        = string
}

variable "hostname" {
  description = "Record name inside the zone."
  type        = string
  default     = "research"
}

variable "target" {
  description = "Cloud Run domain-mapping target."
  type        = string
  default     = "ghs.googlehosted.com"
}
