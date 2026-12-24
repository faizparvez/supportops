"""Which client a request came from, for the demo cap, without keeping the address (R31, R32)."""

import hashlib
import hmac
from ipaddress import IPv6Address, IPv6Network, ip_address

from fastapi import Request

from supportops.config import Settings

UNKNOWN = "unknown"


def _normalise(value: str) -> str | None:
    """One spelling per client, or None if this isn't an IP address."""
    try:
        ip = ip_address(value.strip())
    except ValueError:
        return None
    if isinstance(ip, IPv6Address):
        if ip.ipv4_mapped is not None:
            return str(ip.ipv4_mapped)
        # One connection usually gets a whole /64, so single addresses would be endless buckets.
        return str(IPv6Network((int(ip), 64), strict=False))
    return str(ip)


def client_ip(request: Request, trusted_proxy_count: int) -> str:
    """The address to count. Uses X-Forwarded-For only as far as our own proxies wrote it.

    Each proxy appends the address it saw, so with N proxies the Nth entry from the right is the
    client, and everything left of it may be forged. A bad header falls back to the socket
    address, so it can't be used to look like a new client.
    """
    if trusted_proxy_count > 0:
        entries = ",".join(request.headers.getlist("x-forwarded-for")).split(",")
        if len(entries) >= trusted_proxy_count:
            forwarded = _normalise(entries[-trusted_proxy_count])
            if forwarded is not None:
                return forwarded
    socket_ip = _normalise(request.client.host) if request.client else None
    return socket_ip or UNKNOWN


def hash_ip(ip: str, secret: str) -> str:
    """Keyed hash of an address. A plain hash could be reversed by trying every IPv4 address."""
    return hmac.new(secret.encode(), ip.encode(), hashlib.sha256).hexdigest()


def hashed_client_ip(request: Request, settings: Settings) -> str:
    """The only form in which a client's address leaves this module (R31).

    The demo, login and chat routes all count clients by this value, so they agree on who a
    client is and none of them ever stores or logs the address itself.
    """
    if settings.ip_hash_secret is None:  # Settings always fills it in (R40)
        raise RuntimeError("IP_HASH_SECRET is missing")
    ip = client_ip(request, settings.trusted_proxy_count)
    return hash_ip(ip, settings.ip_hash_secret.get_secret_value())
