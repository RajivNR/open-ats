"""Where the application's own log lines go, and which request each belongs to.

uvicorn configures its own loggers and nothing else. Without a handler here,
everything logged under ``ats`` below a warning is dropped, and warnings print
with no time, level or name. Every line carries the id the request-timing
middleware gave the request (also returned as ``X-Request-ID``), so one
request's lines can be found together; background work logs ``-``.
"""

from __future__ import annotations

import logging
from contextvars import ContextVar

request_id: ContextVar[str] = ContextVar("request_id", default="-")

FORMAT = "%(asctime)s %(levelname)s %(name)s request=%(request_id)s %(message)s"


class RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id.get()
        return True


class _Handler(logging.StreamHandler):  # type: ignore[type-arg]
    """Ours, so configuring twice adds one handler."""


def configure() -> None:
    """Send ``ats.*`` log lines to stderr at INFO, once.

    Does nothing when the root logger already has handlers: whoever set those
    up (a command's ``basicConfig``, an operator's own logging configuration)
    decides where lines go, and a second handler would print each twice.
    """
    logger = logging.getLogger("ats")
    if logging.getLogger().handlers or any(isinstance(h, _Handler) for h in logger.handlers):
        return
    handler = _Handler()
    handler.addFilter(RequestIdFilter())
    handler.setFormatter(logging.Formatter(FORMAT))
    logger.addHandler(handler)
    if logger.level == logging.NOTSET:
        logger.setLevel(logging.INFO)
