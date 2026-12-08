import contextvars
import logging
import re
import sys
from typing import TextIO

request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")

_SENSITIVE_PARAM_RE = re.compile(
    r"(?i)([?&](?:code|state|id_token|access_token|refresh_token|client_secret|code_verifier)=)([^&\s\"']+)"
)


def redact_sensitive_log_text(text: str) -> str:
    """Redact OIDC callback query parameters and token/secret values from log text."""
    return _SENSITIVE_PARAM_RE.sub(r"\1[REDACTED]", text)


class _RequestIdFilter(logging.Filter):
    """Attach the active correlation request_id without leaking secrets."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get()
        return True


class _SensitiveAuthRedactionFilter(logging.Filter):
    """Redact sensitive OIDC callback codes/states/tokens from access and HTTP logs."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_sensitive_log_text(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(
                redact_sensitive_log_text(arg) if isinstance(arg, str) else arg
                for arg in record.args
            )
        elif isinstance(record.args, dict):
            record.args = {
                k: redact_sensitive_log_text(v) if isinstance(v, str) else v
                for k, v in record.args.items()
            }
        return True


def configure_logging(level: str, *, stream: TextIO | None = None) -> None:
    """Configure concise structured application logging with correlation IDs and auth redaction."""
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s [%(name)s] [req=%(request_id)s] %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S%z",
        stream=stream if stream is not None else sys.stdout,
        force=True,
    )
    req_filter = _RequestIdFilter()
    redact_filter = _SensitiveAuthRedactionFilter()
    root_logger = logging.getLogger()
    for handler in root_logger.handlers:
        handler.addFilter(req_filter)
        handler.addFilter(redact_filter)
    for logger_name in ("uvicorn.access", "httpx", "httpcore"):
        target = logging.getLogger(logger_name)
        target.addFilter(redact_filter)
        for handler in target.handlers:
            handler.addFilter(redact_filter)
