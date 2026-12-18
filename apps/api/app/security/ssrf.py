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


def _normalized(parsed) -> str:
    return parsed._replace(fragment="").geturl()


def validate_base_url(url: str) -> str:
    """Return the URL when it is a public http(s) endpoint. Otherwise raise."""

    if url is None or not str(url).strip():
        raise SSRFError("missing_host")
    parsed = urlparse(str(url).strip())
    scheme = (parsed.scheme or "").lower()
    if scheme not in {"http", "https"}:
        raise SSRFError("unsupported_scheme")
    if parsed.username or parsed.password:
        raise SSRFError("credentials")
    host = parsed.hostname
    if not host:
        raise SSRFError("missing_host")
    host_l = host.lower().rstrip(".")
    if (
        host_l in _BLOCKED_HOSTS
        or host_l.endswith(".localhost")
        or host_l.endswith(".local")
        or host_l.endswith(".internal")
    ):
        raise SSRFError("blocked_host")

    literal: ipaddress.IPv4Address | ipaddress.IPv6Address | None
    try:
        literal = ipaddress.ip_address(host_l)
    except ValueError:
        literal = None
    if literal is not None:
        if _blocked_ip(literal):
            raise SSRFError("blocked_ip")
        return _normalized(parsed)

    port = parsed.port or (443 if scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(host_l, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise SSRFError("unresolved") from exc
    if not infos:
        raise SSRFError("unresolved")
    for info in infos:
        address = str(info[4][0]).split("%", 1)[0]
        if _blocked_ip(ipaddress.ip_address(address)):
            raise SSRFError("blocked_ip")
    return _normalized(parsed)


async def assert_safe_base_url(url: str) -> str:
    return await asyncio.to_thread(validate_base_url, url)
