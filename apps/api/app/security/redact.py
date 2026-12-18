"""Keep API keys out of log lines."""

import logging
import re

_SECRET = re.compile(
    r"(sk-(?:proj-)?[A-Za-z0-9_\-]{6,}|Bearer\s+\S+|xai-[A-Za-z0-9_\-]{6,})",
    re.IGNORECASE,
)


def scrub(value: object) -> object:
    if isinstance(value, str):
        return _SECRET.sub("[redacted]", value)
    return value


class RedactFilter(logging.Filter):
    """Drop bearer tokens and OpenAI-style keys from log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, dict):
            record.args = {key: scrub(val) for key, val in record.args.items()}
        elif isinstance(record.args, tuple):
            record.args = tuple(scrub(item) for item in record.args)
        elif isinstance(record.msg, str):
            record.msg = _SECRET.sub("[redacted]", record.msg)
        return True


def install_redaction() -> None:
    root = logging.getLogger()
    if not any(isinstance(item, RedactFilter) for item in root.filters):
        root.addFilter(RedactFilter())
