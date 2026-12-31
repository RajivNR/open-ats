"""Request dependencies.

`current_principal` is the security boundary of the whole application. Every
row-level security policy in the database reads the two values it produces, so
anything that reaches it wrongly reaches everything wrongly.

It used to trust request headers. It no longer does.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status

from ats.config import settings
from ats.core import access_rules
from ats.core.auth import (
    API_KEY_PREFIX,
    SessionContext,
    SessionInvalid,
    api_key_may,
    resolve_api_key,
    resolve_session,
)
from ats.db import Conn, Principal, tenant_tx, unscoped_tx
from ats.timing import phase

SESSION_COOKIE = "ats_session"


def bearer_token(request: Request) -> str | None:
    header = request.headers.get("authorization")
    if not header:
        return None
    scheme, _, value = header.partition(" ")
    if scheme.lower() != "bearer" or not value:
        return None
    return value.strip()


def session_token(request: Request) -> str | None:
    """Cookie first, then bearer.

    The cookie serves the browser client; bearer serves scripts and integrations
    that have no cookie jar. Both are the same opaque token.
    """
    return request.cookies.get(SESSION_COOKIE) or bearer_token(request)


async def current_session(request: Request) -> SessionContext:
    with phase("authentication"):
        context = await _resolve_session(request)
        # An organization limited to its own networks (0126), for people and keys alike.
        rules = await access_rules.rules_for(context.principal.org_id)
        ip = request.client.host if request.client else None
        if not access_rules.ip_allowed(ip, rules.networks):
            raise HTTPException(status.HTTP_403_FORBIDDEN, access_rules.refusal(ip))
        return context


async def _resolve_session(request: Request) -> SessionContext:
    """Resolve the caller from their session token.

    This runs without tenant context, which is unavoidable: resolving the
    session is the step that decides what the tenant is. Migration 0012 explains
    why the session tables are not organization-scoped.
    """
    token = session_token(request)
    if not token:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Sign in first.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if token.startswith(API_KEY_PREFIX):
        # Keys come only as a bearer header; a cookie is a person's session.
        if request.cookies.get(SESSION_COOKIE) == token:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Send API keys as a bearer token.")
        async with unscoped_tx(authentication=True) as conn:
            try:
                context = await resolve_api_key(conn, token)
            except SessionInvalid as exc:
                raise HTTPException(
                    status.HTTP_401_UNAUTHORIZED, str(exc), headers={"WWW-Authenticate": "Bearer"}
                ) from None
        refusal = api_key_may(request.url.path, request.method, context.read_only)
        if refusal:
            raise HTTPException(status.HTTP_403_FORBIDDEN, refusal)
        return context

    async with unscoped_tx(authentication=True) as conn:
        try:
            return await resolve_session(conn, token)
        except SessionInvalid as exc:
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                str(exc),
                headers={"WWW-Authenticate": "Bearer"},
            ) from None


async def current_principal(
    session: Annotated[SessionContext, Depends(current_session)],
) -> Principal:
    return session.principal


async def tx(
    principal: Annotated[Principal, Depends(current_principal)],
) -> AsyncIterator[Conn]:
    """A transaction carrying tenant context, committed when the handler returns."""
    async with tenant_tx(principal) as conn:
        yield conn


def require_role(*roles: str) -> Callable[..., Awaitable[SessionContext]]:
    """Gate a route on the caller's role in the current organization.

    Coarse on purpose. Finer permissions belong in the database next to the data
    they protect, not in a decorator that only guards one entry point.
    """

    async def check(
        session: Annotated[SessionContext, Depends(current_session)],
    ) -> SessionContext:
        if session.role not in roles:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                f"This needs one of: {', '.join(sorted(roles))}.",
            )
        return session

    return check


def cookie_kwargs(max_age: int | None = None) -> dict[str, object]:
    """Cookie flags, in one place so they cannot drift apart between routes."""
    cfg = settings()
    return {
        "key": SESSION_COOKIE,
        "httponly": True,  # Unreadable from JavaScript, so an XSS cannot lift it.
        "secure": not cfg.debug,  # Plain HTTP only in development.
        # Lax rather than Strict: Strict breaks returning from an external
        # identity provider, and Lax already blocks the cross-site POST that
        # cross-site request forgery depends on.
        "samesite": "lax",
        "path": "/",
        **({"max_age": max_age} if max_age is not None else {}),
    }


# "function" scope ends the transaction when the handler returns. The default
# ends it after the response is sent, so a client acting on a success could
# read the database before the commit, and a failed commit would already have
# been reported as a success.
Tx = Annotated[Conn, Depends(tx, scope="function")]
Caller = Annotated[Principal, Depends(current_principal)]
Session = Annotated[SessionContext, Depends(current_session)]
