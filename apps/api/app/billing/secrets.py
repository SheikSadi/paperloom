"""Shared check for secrets that are unset or still the Terraform placeholder."""


def is_configured_secret(value: str | None) -> bool:
    """False for an empty value or the ``replace-me`` placeholder, ignoring case and space."""

    text = (value or "").strip().lower()
    return bool(text) and text != "replace-me"
