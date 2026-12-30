#!/usr/bin/env bash
# Build PaperLoom images with Cloud Build and apply Terraform.
# Does not print secret values. Images are tagged with the git SHA and
# Cloud Run is pinned to that image's digest, never a floating :latest tag.
#
# Infrastructure (buckets, Cloud Run, IAM, DNS) is Terraform.
# This script only builds images and invokes terraform.
#
# Optional allowlists are comma-separated strings, not JSON arrays:
#   export TF_VAR_allowed_gemini_emails="biis.saadi@gmail.com"
#   export TF_VAR_admin_emails="biis.saadi@gmail.com"
# Multiple emails: "a@example.com,b@example.com"
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PROJECT_ID="${PROJECT_ID:-sheiksadi-dev}"
REGION="${REGION:-us-central1}"
DOMAIN="${DOMAIN:-research.ai4pbd.com}"
TF_STATE_BUCKET="${TF_STATE_BUCKET:-${PROJECT_ID}-paperloom-tfstate}"
CLOUDFLARE_PROXIED="${CLOUDFLARE_PROXIED:-false}"
SKIP_DNS="${SKIP_DNS:-0}"

if [[ "$CLOUDFLARE_PROXIED" != "true" && "$CLOUDFLARE_PROXIED" != "false" ]]; then
  echo "CLOUDFLARE_PROXIED must be true or false. Leave it false until the managed certificate is issued." >&2
  exit 1
fi

for cmd in git terraform gcloud; do
  if ! command -v "$cmd" >/dev/null 2>&1; then
    echo "Missing required command: $cmd" >&2
    exit 1
  fi
done

if [[ "${ALLOW_DIRTY:-}" != "1" ]] && [[ -n "$(git status --porcelain)" ]]; then
  echo "Working tree is dirty. Commit or stash the changes, or set ALLOW_DIRTY=1." >&2
  exit 1
fi

SHA="$(git rev-parse HEAD)"
if [[ ! "$SHA" =~ ^[0-9a-f]{40}$ ]]; then
  echo "Refusing to tag an image without a full git SHA." >&2
  exit 1
fi

BUILDER_SA="paperloom-builder@${PROJECT_ID}.iam.gserviceaccount.com"
SOURCE_BUCKET="${PROJECT_ID}-paperloom-cloudbuild-source"
CLOUDFLARE_HOSTNAME="${CLOUDFLARE_HOSTNAME:-${DOMAIN%%.*}}"

API_TAG="${REGION}-docker.pkg.dev/${PROJECT_ID}/paperloom/api:${SHA}"
WEB_TAG="${REGION}-docker.pkg.dev/${PROJECT_ID}/paperloom/web:${SHA}"
if [[ "$API_TAG" == *":latest" || "$WEB_TAG" == *":latest" ]]; then
  echo "Refusing to deploy a :latest tag." >&2
  exit 1
fi

if [[ "$SKIP_DNS" != "1" ]]; then
  if [[ -z "${TF_VAR_cloudflare_api_token:-}" || -z "${TF_VAR_cloudflare_zone_id:-}" ]]; then
    echo "Set TF_VAR_cloudflare_api_token and TF_VAR_cloudflare_zone_id (they are not printed), or SKIP_DNS=1." >&2
    exit 1
  fi
fi

export TF_IN_AUTOMATION=1

echo "Project: ${PROJECT_ID}"
echo "Region:  ${REGION}"
echo "Domain:  ${DOMAIN}"
echo "SHA:     ${SHA}"
echo "State:   gs://${TF_STATE_BUCKET} (private and versioned; paperloom-api and paperloom-web are not members)"

BOOT="${ROOT}/infra/terraform/bootstrap"
VAR_ARGS=(
  -var="project_id=${PROJECT_ID}"
  -var="region=${REGION}"
  -var="bucket_name=${TF_STATE_BUCKET}"
)

echo "Ensuring the Terraform state bucket exists."
terraform -chdir="$BOOT" init -input=false -backend=false
if ! terraform -chdir="$BOOT" state show google_storage_bucket.tfstate >/dev/null 2>&1; then
  if gcloud storage buckets describe "gs://${TF_STATE_BUCKET}" --project="${PROJECT_ID}" >/dev/null 2>&1; then
    echo "State bucket already exists; importing it into the bootstrap state."
    terraform -chdir="$BOOT" import -input=false "${VAR_ARGS[@]}" google_storage_bucket.tfstate "${TF_STATE_BUCKET}"
  fi
fi
terraform -chdir="$BOOT" apply -input=false -auto-approve "${VAR_ARGS[@]}"

echo "Enabling APIs and creating Artifact Registry before the image push."
terraform -chdir="${ROOT}/infra/terraform" init -input=false -reconfigure \
  -backend-config="bucket=${TF_STATE_BUCKET}" \
  -backend-config="prefix=paperloom/gcp"

