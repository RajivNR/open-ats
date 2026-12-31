"""Where openATS may be used from, and sign-ins from somewhere new (migration 0126).

The IP allowlist is checked on every request by a person or an API key. It is
read through a short in-process cache so that check costs nothing on most
requests; saving the rules clears the cache in this process, and other
processes see the change within CACHE_SECONDS.
"""

from __future__ import annotations

import hashlib
import ipaddress
import time
import uuid
from dataclasses import dataclass, field

from ats.db import Conn, unscoped_tx

CACHE_SECONDS = 30
Network = ipaddress.IPv4Network | ipaddress.IPv6Network


@dataclass(frozen=True)
class Rules:
    networks: tuple[Network, ...] = ()
    trusted_domains: tuple[str, ...] = ()
    sign_in_alerts: bool = True


@dataclass
class _Cache:
    rules: dict[uuid.UUID, tuple[Rules, float]] = field(default_factory=dict)


_cache = _Cache()


def forget(org_id: uuid.UUID) -> None:
    _cache.rules.pop(org_id, None)


def parse_network(text: str) -> Network:
    """An address or a range, as written by an administrator."""
    return ipaddress.ip_network(text.strip(), strict=False)


async def rules_for(org_id: uuid.UUID, conn: Conn | None = None) -> Rules:
    cached = _cache.rules.get(org_id)
    if cached and cached[1] > time.monotonic():
        return cached[0]

    async def load(c: Conn) -> Rules:
        row = await (await c.execute("select * from org_access_rules(%s)", (org_id,))).fetchone()
        if row is None:
            return Rules()
        return Rules(
            networks=tuple(parse_network(str(n)) for n in row["ip_allowlist"] or []),
            trusted_domains=tuple(d.lower() for d in row["trusted_domains"] or []),
            sign_in_alerts=bool(row["sign_in_alerts"]),
        )

    if conn is not None:
        rules = await load(conn)
    else:
        async with unscoped_tx() as fresh:
            rules = await load(fresh)
    _cache.rules[org_id] = (rules, time.monotonic() + CACHE_SECONDS)
    return rules


def ip_allowed(ip: str | None, networks: tuple[Network, ...]) -> bool:
    if not networks:
        return True
    if not ip:
        return False
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return any(address in network for network in networks)


def refusal(ip: str | None) -> str:
    return (
        "Your organization only allows openATS from its own networks, and this request came from"
        f" {ip or 'an unknown address'}. Connect through your company network or VPN, or ask an"
        " administrator to add this address under Settings → Access."
    )


def domain_trusted(email: str, domains: tuple[str, ...]) -> bool:
    if not domains:
        return True
    host = email.rsplit("@", 1)[-1].lower()
    return any(host == d or host.endswith("." + d) for d in domains)


def fingerprint(ip: str | None, user_agent: str | None) -> str:
    """Network and browser, hashed, by /24 (or /48): a changing last octet is not new."""
    network = ""
    if ip:
        try:
            address = ipaddress.ip_address(ip)
            prefix = 24 if address.version == 4 else 48
            network = str(ipaddress.ip_network(f"{ip}/{prefix}", strict=False))
        except ValueError:
            network = ip
    browser = (user_agent or "").split(" ")[0][:60]
    return hashlib.sha256(f"{network}|{browser}".encode()).hexdigest()
