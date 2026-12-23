"""Content & on-page SEO analyzer: duplicates, thin content, and cannibalization candidates."""

from __future__ import annotations

from collections import defaultdict

from seo_audit.config import AppConfig
from seo_audit.models import CrawlPage, IssueKind, SEOIssue, Severity
from seo_audit.parsers.html_parser import simhash_similarity


def analyze_content(pages: list[CrawlPage], config: AppConfig) -> list[SEOIssue]:
    """Analyze titles, descriptions, thin content, duplicates, and cannibalization candidates."""
    issues: list[SEOIssue] = []
    acfg = config.analysis

    html_pages = [
        p
        for p in pages
        if p.status_code
        and 200 <= p.status_code < 300
        and (not p.content_type or "html" in p.content_type)
    ]

    # Duplicate titles
    by_title: dict[str, list[CrawlPage]] = defaultdict(list)
    by_desc: dict[str, list[CrawlPage]] = defaultdict(list)
    by_hash: dict[str, list[CrawlPage]] = defaultdict(list)

    for p in html_pages:
        if p.title:
            by_title[p.title.strip().lower()].append(p)
        if p.meta_description:
            by_desc[p.meta_description.strip().lower()].append(p)
        if p.content_hash and p.word_count > 0:
            by_hash[p.content_hash].append(p)

        # Empty or thin content
        if p.word_count == 0:
            issues.append(
                SEOIssue(
                    issue_id="CONT-001",
                    title="Empty Page Content",
                    category="content",
                    severity=Severity.HIGH,
                    kind=IssueKind.ERROR,
                    affected_url=p.normalized_url,
                    evidence="0 visible words extracted",
                    explanation="Pages with no visible text provide no content for users or search engines (may indicate JS-only rendering).",
                    remediation="Ensure meaningful server-rendered or pre-rendered HTML content is present (or re-test with --render-js).",
                    verification="Re-inspect with `--render-js` and confirm visible word count > 0.",
                )
            )
        elif p.is_indexable and p.word_count < acfg.thin_content_words:
            issues.append(
                SEOIssue(
                    issue_id="CONT-002",
                    title="Thin Content Candidate",
                    category="content",
                    severity=Severity.MEDIUM,
                    kind=IssueKind.RECOMMENDATION,
                    affected_url=p.normalized_url,
                    evidence=f"Word count is {p.word_count} (< {acfg.thin_content_words} threshold); content-to-HTML ratio: {p.content_to_html_ratio}",
                    explanation="Pages with very little unique text may underperform for competitive queries (context-dependent; e.g. utility/contact pages may be intentionally brief).",
                    remediation="Review whether the page should be expanded with helpful detail or consolidated/noindexed.",
                    verification="Review page intent and word count.",
                    requires_human_review=True,
                )
            )

    # Duplicate titles (and potential keyword cannibalization candidates)
    for title_norm, group in by_title.items():
        if len(group) > 1:
            urls = [g.normalized_url for g in group]
            for g in group:
                issues.append(
                    SEOIssue(
                        issue_id="CONT-003",
                        title="Duplicate Title Tag",
                        category="content",
                        severity=Severity.HIGH,
                        kind=IssueKind.ERROR,
                        affected_url=g.normalized_url,
                        evidence=f"Title '{g.title}' shared across {len(group)} pages: {', '.join(urls[:4])}",
                        explanation="Duplicate titles make it harder for search engines to differentiate pages and may indicate keyword cannibalization.",
                        remediation="Write a unique, descriptive <title> for each indexable URL.",
                        verification="Re-crawl and verify unique titles across all indexable pages.",
                        requires_human_review=True,
                    )
                )

    # Duplicate meta descriptions
    for desc_norm, group in by_desc.items():
        if len(group) > 1:
            urls = [g.normalized_url for g in group]
            for g in group:
                issues.append(
                    SEOIssue(
                        issue_id="CONT-004",
                        title="Duplicate Meta Description",
                        category="content",
                        severity=Severity.MEDIUM,
                        kind=IssueKind.WARNING,
                        affected_url=g.normalized_url,
                        evidence=f"Meta description shared across {len(group)} pages: {', '.join(urls[:4])}",
                        explanation="Duplicate descriptions reduce snippet differentiation in search results.",
                        remediation="Provide a unique meta description tailored to each page.",
                        verification="Re-crawl and verify unique meta descriptions.",
                    )
                )

    # Exact duplicate content
    for chash, group in by_hash.items():
        indexable_group = [g for g in group if g.is_indexable]
        if len(indexable_group) > 1:
            urls = [g.normalized_url for g in indexable_group]
            for g in indexable_group:
                issues.append(
                    SEOIssue(
                        issue_id="CONT-005",
                        title="Exact Duplicate Indexable Content",
                        category="content",
                        severity=Severity.HIGH,
                        kind=IssueKind.ERROR,
                        affected_url=g.normalized_url,
                        evidence=f"Identical visible text hash across {len(indexable_group)} indexable pages: {', '.join(urls[:4])}",
                        explanation="Multiple indexable URLs serving identical content split ranking signals and waste crawl budget.",
                        remediation="Consolidate with 301 redirects or self-consistent canonical tags.",
                        verification="Verify only one canonical URL remains indexable for this content.",
                        requires_human_review=True,
                    )
                )

    # Near-duplicate content (SimHash, bounded pairwise check on indexable pages)
    indexable_pages = [p for p in html_pages if p.is_indexable and p.word_count >= 50]
    seen_pairs: set[tuple[str, str]] = set()
    limit = min(len(indexable_pages), 300)
    for i in range(limit):
        for j in range(i + 1, limit):
            pa, pb = indexable_pages[i], indexable_pages[j]
            if pa.content_hash == pb.content_hash:
                continue
            sim = simhash_similarity(pa.simhash, pb.simhash)
            if sim >= acfg.near_duplicate_threshold:
                pair = (pa.normalized_url, pb.normalized_url)
                if pair not in seen_pairs:
                    seen_pairs.add(pair)
                    issues.append(
                        SEOIssue(
                            issue_id="CONT-006",
                            title="Near-Duplicate / Cannibalization Candidate",
                            category="content",
                            severity=Severity.MEDIUM,
                            kind=IssueKind.RECOMMENDATION,
                            affected_url=pa.normalized_url,
                            evidence=f"SimHash similarity {sim:.0%} with {pb.normalized_url}",
                            explanation="High textual similarity suggests potential duplicate content or keyword cannibalization.",
                            remediation="Review both pages to differentiate intent, merge overlapping content, or canonicalize.",
                            verification="Human editorial review of both URLs.",
                            requires_human_review=True,
                        )
                    )

    return issues

