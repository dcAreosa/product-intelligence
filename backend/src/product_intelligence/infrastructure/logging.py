import contextvars
import logging
import sys
from typing import TextIO

request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")


class _RequestIdFilter(logging.Filter):
    """Attach the active correlation request_id without leaking secrets."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get()
        return True


def configure_logging(level: str, *, stream: TextIO | None = None) -> None:
    """Configure concise structured application logging with request correlation IDs."""
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s [%(name)s] [req=%(request_id)s] %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S%z",
        stream=stream if stream is not None else sys.stdout,
        force=True,
    )
    req_filter = _RequestIdFilter()
    root_logger = logging.getLogger()
    for handler in root_logger.handlers:
        handler.addFilter(req_filter)
