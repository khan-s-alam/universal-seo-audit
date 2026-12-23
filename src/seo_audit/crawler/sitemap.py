"""XML sitemap & sitemap index recursive parser."""

from __future__ import annotations

import gzip
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import urlparse

import httpx
from lxml import etree

from seo_audit.config import QueryParamsConfig
from seo_audit.security.ssrf import SSRFError, validate_url_ssrf
from seo_audit.utils.url import normalize_url


@dataclass
class SitemapParseResult:
    """Result of parsing all discovered XML sitemaps."""

    sitemap_urls_checked: list[str] = field(default_factory=list)
    xml_errors: list[str] = field(default_factory=list)
    all_entries: list[str] = field(default_factory=list)
    unique_urls: list[str] = field(default_factory=list)
    duplicate_urls: list[str] = field(default_factory=list)


async def fetch_and_parse_sitemaps(
    root_url: str,
    seed_sitemaps: list[str],
    user_agent: str,
    timeout: float = 15.0,
    allow_local: bool = False,
    query_config: Optional[QueryParamsConfig] = None,
    max_sitemaps: int = 50,
    transport: Optional[httpx.AsyncBaseTransport] = None,
) -> SitemapParseResult:
    """Recursively fetch and parse XML sitemaps and sitemap indexes."""
    result = SitemapParseResult()
    parsed_root = urlparse(root_url)
    default_sitemap = f"{parsed_root.scheme}://{parsed_root.netloc}/sitemap.xml"

    queue: list[str] = []
    for sm in seed_sitemaps:
        if sm not in queue:
            queue.append(sm)
    if default_sitemap not in queue:
        queue.append(default_sitemap)

    visited_sitemaps: set[str] = set()
    seen_entries: set[str] = set()
    duplicate_set: set[str] = set()

    async with httpx.AsyncClient(
        timeout=timeout,
        follow_redirects=True,
        headers={"User-Agent": user_agent},
        transport=transport,
    ) as client:
        while queue and len(visited_sitemaps) < max_sitemaps:
            sm_url = queue.pop(0)
            if sm_url in visited_sitemaps:
                continue
            visited_sitemaps.add(sm_url)

            try:
                validate_url_ssrf(sm_url, allow_local=allow_local)
            except SSRFError as exc:
                result.xml_errors.append(f"SSRF blocked sitemap {sm_url}: {exc}")
                continue

            try:
                resp = await client.get(sm_url)
            except Exception as exc:
                if sm_url != default_sitemap or sm_url in seed_sitemaps:
                    result.xml_errors.append(f"Failed to fetch sitemap {sm_url}: {exc}")
                continue

            if resp.status_code == 404 and sm_url == default_sitemap and sm_url not in seed_sitemaps:
                # Default /sitemap.xml not present and not advertised in robots.txt
                continue

            result.sitemap_urls_checked.append(sm_url)
            if resp.status_code != 200:
                result.xml_errors.append(
                    f"Sitemap {sm_url} returned HTTP {resp.status_code}"
                )
                continue

            raw_bytes = resp.content
            if sm_url.endswith(".gz") or resp.headers.get("content-type", "").startswith(
                "application/x-gzip"
            ):
                try:
                    raw_bytes = gzip.decompress(raw_bytes)
                except Exception as exc:
                    result.xml_errors.append(
                        f"Failed to decompress gzip sitemap {sm_url}: {exc}"
                    )
                    continue

            try:
                xml_root = etree.fromstring(raw_bytes)
            except etree.XMLSyntaxError as exc:
                result.xml_errors.append(f"Malformed XML in sitemap {sm_url}: {exc}")
                continue

            tag_local = etree.QName(xml_root).localname.lower()
            if tag_local == "sitemapindex":
                for loc in xml_root.xpath(".//*[local-name()='sitemap']/*[local-name()='loc']"):
                    if loc.text:
                        child_url = loc.text.strip()
                        if child_url not in visited_sitemaps and child_url not in queue:
                            queue.append(child_url)
            elif tag_local == "urlset":
                for loc in xml_root.xpath(".//*[local-name()='url']/*[local-name()='loc']"):
                    if loc.text:
                        norm = normalize_url(loc.text.strip(), query_config=query_config)
                        if not norm:
                            continue
                        result.all_entries.append(norm)
                        if norm in seen_entries:
                            duplicate_set.add(norm)
                        else:
                            seen_entries.add(norm)
                            result.unique_urls.append(norm)
            else:
                result.xml_errors.append(
                    f"Unexpected root XML element <{tag_local}> in {sm_url}"
                )

    result.duplicate_urls = sorted(duplicate_set)
    return result

