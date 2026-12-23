"""Unit tests for URL normalization, SSRF, parsing, analyzers, and reporting."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from seo_audit.analyzers.content import analyze_content
from seo_audit.analyzers.structured_data import extract_and_validate_schemas
from seo_audit.analyzers.technical import analyze_technical_seo
from seo_audit.config import AppConfig, QueryParamsConfig
from seo_audit.models import CrawlPage, SitemapAnalysis
from seo_audit.parsers.html_parser import parse_html_page
from seo_audit.reports.generator import compute_summary, generate_all_reports
from seo_audit.security.ssrf import SSRFError, validate_url_ssrf
from seo_audit.utils.url import normalize_url


def test_url_normalization_preserves_meaningful_params():
    u1 = normalize_url("HTTPS://Example.COM:443/path/?b=2&a=1#section")
    assert u1 == "https://example.com/path?a=1&b=2"

    u2 = normalize_url(
        "https://example.com/page/?utm_source=x&id=42",
        query_config=QueryParamsConfig(mode="strip_tracking"),
    )
    assert u2 == "https://example.com/page?id=42"

    assert normalize_url("mailto:test@example.com") is None
    assert normalize_url("javascript:void(0)") is None


def test_ssrf_blocks_local_and_private_ips():
    for bad in (
        "http://127.0.0.1/admin",
        "http://localhost:8080/",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.1/",
        "http://192.168.1.1/",
        "ftp://example.com/file",
    ):
        with pytest.raises(SSRFError):
            validate_url_ssrf(bad, allow_local=False)

    # Opt-in allow_local permits loopback for local test suite
    ips = validate_url_ssrf("http://127.0.0.1:8000/", allow_local=True)
    assert ips == ["127.0.0.1"]


def test_html_parser_extracts_metadata_headings_links_and_images():
    html = """<!DOCTYPE html>
    <html lang="en">
    <head>
      <meta charset="utf-8" />
      <meta name="viewport" content="width=device-width, initial-scale=1" />
      <title>Sample Page Title</title>
      <meta name="description" content="Sample description." />
      <link rel="canonical" href="https://example.com/sample" />
    </head>
    <body>
      <h1>Main Heading</h1>
      <h2>Sub Heading</h2>
      <a href="/internal">Internal</a>
      <a href="https://other.org/ext" rel="nofollow">External</a>
      <img src="/hero.webp" alt="Hero" width="800" height="400" loading="lazy" />
    </body>
    </html>"""
    page = CrawlPage(
        url="https://example.com/sample",
        normalized_url="https://example.com/sample",
        final_url="https://example.com/sample",
        status_code=200,
        html_size_bytes=len(html.encode("utf-8")),
    )
    parse_html_page(page, html, {}, "https://example.com")
    assert page.title == "Sample Page Title"
    assert page.meta_description == "Sample description."
    assert page.canonical_url == "https://example.com/sample"
    assert page.h1 == ["Main Heading"]
    assert page.h2 == ["Sub Heading"]
    assert page.lang == "en"
    assert len(page.internal_links) == 1
    assert len(page.external_links) == 1
    assert page.images[0].image_format == "webp"


def test_structured_data_validation():
    html = """
    <script type="application/ld+json">{ bad json }</script>
    <script type="application/ld+json">
    {"@context": "https://schema.org", "@type": "JobPosting", "title": "Engineer"}
    </script>
    """
    entities = extract_and_validate_schemas(html, "https://example.com/job")
    assert len(entities) == 2
    assert not entities[0].is_valid
    assert not entities[1].is_valid
    assert any("description" in e for e in entities[1].errors)


def test_duplicate_detection_and_report_generation(tmp_path: Path):
    cfg = AppConfig()
    p1 = CrawlPage(
        url="https://example.com/a",
        normalized_url="https://example.com/a",
        final_url="https://example.com/a",
        status_code=200,
        title="Same Title",
        word_count=100,
        content_hash="abc123",
    )
    p2 = CrawlPage(
        url="https://example.com/b",
        normalized_url="https://example.com/b",
        final_url="https://example.com/b",
        status_code=200,
        title="Same Title",
        word_count=100,
        content_hash="abc123",
    )
    issues = analyze_technical_seo([p1, p2], cfg) + analyze_content([p1, p2], cfg)
    issue_ids = {i.issue_id for i in issues}
    assert "CONT-003" in issue_ids  # duplicate title
    assert "CONT-005" in issue_ids  # exact duplicate content

    sm = SitemapAnalysis()
    summary = compute_summary("scan-1", "https://example.com", "example.com", [p1, p2], issues, sm, 2)
    out = generate_all_reports(tmp_path / "out", summary, sm, [p1, p2], issues, [])

    for fname in (
        "index.html",
        "dashboard.html",
        "seo-report.json",
        "AI-FIX-PROMPT.md",
        "ALL-ISSUES.csv",
        "URL-INVENTORY.csv",
        "INITIAL-AUDIT.md",
    ):
        assert (out / fname).exists()

    data = json.loads((out / "seo-report.json").read_text(encoding="utf-8"))
    assert data["summary"]["scan_id"] == "scan-1"

