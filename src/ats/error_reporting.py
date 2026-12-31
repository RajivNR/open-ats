"""Optional error reports to a Sentry-compatible service, with people's data left out.

Off unless ``SENTRY_DSN`` is set. An ATS holds CVs, messages and sign-in links,
and an exception can carry any of them: in its message (a database error quotes
the row it refused), in local variables, in the URL or in a log line's
arguments. So a report says where the code failed and nothing about whom it
failed for:

    sent      the exception's type, the stack (file, function, line), the route
              template, the HTTP method, the request id, the openATS version
    not sent  exception messages, local variables, request URLs, query strings,
              headers, cookies, bodies, the signed-in person, log arguments,
              breadcrumbs, the host's name

The message is still in the server's own log, on the lines carrying the same
request id.
"""

from __future__ import annotations

import logging
from importlib import metadata
from typing import Any

from ats.config import settings

log = logging.getLogger("ats.error_reporting")

_active = False


def scrub(event: Any, hint: Any = None) -> Any:
    """Drop everything that could describe a person or a secret from an event."""
    for key in ("request", "user", "extra", "breadcrumbs", "transaction", "threads"):
        event.pop(key, None)
    for exception in (event.get("exception") or {}).get("values") or []:
        exception["value"] = ""
        for frame in (exception.get("stacktrace") or {}).get("frames") or []:
            for key in ("vars", "pre_context", "context_line", "post_context"):
                frame.pop(key, None)
    entry = event.get("logentry")
    if isinstance(entry, dict):
        # The template as written in the source; its arguments may name people.
        event["logentry"] = {"message": str(entry.get("message") or "")}
    event.pop("message", None)
    return event


def configure(process: str) -> bool:
    """Start reporting if a DSN is set. `process` names the sender: api or worker."""
    global _active
    dsn = settings().sentry_dsn.strip()
    if not dsn or _active:
        return _active
    import sentry_sdk

    try:
        release = "ats@" + metadata.version("ats")
    except metadata.PackageNotFoundError:
        release = None
    sentry_sdk.init(
        dsn=dsn,
        environment=settings().sentry_environment.strip() or None,
        release=release,
        server_name=process,
        # The SDK's default already collects no personal data; scrub() is the
        # guarantee, these narrow what there is to scrub.
        max_request_body_size="never",
        include_local_variables=False,
        # The source is public; file, function and line are enough.
        include_source_context=False,
        max_breadcrumbs=0,
        # Errors only: no performance traces, and no framework integrations
        # that would attach the request to an event.
        traces_sample_rate=None,
        auto_enabling_integrations=False,
        before_send=scrub,
    )
    _active = True
    log.info("Error reporting is on for the %s process.", process)
    return True


def report(exc: BaseException, *, route: str, method: str, request_id: str) -> None:
    """Report an exception a request did not handle, named by its route template."""
    if not _active:
        return
    import sentry_sdk

    with sentry_sdk.new_scope() as scope:
        scope.set_tag("route", route)
        scope.set_tag("method", method)
        scope.set_tag("request_id", request_id)
        sentry_sdk.capture_exception(exc)
