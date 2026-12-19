"""Secret redaction for provider keys, bearer tokens, and Google credentials."""

from app.security.redact import scrub_text


def test_existing_openai_and_xai_patterns_still_redact() -> None:
    text = "openai sk-supersecretvalue1234 token Bearer abc.def xai-secretvalue99"
    scrubbed = scrub_text(text)
    assert "sk-supersecretvalue1234" not in scrubbed
    assert "Bearer abc.def" not in scrubbed
    assert "xai-secretvalue99" not in scrubbed
    assert scrubbed.count("[redacted]") >= 3
    assert "openai" in scrubbed
    assert "token" in scrubbed


def test_google_api_keys_are_redacted() -> None:
    key = "AIzaSyA-test_google_api_key_123456"
    scrubbed = scrub_text(f"gemini key {key} used")
    assert key not in scrubbed
    assert "[redacted]" in scrubbed
    assert "gemini key" in scrubbed
    assert "used" in scrubbed


def test_query_param_keys_are_redacted() -> None:
    url = "https://generativelanguage.googleapis.com/v1beta/models?key=AIzaSyA-test_google_api_key_123456&alt=json"
    scrubbed = scrub_text(url)
    assert "AIzaSyA-test_google_api_key_123456" not in scrubbed
    assert "?key=[redacted]" in scrubbed
    assert "&alt=json" in scrubbed

    nested = "https://example.test/search?q=paper&key=plain-secret-value"
    nested_scrubbed = scrub_text(nested)
    assert "plain-secret-value" not in nested_scrubbed
    assert "&key=[redacted]" in nested_scrubbed
    assert "q=paper" in nested_scrubbed


def test_goog_and_api_key_header_values_are_redacted() -> None:
    header = "x-goog-api-key: AIzaSyA-test_google_api_key_123456"
    assert "AIzaSyA-test_google_api_key_123456" not in scrub_text(header)
    assert "x-goog-api-key: [redacted]" in scrub_text(header)

    mixed = 'X-Goog-Api-Key: "another-secret-value"'
    mixed_scrubbed = scrub_text(mixed)
    assert "another-secret-value" not in mixed_scrubbed
    assert "[redacted]" in mixed_scrubbed

    body = '{"api_key": "sk-not-this-one-but-still", "model": "gemini"}'
    body_scrubbed = scrub_text(body)
    assert "sk-not-this-one-but-still" not in body_scrubbed
    assert '"api_key": "[redacted]"' in body_scrubbed
    assert '"model": "gemini"' in body_scrubbed

    form = "API_KEY=plain-secret-value&model=gemini"
    form_scrubbed = scrub_text(form)
    assert "plain-secret-value" not in form_scrubbed
    assert "API_KEY=[redacted]" in form_scrubbed
    assert "model=gemini" in form_scrubbed


def test_bare_hash_and_access_token_secrets_are_redacted() -> None:
    assert scrub_text("callback#key=plain-secret-value") == "callback#key=[redacted]"
    assert scrub_text("https://example.test/?key=plain-secret-value") == "https://example.test/?key=[redacted]"
    assert "tok_live_secret" not in scrub_text("access_token=tok_live_secret")
    assert scrub_text("access_token=tok_live_secret") == "access_token=[redacted]"
    quoted = 'api_key="my secret value"'
    quoted_scrubbed = scrub_text(quoted)
    assert "my secret value" not in quoted_scrubbed
    assert quoted_scrubbed == 'api_key="[redacted]"'
    spaced = 'access_token="quoted value with spaces"'
    spaced_scrubbed = scrub_text(spaced)
    assert "quoted value with spaces" not in spaced_scrubbed
    assert "[redacted]" in spaced_scrubbed


def test_slack_webhook_and_resend_keys_are_redacted() -> None:
    webhook = "https://hooks.slack.com/services/T000/B000/secret-token"
    assert "secret-token" not in scrub_text(f"posted {webhook}")
    assert "[redacted]" in scrub_text(f"posted {webhook}")
    key = "re_test_notify_key_123456"
    assert key not in scrub_text(f"resend {key}")
    assert "[redacted]" in scrub_text(f"resend {key}")


def test_redaction_leaves_ordinary_text_alone() -> None:
    text = "The key insight is on page 5. Ask the author for a key finding, not a password."
    assert scrub_text(text) == text
    assert scrub_text("monkey=banana") == "monkey=banana"
    assert scrub_text("api_key field is required") == "api_key field is required"
    assert scrub_text("the access token expired") == "the access token expired"
    assert scrub_text("foreign key=user_id") == "foreign key=user_id"
    assert scrub_text("if key==SECRET") == "if key==SECRET"
    assert scrub_text("key=plain-secret-value") == "key=plain-secret-value"
