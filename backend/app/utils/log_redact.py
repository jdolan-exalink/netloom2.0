"""Logging filter that hides tokens passed in query strings (``?token=…``, ``&access_token=…``).

Uvicorn logs WebSocket handshakes and requests with their query string; the client events
socket accepts the access token there because browsers cannot set WebSocket headers.
"""
import logging
import re

_TOKEN_RE = re.compile(r"([?&](?:access_)?token=)[^&\s\"']+", re.IGNORECASE)


def redact(text: str) -> str:
    return _TOKEN_RE.sub(r"\1[redacted]", text)


class RedactTokens(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # noqa: BLE001
            return True
        cleaned = redact(message)
        if cleaned != message:
            record.msg, record.args = cleaned, None
        return True


def install() -> None:
    """Attach the filter to uvicorn's own loggers, so tokens are hidden however the server is
    started (``python -m app.serve``, ``uvicorn app.main:app --reload``, another launcher).
    Idempotent."""
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        if not any(isinstance(f, RedactTokens) for f in logger.filters):
            logger.addFilter(RedactTokens())
