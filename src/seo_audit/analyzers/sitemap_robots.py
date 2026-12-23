"""Sitemap & robots.txt cross-reference analyzer."""

from __future__ import annotations

from typing import Optional

from seo_audit.crawler.robots import RobotsInfo
from seo_audit.crawler.sitemap import SitemapParseResult
from seo_audit.models import (
    CrawlPage,
    IssueKind,
    SEOIssue,
    Severity,
    SitemapAnalysis,
)


def analyze_sitemaps_and_robots(
    pages: list[CrawlPage],
    robots_info: Optional[RobotsInfo],
    sitemap_res: Optional[SitemapParseResult],
) -> tuple[SitemapAnalysis, list[SEOIssue]]:
    """Compare discovered crawl pages against XML sitemaps and robots.txt."""
    issues: list[SEOIssue] = []
    analysis = SitemapAnalysis()

    if robots_info:
        analysis.robots_txt_url = robots_info.robots_url
        analysis.robots_txt_status = robots_info.status_code
        analysis.robots_txt_sitemaps = robots_info.sitemaps
        analysis.robots_txt_errors = robots_info.errors

        if robots_info.status_code == 404:
            issues.append(
                SEOIssue(
                    issue_id="SITE-001",
                    title="Missing robots.txt",
                    category="sitemap",
                    severity=Severity.LOW,
                    kind=IssueKind.RECOMMENDATION,
                    affected_url=robots_info.robots_url,
                    evidence="HTTP 404 on /robots.txt",
                    explanation="While optional, a robots.txt file helps declare sitemap locations and crawl directives.",
                    remediation="Publish a /robots.txt file referencing your XML sitemap.",
                    verification=f"Verify {robots_info.robots_url} returns HTTP 200.",
                )
            )
        for err in robots_info.errors:
            issues.append(
                SEOIssue(
                    issue_id="SITE-002",
                    title="robots.txt Fetch/Parse Error",
                    category="sitemap",
                    severity=Severity.HIGH,
                    kind=IssueKind.ERROR,
                    affected_url=robots_info.robots_url,
                    evidence=err,
                    explanation="Errors fetching robots.txt can cause crawlers to defer crawling.",
                    remediation="Ensure /robots.txt returns HTTP 200 with valid text/plain directives.",
                    verification=f"Fetch {robots_info.robots_url} and verify HTTP 200.",
                )
            )

    if sitemap_res:
        analysis.sitemap_urls_checked = sitemap_res.sitemap_urls_checked
        analysis.sitemap_xml_errors = sitemap_res.xml_errors
        analysis.total_sitemap_entries = len(sitemap_res.all_entries)
        analysis.unique_sitemap_urls = sitemap_res.unique_urls
        analysis.duplicate_sitemap_urls = sitemap_res.duplicate_urls

        for err in sitemap_res.xml_errors:
            issues.append(
                SEOIssue(
                    issue_id="SITE-003",
                    title="Sitemap XML / Fetch Error",
                    category="sitemap",
                    severity=Severity.HIGH,
                    kind=IssueKind.ERROR,
                    affected_url=analysis.sitemap_urls_checked[0] if analysis.sitemap_urls_checked else "sitemap.xml",
                    evidence=err,
                    explanation="Invalid XML or unreachable sitemaps prevent search engines from discovering URLs reliably.",
                    remediation="Fix XML syntax and ensure all referenced sitemaps return HTTP 200.",
                    verification="Re-run `seo-audit` and verify 0 sitemap XML errors.",
                )
            )

        if sitemap_res.duplicate_urls:
            issues.append(
                SEOIssue(
                    issue_id="SITE-004",
                    title="Duplicate URLs in XML Sitemap",
                    category="sitemap",
                    severity=Severity.MEDIUM,
                    kind=IssueKind.WARNING,
                    affected_url=sitemap_res.duplicate_urls[0],
                    evidence=f"{len(sitemap_res.duplicate_urls)} duplicate URLs (e.g. {sitemap_res.duplicate_urls[:3]})",
                    explanation="Sitemaps should list each canonical URL once.",
                    remediation="Deduplicate URL entries in your sitemap generator.",
                    verification="Verify duplicate_sitemap_urls is empty.",
                )
            )

    page_map = {p.normalized_url: p for p in pages}
    sitemap_set = set(analysis.unique_sitemap_urls)

    for sm_url in analysis.unique_sitemap_urls:
        p = page_map.get(sm_url)
        if not p:
            continue
        if p.redirect_chain:
            analysis.redirected_sitemap_urls.append(sm_url)
            issues.append(
                SEOIssue(
                    issue_id="SITE-005",
                    title="Sitemap Contains Redirecting URL",
                    category="sitemap",
                    severity=Severity.HIGH,
                    kind=IssueKind.ERROR,
                    affected_url=sm_url,
                    evidence=f"Redirects to {p.final_url}",
                    explanation="XML sitemaps should only contain final HTTP 200 canonical URLs.",
                    remediation="Replace the redirecting URL in the sitemap with the final canonical URL.",
                    verification="Re-crawl and verify all sitemap URLs return HTTP 200 directly.",
                )
            )
        if not p.is_indexable:
            analysis.non_indexable_sitemap_urls.append(sm_url)
            issues.append(
                SEOIssue(
                    issue_id="SITE-006",
                    title="Non-Indexable URL in XML Sitemap",
                    category="sitemap",
                    severity=Severity.HIGH,
                    kind=IssueKind.ERROR,
                    affected_url=sm_url,
                    evidence=p.non_indexable_reason or f"HTTP {p.status_code}",
                    explanation="Listing noindex, canonicalized-away, or error URLs in a sitemap wastes crawl budget and creates conflicting signals.",
                    remediation="Remove non-indexable URLs from the XML sitemap.",
                    verification="Confirm every sitemap URL is HTTP 200 and indexable.",
                )
            )

    # Indexable pages missing from sitemap
    if sitemap_set:
        for p in pages:
            if (
                p.is_indexable
                and p.status_code == 200
                and p.normalized_url not in sitemap_set
            ):
                analysis.missing_from_sitemap.append(p.normalized_url)
                issues.append(
                    SEOIssue(
                        issue_id="SITE-007",
                        title="Indexable URL Missing From Sitemap",
                        category="sitemap",
                        severity=Severity.LOW,
                        kind=IssueKind.RECOMMENDATION,
                        affected_url=p.normalized_url,
                        evidence="Crawled HTTP 200 indexable page not listed in XML sitemap",
                        explanation="Including all important indexable URLs in the sitemap aids discovery and monitoring.",
                        remediation="Add this URL to the XML sitemap if it is intended for organic search.",
                        verification="Re-run crawl and verify URL appears in sitemap.",
                    )
                )

    # Orphan URLs (in sitemap, 0 internal inlinks)
    inlinks: dict[str, int] = {p.normalized_url: 0 for p in pages}
    for p in pages:
        for lnk in p.internal_links:
            if lnk.target_url in inlinks:
                inlinks[lnk.target_url] += 1
    root_url = pages[0].normalized_url if pages else None
    for sm_url in analysis.unique_sitemap_urls:
        if sm_url != root_url and inlinks.get(sm_url, 0) == 0:
            analysis.orphan_urls.append(sm_url)

    return analysis, issues

