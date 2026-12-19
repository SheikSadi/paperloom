"""Runtime configuration. STORAGE=local never reads GCP credentials."""

from pathlib import Path

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    storage: str = "local"
    data_dir: Path = Path("./data")
    gcp_project: str = Field(
        default="sheiksadi-dev",
        validation_alias=AliasChoices("gcp_project", "GCP_PROJECT", "GCP_PROJECT_ID"),
    )
    gcp_region: str = "us-central1"
    vertex_location: str = Field(
        default="global",
        validation_alias=AliasChoices("vertex_location", "VERTEX_LOCATION"),
    )
    gcs_bucket: str = ""
    kms_key: str = Field(
        default="",
        validation_alias=AliasChoices("kms_key", "KMS_KEY", "KMS_KEY_RESOURCE"),
    )
    firestore_database: str = "(default)"
    internal_auth_secret: str = ""
    cors_origins: str = "http://localhost:3000"
    default_base_url: str = Field(
        default="https://api.openai.com/v1",
        validation_alias=AliasChoices("default_base_url", "OPENAI_BASE_URL", "DEFAULT_BASE_URL"),
    )
    default_model: str = Field(
        default="gpt-4o-mini",
        validation_alias=AliasChoices("default_model", "OPENAI_MODEL", "DEFAULT_MODEL"),
    )
    gemini_model: str = "gemini-3.8-flash"
    gemini_max_output_tokens: int = 4096
    free_daily_managed_turns: int = 20
    allowlist_daily_managed_turns: int = 200
    allowed_gemini_emails: str = ""
    admin_emails: str = ""
    managed_margin_pct: int = 25
    managed_ai_spend_cap_usd: float = Field(
        default=1.00,
        validation_alias=AliasChoices("managed_ai_spend_cap_usd", "MANAGED_AI_SPEND_CAP_USD"),
    )
    managed_ai_spend_block_ratio: float = Field(
        default=0.90,
        validation_alias=AliasChoices("managed_ai_spend_block_ratio", "MANAGED_AI_SPEND_BLOCK_RATIO"),
    )
    paid_ai_global_spend_cap_usd: float = Field(
        default=0.0,
        validation_alias=AliasChoices("paid_ai_global_spend_cap_usd", "PAID_AI_GLOBAL_SPEND_CAP_USD"),
    )
    polar_webhook_secret: str = ""
    polar_access_token: str = ""
    polar_api_base: str = "https://api.polar.sh"
    polar_product_map_json: str = ""
    gemini_price_json: str = ""
    web_search_microusd: int = 5_000
    x_search_microusd: int = 10_000
    bdt_per_usd: float = 120.0
    bkash_merchant_number: str = Field(
        default="",
        validation_alias=AliasChoices("bkash_merchant_number", "BKASH_MERCHANT_NUMBER"),
    )
    nagad_merchant_number: str = Field(
        default="",
        validation_alias=AliasChoices("nagad_merchant_number", "NAGAD_MERCHANT_NUMBER"),
    )
    topup_slack_webhook_url: str = Field(
        default="",
        validation_alias=AliasChoices("topup_slack_webhook_url", "TOPUP_SLACK_WEBHOOK_URL"),
    )
    resend_api_key: str = Field(
        default="",
        validation_alias=AliasChoices("resend_api_key", "RESEND_API_KEY"),
    )
    admin_notify_email: str = Field(
        default="",
        validation_alias=AliasChoices("admin_notify_email", "ADMIN_NOTIFY_EMAIL"),
    )
    resend_from_email: str = Field(
        default="PaperLoom <noreply@ai4pbd.com>",
        validation_alias=AliasChoices("resend_from_email", "RESEND_FROM_EMAIL"),
    )
    slack_signing_secret: str = Field(
        default="",
        validation_alias=AliasChoices("slack_signing_secret", "SLACK_SIGNING_SECRET"),
    )
    slack_admin_user_ids: str = Field(
        default="",
        validation_alias=AliasChoices("slack_admin_user_ids", "SLACK_ADMIN_USER_IDS"),
    )
    topup_action_signing_secret: str = Field(
        default="",
        validation_alias=AliasChoices("topup_action_signing_secret", "TOPUP_ACTION_SIGNING_SECRET"),
    )
    public_app_url: str = "https://research.ai4pbd.com"

    @field_validator("storage")
    @classmethod
    def _storage(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in {"local", "gcp"}:
            raise ValueError("STORAGE must be 'local' or 'gcp'")
        return normalized

    @field_validator("internal_auth_secret")
    @classmethod
    def _internal_auth_secret(cls, value: str) -> str:
        return (value or "").strip()

    @property
    def cors_origin_list(self) -> list[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]

    @property
    def gemini_email_allowlist(self) -> set[str]:
        return {item.strip().lower() for item in self.allowed_gemini_emails.split(",") if item.strip()}

    @property
    def admin_email_allowlist(self) -> set[str]:
        return {item.strip().lower() for item in self.admin_emails.split(",") if item.strip()}

    @property
    def slack_admin_user_id_allowlist(self) -> set[str]:
        return {item.strip() for item in self.slack_admin_user_ids.split(",") if item.strip()}

    @field_validator("managed_margin_pct")
    @classmethod
    def _margin(cls, value: int) -> int:
        if value < 0 or value > 1000:
            raise ValueError("MANAGED_MARGIN_PCT must be between 0 and 1000")
        return value

    @field_validator("managed_ai_spend_cap_usd")
    @classmethod
    def _spend_cap(cls, value: float) -> float:
        amount = float(value)
        if amount <= 0 or amount > 1_000_000:
            raise ValueError("MANAGED_AI_SPEND_CAP_USD must be greater than 0")
        return amount

    @field_validator("managed_ai_spend_block_ratio")
    @classmethod
    def _spend_ratio(cls, value: float) -> float:
        ratio = float(value)
        if ratio <= 0 or ratio > 1:
            raise ValueError("MANAGED_AI_SPEND_BLOCK_RATIO must be between 0 and 1")
        return ratio

    @field_validator("paid_ai_global_spend_cap_usd")
    @classmethod
    def _paid_spend_cap(cls, value: float) -> float:
        amount = float(value)
        if amount < 0 or amount > 1_000_000:
            raise ValueError("PAID_AI_GLOBAL_SPEND_CAP_USD must be 0 or greater")
        return amount
