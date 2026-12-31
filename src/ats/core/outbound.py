"""Calls to addresses an organization's administrator typed in.

On an installation shared by several organizations, an administrator is not
the operator, so a URL they save (a DocuSeal server, a transcription service)
must not reach the server's own network: cloud metadata, the database, other
internal services. Every request such a client makes, including each redirect
it follows, has its host resolved and refused if the address is private or
reserved. The operator can allow private addresses with
INTEGRATIONS_ALLOW_PRIVATE_ADDRESSES when those services run beside openATS.
"""

from __future__ import annotations

import asyncio
import ipaddress
from typing import Any

import httpx

from ats.config import settings


async def _refuse_private(request: httpx.Request) -> None:
    if settings().integrations_allow_private_addresses:
        return
    host = request.url.host
    port = request.url.port or (443 if request.url.scheme == "https" else 80)
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, port)
    except OSError as exc:
        raise httpx.ConnectError(f"{host} could not be resolved.", request=request) from exc
    for info in infos:
        address = ipaddress.ip_address(info[4][0])
        if not address.is_global or address.is_multicast:
            raise httpx.ConnectError(
                f"{host} is a private or internal address, which this installation does not"
                " allow (INTEGRATIONS_ALLOW_PRIVATE_ADDRESSES).",
                request=request,
            )


def client(**kwargs: Any) -> httpx.AsyncClient:
    """An AsyncClient whose every request, redirects included, must go to a public address."""
    hooks = kwargs.pop("event_hooks", {}) or {}
    hooks = {**hooks, "request": [*hooks.get("request", []), _refuse_private]}
    return httpx.AsyncClient(event_hooks=hooks, **kwargs)