apply_registry() {
  terraform -chdir="${ROOT}/infra/terraform" apply \
    -input=false -auto-approve -lock-timeout=5m \
    -var="project_id=${PROJECT_ID}" \
    -var="region=${REGION}" \
    -var="domain=${DOMAIN}" \
    -target=google_project_service.services \
    -target=time_sleep.after_apis \
    -target=google_artifact_registry_repository.paperloom \
    -target=google_service_account.builder \
    -target=google_storage_bucket.cloudbuild_source \
    -target=google_artifact_registry_repository_iam_member.builder \
    -target=google_project_iam_member.builder_logging \
    -target=google_storage_bucket_iam_member.builder_source \
    -target=google_service_account_iam_member.cloudbuild_builder
}

if ! apply_registry; then
  echo "API enablement was still propagating. Retrying the registry apply once." >&2
  sleep 20
  apply_registry
fi

build_image() {
  local context="$1"
  local tag="$2"
  gcloud builds submit "$context" \
    --project="${PROJECT_ID}" \
    --config="${ROOT}/cloudbuild.yaml" \
    --substitutions="_IMAGE=${tag},_DOCKERFILE=Dockerfile" \
    --service-account="projects/${PROJECT_ID}/serviceAccounts/${BUILDER_SA}" \
    --gcs-source-staging-dir="gs://${SOURCE_BUCKET}/source" \
    --quiet
}

echo "Building ${API_TAG}"
build_image "${ROOT}/apps/api" "$API_TAG"
echo "Building ${WEB_TAG}"
gcloud builds submit "$ROOT" \
  --project="${PROJECT_ID}" \
  --config="${ROOT}/cloudbuild.yaml" \
  --substitutions="_IMAGE=${WEB_TAG},_DOCKERFILE=apps/web/Dockerfile" \
  --service-account="projects/${PROJECT_ID}/serviceAccounts/${BUILDER_SA}" \
  --gcs-source-staging-dir="gs://${SOURCE_BUCKET}/source" \
  --quiet

digest_ref() {
  local tag="$1"
  local name="${tag%:*}"
  local raw digest
  raw="$(gcloud artifacts docker images describe "$tag" \
    --project="${PROJECT_ID}" \
    --format='value(image_summary.digest)')"
  digest="${raw##*sha256:}"
  if [[ ! "$digest" =~ ^[0-9a-f]{64}$ ]]; then
    echo "Could not resolve a sha256 digest for ${tag}." >&2
    exit 1
  fi
  echo "${name}@sha256:${digest}"
}

API_IMAGE="$(digest_ref "$API_TAG")"
WEB_IMAGE="$(digest_ref "$WEB_TAG")"
echo "API digest: ${API_IMAGE}"
echo "Web digest: ${WEB_IMAGE}"

echo "Applying the Cloud Run stack."
terraform -chdir="${ROOT}/infra/terraform" apply \
  -input=false -auto-approve -lock-timeout=5m \
  -var="project_id=${PROJECT_ID}" \
  -var="region=${REGION}" \
  -var="domain=${DOMAIN}" \
  -var="api_image=${API_IMAGE}" \
  -var="web_image=${WEB_IMAGE}"

if [[ "$SKIP_DNS" != "1" ]]; then
  echo "Applying the Cloudflare CNAME (proxied=${CLOUDFLARE_PROXIED})."
  terraform -chdir="${ROOT}/infra/terraform/dns" init -input=false -reconfigure \
    -backend-config="bucket=${TF_STATE_BUCKET}" \
    -backend-config="prefix=paperloom/dns"
  terraform -chdir="${ROOT}/infra/terraform/dns" apply \
    -input=false -auto-approve -lock-timeout=5m \
    -var="hostname=${CLOUDFLARE_HOSTNAME}" \
    -var="target=ghs.googlehosted.com" \
    -var="proxied=${CLOUDFLARE_PROXIED}"
fi

API_URL="$(terraform -chdir="${ROOT}/infra/terraform" output -raw api_url)"
WEB_URL="$(terraform -chdir="${ROOT}/infra/terraform" output -raw web_url)"

cat <<EOF

Deployed ${SHA}
  API Cloud Run: ${API_URL}
  Web Cloud Run: ${WEB_URL}
  Public:        https://${DOMAIN}

Smoke tests, after DNS and the managed certificate are ready:
  curl -fsS -H "Authorization: Bearer \$(gcloud auth print-identity-token --audiences=${API_URL})" "${API_URL}/healthz"
  curl -fsS "https://${DOMAIN}/api/health"
  curl -fsS -o /dev/null -w '%{http_code}\\n' "https://${DOMAIN}/"

Register these URLs with the providers:
  OAuth callback: https://${DOMAIN}/api/auth/google/callback
  Polar webhook:  https://${DOMAIN}/api/billing/webhooks/polar

The first Terraform apply writes placeholder secret versions and then ignores
secret_data. Add real values with gcloud secrets versions add (stdin, not flags):
  paperloom-google-oauth-client-id
  paperloom-google-oauth-client-secret
  paperloom-polar-webhook-secret
  paperloom-polar-access-token
  paperloom-polar-product-map
  paperloom-exa-api-key
  paperloom-x-bearer-token

If the domain mapping reports that ${DOMAIN} is not verified, verify the
domain on project ${PROJECT_ID} and rerun this script.
EOF
