"""SSRF protection: DNS resolution and IP range validation."""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse


class SSRFError(ValueError):
    """Raised when a target URL or redirect destination fails SSRF validation."""


# Cloud metadata & reserved hostnames
_BLOCKED_HOSTNAMES = {
    "localhost",
    "localhost.localdomain",
    "metadata.google.internal",
    "metadata",
}


def _is_forbidden_ip(ip_str: str) -> bool:
    """Return True if the IP is loopback, private, link-local, multicast, or reserved."""
    try:
        ip_obj = ipaddress.ip_address(ip_str)
    except ValueError:
        return True

    return bool(
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def validate_url_ssrf(url: str, allow_local: bool = False) -> list[str]:
    """Validate URL scheme, hostname, and resolved IPs before making a request.

    Returns resolved IP addresses if valid, or raises SSRFError.
    """
    parsed = urlparse(url)
    if parsed.scheme.lower() not in ("http", "https"):
        raise SSRFError(f"Unsupported scheme '{parsed.scheme}' for URL: {url}")

    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        raise SSRFError(f"Missing hostname in URL: {url}")

    if not allow_local and hostname in _BLOCKED_HOSTNAMES:
        raise SSRFError(f"Blocked local/metadata hostname '{hostname}' in URL: {url}")

    port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)

    # Check if hostname is a literal IP
    try:
        literal_ip = ipaddress.ip_address(hostname)
        if not allow_local and _is_forbidden_ip(str(literal_ip)):
            raise SSRFError(f"Blocked non-public IP '{literal_ip}' in URL: {url}")
        return [str(literal_ip)]
    except ValueError:
        pass

    # Resolve DNS
    try:
        infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise SSRFError(f"DNS resolution failed for '{hostname}': {exc}") from exc

    resolved_ips: list[str] = []
    for info in infos:
        sockaddr = info[4]
        ip_str = sockaddr[0]
        if ip_str not in resolved_ips:
            resolved_ips.append(ip_str)
        if not allow_local and _is_forbidden_ip(ip_str):
            raise SSRFError(
                f"Hostname '{hostname}' resolved to forbidden IP '{ip_str}' (SSRF blocked)"
            )

    if not resolved_ips:
        raise SSRFError(f"No IP addresses resolved for '{hostname}'")

    return resolved_ips

