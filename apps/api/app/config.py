"""Runtime configuration. STORAGE=local never reads GCP credentials."""

from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    storage: str = "local"
    data_dir: Path = Path("./data")
    gcp_project: str = "sheiksadi-dev"
    gcp_region: str = "us-central1"
    gcs_bucket: str = ""
    kms_key: str = ""
    firestore_database: str = "(default)"
    internal_auth_secret: str = ""
    cors_origins: str = "http://localhost:3000"
    default_base_url: str = Field(default="https://api.openai.com/v1")
    default_model: str = "gpt-4o-mini"
    gemini_model: str = "gemini-2.5-flash"
    gemini_max_output_tokens: int = 4096
    free_daily_managed_turns: int = 20
    allowed_gemini_emails: str = ""

    @field_validator("storage")
    @classmethod
    def _storage(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in {"local", "gcp"}:
            raise ValueError("STORAGE must be 'local' or 'gcp'")
        return normalized

    @property
    def cors_origin_list(self) -> list[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]

    @property
    def gemini_email_allowlist(self) -> set[str]:
        return {item.strip().lower() for item in self.allowed_gemini_emails.split(",") if item.strip()}
