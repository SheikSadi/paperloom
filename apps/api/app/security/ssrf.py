"""SSRF checks for user-supplied OpenAI-compatible base URLs.

The smoke test resolves DNS and refuses loopback, RFC1918, link-local
(including the GCP metadata address 169.254.169.254), and non-HTTP schemes
before any request is sent. Redirect targets are checked the same way.
"""

import asyncio
import ipaddress
import socket
from urllib.parse import urlparse

_BLOCKED_HOSTS = {
    "localhost",
    "localhost.localdomain",
    "metadata",
    "metadata.google.internal",
}
_LOCAL_HOSTS = {
    "localhost",
    "localhost.localdomain",
    "host.docker.internal",
}


class SSRFError(ValueError):
    def __init__(self, reason: str) -> None:
        self.reason = reason
        messages = {
            "unsupported_scheme": "Base URL must use http or https.",
            "missing_host": "Base URL is missing a host.",
            "blocked_host": "That host is blocked.",
            "blocked_ip": "That base URL resolves to a blocked address.",
            "credentials": "Base URL must not include username or password.",
            "unresolved": "Base URL host did not resolve.",
        }
        super().__init__(messages.get(reason, "Base URL is not allowed."))


def _blocked_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if (
        ip.is_multicast
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_private
        or ip.is_reserved
        or ip.is_unspecified
        or not ip.is_global
    ):
        return True
    return str(ip) == "169.254.169.254"


def _dangerous_ip(
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
    *,
    allow_loopback: bool = False,
) -> bool:
    """Metadata, link-local, multicast, and unspecified stay blocked even locally.

    ``::1`` reports ``is_reserved`` in CPython, so loopback must be accepted
    before the reserved check when a local desk is allowed to use Ollama.
    """

    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if allow_loopback and ip.is_loopback:
        return False
    if ip.is_multicast or ip.is_link_local or ip.is_unspecified or ip.is_reserved:
        return True
    return str(ip) == "169.254.169.254"


def _local_host(host_l: str) -> bool:
    return host_l in _LOCAL_HOSTS or host_l.endswith(".localhost")


def _normalized(parsed) -> str:
    return parsed._replace(fragment="").geturl()


def validate_base_url(url: str, *, allow_local: bool = False) -> str:
    """Return the URL when it is an allowed http(s) endpoint. Otherwise raise.

    Hosted BYOK keeps the public-only rule. ``allow_local=True`` is only for
    ``STORAGE=local`` desks that talk to Ollama or another loopback server.
    Metadata and link-local addresses stay blocked in both modes.
    """

    if url is None or not str(url).strip():
        raise SSRFError("missing_host")
    parsed = urlparse(str(url).strip())
    scheme = (parsed.scheme or "").lower()
    if scheme not in {"http", "https"}:
        raise SSRFError("unsupported_scheme")
    netloc = parsed.netloc or ""
    # `https://@1.1.1.1/v1` has an empty username, which is still userinfo.
    if parsed.username or parsed.password or "@" in netloc:
        raise SSRFError("credentials")
    host = parsed.hostname
    if not host:
        raise SSRFError("missing_host")
    host_l = host.lower().rstrip(".")
    if allow_local:
        if host_l in {"metadata", "metadata.google.internal"} or (
            host_l.endswith(".internal") and host_l != "host.docker.internal"
        ):
            raise SSRFError("blocked_host")
    elif (
        host_l in _BLOCKED_HOSTS
        or host_l.endswith(".localhost")
        or host_l.endswith(".local")
        or host_l.endswith(".internal")
    ):
        raise SSRFError("blocked_host")

    port = parsed.port or (443 if scheme == "https" else 80)
    resolve_pinned_ip(host_l, port, allow_local=allow_local)
    return _normalized(parsed)


def resolve_pinned_ip(host: str, port: int, *, allow_local: bool = False) -> str:
    """Return one IP for ``host``. Refuse the name if any answer is blocked.

    Callers connect to this address directly so a later DNS answer cannot
    redirect the socket onto a private or link-local IP. Local mode may pin
    loopback and RFC1918 addresses, never metadata or link-local.
    """

    host_l = host.lower().rstrip(".").split("%", 1)[0]
    if allow_local:
        if host_l in {"metadata", "metadata.google.internal"} or (
            host_l.endswith(".internal") and host_l != "host.docker.internal"
        ):
            raise SSRFError("blocked_host")
    elif (
        host_l in _BLOCKED_HOSTS
        or host_l.endswith(".localhost")
        or host_l.endswith(".local")
        or host_l.endswith(".internal")
    ):
        raise SSRFError("blocked_host")
    try:
        literal = ipaddress.ip_address(host_l)
    except ValueError:
        literal = None
    if literal is not None:
        if _dangerous_ip(literal, allow_loopback=allow_local) or (not allow_local and _blocked_ip(literal)):
            raise SSRFError("blocked_ip")
        if allow_local and not (literal.is_loopback or literal.is_private or literal.is_global):
            raise SSRFError("blocked_ip")
        return str(literal)
    try:
        infos = socket.getaddrinfo(host_l, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise SSRFError("unresolved") from exc
    pinned: list[str] = []
    for info in infos:
        address = str(info[4][0]).split("%", 1)[0]
        ip = ipaddress.ip_address(address)
        if _dangerous_ip(ip, allow_loopback=allow_local) or (not allow_local and _blocked_ip(ip)):
            raise SSRFError("blocked_ip")
        if allow_local and not (ip.is_loopback or ip.is_private or ip.is_global):
            raise SSRFError("blocked_ip")
        pinned.append(address)
    if not pinned:
        raise SSRFError("unresolved")
    return pinned[0]


def url_is_local_target(url: str) -> bool:
    """True when a local desk may skip the public-only SSRF dialer."""

    try:
        parsed = urlparse(str(url).strip())
    except Exception:
        return False
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        return False
    if _local_host(host) or host.endswith(".local"):
        return True
    try:
        literal = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return False
    if literal.is_loopback:
        return True
    if _dangerous_ip(literal):
        return False
    return bool(literal.is_private)


async def assert_safe_base_url(url: str, *, allow_local: bool = False) -> str:
    return await asyncio.to_thread(validate_base_url, url, allow_local=allow_local)
