"""URL normalization, filtering, and scope helpers."""

from __future__ import annotations

import re
from typing import Iterable, Optional
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

from seo_audit.config import QueryParamsConfig


def normalize_url(
    raw_url: str,
    base_url: Optional[str] = None,
    query_config: Optional[QueryParamsConfig] = None,
) -> Optional[str]:
    """Normalize a URL safely without blindly stripping meaningful query params.

    Returns None for non-HTTP(S) schemes or malformed URLs.
    """
    if not raw_url:
        return None
    raw_url = raw_url.strip()
    if raw_url.startswith(("#", "mailto:", "tel:", "javascript:", "data:")):
        return None

    joined = urljoin(base_url, raw_url) if base_url else raw_url
    parsed = urlparse(joined)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        return None
    if not parsed.netloc:
        return None

    hostname = (parsed.hostname or "").lower()
    if not hostname:
        return None

    port = parsed.port
    if (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        port = None
    netloc = f"{hostname}:{port}" if port else hostname

    path = parsed.path or "/"
    # Collapse duplicate slashes in path
    path = re.sub(r"/{2,}", "/", path)
    # Remove trailing slash for non-root paths to reduce duplicate variations
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/")

    # Handle query parameters conservatively
    qcfg = query_config or QueryParamsConfig()
    query = parsed.query
    if query:
        if qcfg.mode == "strip_all":
            query = ""
        elif qcfg.mode == "strip_tracking":
            strip_set = {p.lower() for p in qcfg.strip_params}
            pairs = [
                (k, v)
                for k, v in parse_qsl(query, keep_blank_values=True)
                if k.lower() not in strip_set
            ]
            pairs.sort(key=lambda kv: kv[0])
            query = urlencode(pairs, doseq=True)
        else:
            # Preserve all params, just sort for canonical comparison stability
            pairs = parse_qsl(query, keep_blank_values=True)
            pairs.sort(key=lambda kv: (kv[0], kv[1]))
            query = urlencode(pairs, doseq=True)

    return urlunparse((scheme, netloc, path, "", query, ""))


def is_same_scope(
    url: str,
    root_url: str,
    allow_subdomains: bool = False,
    allow_external: bool = False,
) -> bool:
    """Determine if URL belongs to the crawl scope of root_url."""
    if allow_external:
        return True
    u_host = (urlparse(url).hostname or "").lower()
    r_host = (urlparse(root_url).hostname or "").lower()
    if not u_host or not r_host:
        return False
    if u_host == r_host:
        return True
    # Treat www.<domain> and <domain> as separate unless subdomain allowed or exact match
    if allow_subdomains:
        base = r_host[4:] if r_host.startswith("www.") else r_host
        return u_host == base or u_host.endswith("." + base)
    return False


def matches_patterns(
    url: str,
    include_patterns: Iterable[str],
    exclude_patterns: Iterable[str],
) -> bool:
    """Check if URL passes include/exclude regex filters."""
    includes = list(include_patterns)
    if includes and not any(re.search(pat, url, re.IGNORECASE) for pat in includes):
        return False
    for pat in exclude_patterns:
        if re.search(pat, url, re.IGNORECASE):
            return False
    return True


def extract_domain(url: str) -> str:
    """Extract clean host/domain string for folder naming."""
    parsed = urlparse(url)
    host = (parsed.hostname or "unknown").lower()
    if parsed.port:
        return f"{host}_{parsed.port}"
    return host

