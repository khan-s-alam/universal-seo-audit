"""Technical SEO analyzer: HTTP status, redirects, canonicals, metadata, headings, and links."""

from __future__ import annotations

from typing import Optional

from seo_audit.config import AppConfig
from seo_audit.models import CrawlPage, IssueKind, SEOIssue, Severity
from seo_audit.utils.url import normalize_url


def analyze_technical_seo(
    pages: list[CrawlPage],
    config: AppConfig,
) -> list[SEOIssue]:
    """Run page-level and cross-page technical SEO checks."""
    issues: list[SEOIssue] = []
    acfg = config.analysis
    qcfg = config.crawler.query_params

    # Map normalized_url -> CrawlPage for internal link target lookup
    page_map: dict[str, CrawlPage] = {p.normalized_url: p for p in pages}
    inlink_counts: dict[str, int] = {p.normalized_url: 0 for p in pages}

    for p in pages:
        for link in p.internal_links:
            if link.target_url and link.target_url in inlink_counts:
                inlink_counts[link.target_url] += 1

    for page in pages:
        url = page.normalized_url

        # 1. Crawl / HTTP status errors
        if page.error and not page.status_code:
            issues.append(
                SEOIssue(
                    issue_id="TECH-001",
                    title="Crawl Request Failed",
                    category="technical",
                    severity=Severity.CRITICAL,
                    kind=IssueKind.ERROR,
                    affected_url=url,
                    evidence=page.error,
                    explanation="The crawler could not retrieve this URL.",
                    remediation="Verify DNS, TLS certificates, firewall rules, and server availability for this URL.",
                    verification=f"Re-run `seo-audit inspect {url}` and confirm HTTP 200.",
                )
            )
            continue

        if page.status_code and page.status_code >= 500:
            issues.append(
                SEOIssue(
                    issue_id="TECH-002",
                    title=f"Server Error (HTTP {page.status_code})",
                    category="technical",
                    severity=Severity.CRITICAL,
                    kind=IssueKind.ERROR,
                    affected_url=url,
                    evidence=f"HTTP {page.status_code} returned in {page.load_time_ms} ms",
                    explanation="5xx server errors prevent search engines and users from accessing the page.",
                    remediation="Inspect application and web server logs to resolve the unhandled error.",
                    verification=f"Verify HTTP 200 response via `seo-audit inspect {url}`.",
                )
            )
        elif page.status_code == 404:
            issues.append(
                SEOIssue(
                    issue_id="TECH-003",
                    title="Page Not Found (HTTP 404)",
                    category="technical",
                    severity=Severity.HIGH,
                    kind=IssueKind.ERROR,
                    affected_url=url,
                    evidence=f"HTTP 404 (discovered from: {page.discovered_from or 'seed'})",
                    explanation="Internal links or sitemap entries pointing to 404 pages waste crawl budget and degrade UX.",
                    remediation="Restore the page, implement a 301 redirect to a relevant equivalent, or remove internal/sitemap links to it.",
                    verification="Confirm no internal links or sitemap entries point to this 404 URL.",
                )
            )
        elif page.status_code and 400 <= page.status_code < 500:
            issues.append(
                SEOIssue(
                    issue_id="TECH-004",
                    title=f"Client Error (HTTP {page.status_code})",
                    category="technical",
                    severity=Severity.HIGH,
                    kind=IssueKind.ERROR,
                    affected_url=url,
                    evidence=f"HTTP {page.status_code}",
                    explanation="4xx responses generally cannot be indexed and indicate broken or restricted URLs.",
                    remediation="Update or remove links to this URL if it is not intentionally restricted.",
                    verification=f"Inspect {url} and confirm expected status code.",
                )
            )

        # 2. Redirect loops and chains
        if page.redirect_loop:
            issues.append(
                SEOIssue(
                    issue_id="TECH-005",
                    title="Redirect Loop Detected",
                    category="technical",
                    severity=Severity.CRITICAL,
                    kind=IssueKind.ERROR,
                    affected_url=url,
                    evidence=" -> ".join(h.url for h in page.redirect_chain),
                    explanation="A redirect loop traps crawlers and prevents users from loading the page.",
                    remediation="Fix server/application rewrite rules so the URL resolves cleanly in at most 1 hop.",
                    verification=f"Run `seo-audit inspect {url}` and verify redirect chain length <= 1.",
                )
            )
        elif len(page.redirect_chain) > 1:
            issues.append(
                SEOIssue(
                    issue_id="TECH-006",
                    title="Redirect Chain Detected",
                    category="technical",
                    severity=Severity.MEDIUM,
                    kind=IssueKind.WARNING,
                    affected_url=url,
                    evidence=f"{len(page.redirect_chain)} hops -> {page.final_url}",
                    explanation="Multi-hop redirect chains add latency and dilute link signals.",
                    remediation="Update internal links and redirect rules to point directly to the final destination URL.",
                    verification="Confirm redirect chain has at most 1 hop.",
                )
            )

        # Only run HTML metadata checks on 2xx HTML pages
        if not (page.status_code and 200 <= page.status_code < 300):
            continue
        if page.content_type and "html" not in page.content_type:
            continue

        # 3. Title checks
        if not page.title:
            issues.append(
                SEOIssue(
                    issue_id="META-001",
                    title="Missing Title Tag",
                    category="technical",
                    severity=Severity.HIGH,
                    kind=IssueKind.ERROR,
                    affected_url=url,
                    evidence="No <title> element or empty <title> text",
                    explanation="The <title> tag is a primary signal for search engines and browser/SERP display.",
                    remediation="Add a unique, descriptive <title> tag to the page template.",
                    verification="Confirm a non-empty <title> is present in the rendered HTML.",
                )
            )
        else:
            tlen = len(page.title)
            if tlen < acfg.title_min_length:
                issues.append(
                    SEOIssue(
                        issue_id="META-002",
                        title="Title Tag Too Short",
                        category="technical",
                        severity=Severity.LOW,
                        kind=IssueKind.RECOMMENDATION,
                        affected_url=url,
                        evidence=f"Title length is {tlen} chars (< {acfg.title_min_length}): '{page.title}'",
                        explanation="Very short titles may miss opportunities to describe the page topic clearly.",
                        remediation="Expand the title with relevant, concise descriptive terms (typically 30-60 characters).",
                        verification="Check updated title length in `seo-audit inspect`.",
                    )
                )
            elif tlen > acfg.title_max_length:
                issues.append(
                    SEOIssue(
                        issue_id="META-003",
                        title="Title Tag Too Long",
                        category="technical",
                        severity=Severity.LOW,
                        kind=IssueKind.RECOMMENDATION,
                        affected_url=url,
                        evidence=f"Title length is {tlen} chars (> {acfg.title_max_length}): '{page.title}'",
                        explanation="Overly long titles may be truncated in search results.",
                        remediation="Keep the most important keywords within the first 50-60 characters.",
                        verification="Check updated title length in `seo-audit inspect`.",
                    )
                )

        # 4. Meta description checks
        if not page.meta_description:
            issues.append(
                SEOIssue(
                    issue_id="META-004",
                    title="Missing Meta Description",
                    category="technical",
                    severity=Severity.MEDIUM,
                    kind=IssueKind.RECOMMENDATION,
                    affected_url=url,
                    evidence="No <meta name='description'> tag or empty content attribute",
                    explanation="A meta description provides search engines with a concise summary for snippets.",
                    remediation="Add a unique meta description (70-160 characters) summarizing the page.",
                    verification="Confirm <meta name='description'> is present and non-empty.",
                )
            )
        else:
            dlen = len(page.meta_description)
            if dlen < acfg.description_min_length or dlen > acfg.description_max_length:
                issues.append(
                    SEOIssue(
                        issue_id="META-005",
                        title="Meta Description Length Suboptimal",
                        category="technical",
                        severity=Severity.LOW,
                        kind=IssueKind.RECOMMENDATION,
                        affected_url=url,
                        evidence=f"Description length is {dlen} chars (recommended {acfg.description_min_length}-{acfg.description_max_length})",
                        explanation="Descriptions outside the typical snippet window may be truncated or under-informative.",
                        remediation="Refine the meta description to 70-160 characters.",
                        verification="Re-inspect the page metadata.",
                    )
                )

        # 5. Canonical checks
        if not page.canonical_url:
            issues.append(
                SEOIssue(
                    issue_id="TECH-007",
                    title="Missing Canonical Tag",
                    category="technical",
                    severity=Severity.MEDIUM,
                    kind=IssueKind.RECOMMENDATION,
                    affected_url=url,
                    evidence="No <link rel='canonical'> found",
                    explanation="Self-referencing canonical tags help prevent duplicate URL indexing from query parameters or variants.",
                    remediation="Add `<link rel=\"canonical\" href=\"...\">` pointing to the preferred URL.",
                    verification="Verify canonical tag presence via `seo-audit inspect`.",
                )
            )
        else:
            norm_canon = normalize_url(page.canonical_url, query_config=qcfg)
            norm_final = normalize_url(page.final_url, query_config=qcfg)
            if norm_canon and norm_canon in page_map:
                canon_target = page_map[norm_canon]
                if canon_target.status_code and canon_target.status_code >= 400:
                    issues.append(
                        SEOIssue(
                            issue_id="TECH-008",
                            title="Canonical Points to Non-200 URL",
                            category="technical",
                            severity=Severity.CRITICAL,
                            kind=IssueKind.ERROR,
                            affected_url=url,
                            evidence=f"Canonical '{page.canonical_url}' returned HTTP {canon_target.status_code}",
                            explanation="Pointing canonicals to 4xx/5xx URLs sends conflicting signals and can drop pages from the index.",
                            remediation="Update the canonical URL to point to a live HTTP 200 indexable page.",
                            verification="Re-crawl and verify canonical target returns HTTP 200.",
                        )
                    )
            if norm_canon and norm_final and norm_canon != norm_final:
                issues.append(
                    SEOIssue(
                        issue_id="TECH-009",
                        title="Canonical URL Differs From Crawled URL",
                        category="technical",
                        severity=Severity.MEDIUM,
                        kind=IssueKind.WARNING,
                        affected_url=url,
                        evidence=f"Final URL: {page.final_url} | Canonical: {page.canonical_url}",
                        explanation="Non-self-referencing canonicals instruct search engines to consolidate indexing to the canonical target.",
                        remediation="Confirm this canonicalization is intentional; if not, update the canonical tag to match the preferred URL.",
                        verification="Inspect canonical URL and ensure internal links point directly to the canonical version.",
                        requires_human_review=True,
                    )
                )

        # 6. Headings (H1)
        if len(page.h1) == 0:
            issues.append(
                SEOIssue(
                    issue_id="TECH-010",
                    title="Missing H1 Heading",
                    category="technical",
                    severity=Severity.MEDIUM,
                    kind=IssueKind.WARNING,
                    affected_url=url,
                    evidence="0 <h1> tags found",
                    explanation="A clear primary <h1> heading improves semantic structure and accessibility.",
                    remediation="Add a single descriptive <h1> heading representing the main topic of the page.",
                    verification="Confirm exactly one <h1> tag is present.",
                )
            )
        elif len(page.h1) > 1:
            issues.append(
                SEOIssue(
                    issue_id="TECH-011",
                    title="Multiple H1 Headings",
                    category="technical",
                    severity=Severity.LOW,
                    kind=IssueKind.RECOMMENDATION,
                    affected_url=url,
                    evidence=f"{len(page.h1)} <h1> tags found: {page.h1[:3]}",
                    explanation="While HTML5 permits multiple H1s, a single primary H1 is clearer for accessibility and outline hierarchy.",
                    remediation="Use one primary <h1> for the main page title and <h2>-<h6> for subsections.",
                    verification="Verify heading hierarchy in `seo-audit inspect`.",
                )
            )

        # 7. Viewport / Lang / Charset
        if not page.viewport:
            issues.append(
                SEOIssue(
                    issue_id="TECH-012",
                    title="Missing Viewport Meta Tag",
                    category="technical",
                    severity=Severity.MEDIUM,
                    kind=IssueKind.WARNING,
                    affected_url=url,
                    evidence="No <meta name='viewport'> tag",
                    explanation="Without a viewport tag, mobile browsers render desktop layouts scaled down.",
                    remediation="Add `<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">`.",
                    verification="Confirm viewport meta tag in page <head>.",
                )
            )
        if not page.lang:
            issues.append(
                SEOIssue(
                    issue_id="TECH-013",
                    title="Missing HTML lang Attribute",
                    category="technical",
                    severity=Severity.LOW,
                    kind=IssueKind.RECOMMENDATION,
                    affected_url=url,
                    evidence="<html> element lacks a 'lang' attribute",
                    explanation="The lang attribute assists screen readers and search engines with language identification.",
                    remediation="Add a valid BCP-47 language attribute such as `<html lang=\"en\">`.",
                    verification="Verify `<html lang=\"...\">` in page source.",
                )
            )

        # 8. Empty links & broken internal links
        empty_links = [lnk for lnk in page.internal_links if lnk.is_empty]
        if empty_links:
            issues.append(
                SEOIssue(
                    issue_id="TECH-014",
                    title="Empty Anchor Links Found",
                    category="technical",
                    severity=Severity.LOW,
                    kind=IssueKind.WARNING,
                    affected_url=url,
                    evidence=f"{len(empty_links)} <a> tags with missing/empty href or '#'",
                    explanation="Links without valid href targets cannot be followed by crawlers and harm accessibility.",
                    remediation="Use `<button>` for interactive actions or supply valid destination URLs.",
                    verification="Inspect <a> elements on the page.",
                )
            )

        broken_targets = []
        for lnk in page.internal_links:
            if lnk.target_url and lnk.target_url in page_map:
                tgt = page_map[lnk.target_url]
                if tgt.status_code and tgt.status_code >= 400:
                    broken_targets.append(f"{lnk.target_url} ({tgt.status_code})")
        if broken_targets:
            issues.append(
                SEOIssue(
                    issue_id="TECH-015",
                    title="Page Contains Broken Internal Links",
                    category="technical",
                    severity=Severity.HIGH,
                    kind=IssueKind.ERROR,
                    affected_url=url,
                    evidence=", ".join(broken_targets[:5]),
                    explanation="Links to 4xx/5xx internal URLs degrade user experience and crawl efficiency.",
                    remediation="Update or remove the broken internal links on this page.",
                    verification="Re-crawl and verify all internal link targets return HTTP 200.",
                )
            )

        # 9. Orphan pages (in sitemap, depth > 0, 0 internal inlinks)
        if page.in_sitemap and page.normalized_url != pages[0].normalized_url and inlink_counts.get(url, 0) == 0:
            issues.append(
                SEOIssue(
                    issue_id="TECH-016",
                    title="Orphan Page (In Sitemap, No Internal Links)",
                    category="technical",
                    severity=Severity.MEDIUM,
                    kind=IssueKind.WARNING,
                    affected_url=url,
                    evidence="Present in XML sitemap, 0 internal links discovered",
                    explanation="Pages without internal links receive minimal PageRank and are harder for users and crawlers to discover.",
                    remediation="Add contextual internal links from relevant navigation or content pages.",
                    verification="Re-crawl and verify internal inlink count > 0.",
                )
            )

        # 10. Structured data errors
        for schema in page.schemas:
            if not schema.is_valid:
                issues.append(
                    SEOIssue(
                        issue_id="SCHEMA-001",
                        title=f"Invalid {schema.format.upper()} Structured Data ({schema.schema_type or 'Unknown'})",
                        category="structured_data",
                        severity=Severity.HIGH,
                        kind=IssueKind.ERROR,
                        affected_url=url,
                        evidence="; ".join(schema.errors),
                        explanation="Invalid structured data syntax or missing required properties prevents rich result eligibility.",
                        remediation="Fix the JSON-LD/Microdata/RDFa markup to include valid syntax and required Schema.org properties.",
                        verification="Validate the page with Schema Markup Validator / Rich Results Test.",
                    )
                )
            elif schema.warnings:
                issues.append(
                    SEOIssue(
                        issue_id="SCHEMA-002",
                        title=f"Structured Data Warnings ({schema.schema_type or 'Unknown'})",
                        category="structured_data",
                        severity=Severity.LOW,
                        kind=IssueKind.RECOMMENDATION,
                        affected_url=url,
                        evidence="; ".join(schema.warnings),
                        explanation="Recommended structured data properties or content alignment can be improved.",
                        remediation="Populate recommended Schema.org properties using accurate visible page content.",
                        verification="Re-run `seo-audit inspect` and verify zero schema warnings.",
                    )
                )

    return issues

