"""Keep API keys out of every logger, including children and third-party libraries."""

import logging
import re

_SECRET = re.compile(
    r"(sk-(?:proj-)?[A-Za-z0-9_\-]{6,}|Bearer\s+(?!%)\S+|xai-[A-Za-z0-9_\-]{6,}|AIza[0-9A-Za-z_\-]{20,}|re_[A-Za-z0-9_\-]{8,}|https://hooks\.slack\.com/\S+)",
    re.IGNORECASE,
)
_QUERY_KEY = re.compile(
    r"""(?ix)
    (
        (?:
            [?&#]key
          | (?<![A-Za-z0-9_])access_token
        )
        =
    )
    (?:
        "([^"]*)"
      | '([^']*)'
      | ([^\s&"'#]+)
    )
    """
)
_LABELED_KEY = re.compile(
    r"""(?ix)
    (
        ["']?
        (?:x-goog-api-key|api[_-]?key|access[_-]?token)
        ["']?
        \s*[:=]\s*
    )
    (?:
        "([^"]*)"
      | '([^']*)'
      | ([^\s"',}&]+)
    )
    """
)
_LOGGER_NAMES = ("", "uvicorn", "uvicorn.error", "uvicorn.access", "httpx", "httpx2", "openai")
_factory_installed = False


def _quoted_secret(match: re.Match[str]) -> str:
    prefix = match.group(1)
    if match.group(2) is not None:
        return f'{prefix}"[redacted]"'
    if match.group(3) is not None:
        return f"{prefix}'[redacted]'"
    return f"{prefix}[redacted]"


def scrub_text(value: str) -> str:
    redacted = _LABELED_KEY.sub(_quoted_secret, value)
    redacted = _QUERY_KEY.sub(_quoted_secret, redacted)
    return _SECRET.sub("[redacted]", redacted)


def scrub(value: object) -> object:
    if isinstance(value, str):
        return scrub_text(value)
    return value


def _scrub_traceback(record: logging.LogRecord) -> None:
    """Scrub secrets out of exception text before a handler formats the record.

    ``logger.exception`` stores the traceback on ``exc_info`` and leaves
    ``exc_text`` empty until format time. Formatting it here lets the same
    filter that scrubs the message also scrub the traceback. The stdlib
    formatter keeps a pre-set ``exc_text`` instead of rendering ``exc_info``
    again.
    """

    exc_info = record.exc_info
    if exc_info and not record.exc_text:
        try:
            record.exc_text = logging.Formatter().formatException(exc_info)
        except Exception:
            return
    if isinstance(record.exc_text, str):
        record.exc_text = scrub_text(record.exc_text)
    stack = getattr(record, "stack_info", None)
    if isinstance(stack, str):
        record.stack_info = scrub_text(stack)


class RedactFilter(logging.Filter):
    """Drop bearer tokens, provider keys, and Google API credentials from log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        # LogRecord.args is () when the caller did not pass format arguments,
        # so the message itself must be scrubbed too.
        if isinstance(record.args, dict):
            record.args = {key: scrub(val) for key, val in record.args.items()}
        elif isinstance(record.args, tuple):
            record.args = tuple(scrub(item) for item in record.args)
        if isinstance(record.msg, str):
            record.msg = scrub_text(record.msg)
        _scrub_traceback(record)
        return True


def _attach(target: logging.Logger | logging.Handler) -> None:
    if any(isinstance(item, RedactFilter) for item in target.filters):
        return
    target.addFilter(RedactFilter())


def install_redaction() -> None:
    """Install redaction on the record factory and on current handlers.

    Logger-level filters do not run for records that propagate from a child.
    The record factory runs for every logger, including ones configured later
    by uvicorn, httpx, or the OpenAI SDK.
    """

    global _factory_installed
    if not _factory_installed:
        original = logging.getLogRecordFactory()

        def factory(*args, **kwargs):
            record = original(*args, **kwargs)
            RedactFilter().filter(record)
            return record

        logging.setLogRecordFactory(factory)
        _factory_installed = True

    root = logging.getLogger()
    _attach(root)
    for handler in root.handlers:
        _attach(handler)
    for name in _LOGGER_NAMES:
        logger = logging.getLogger(name)
        _attach(logger)
        for handler in logger.handlers:
            _attach(handler)
