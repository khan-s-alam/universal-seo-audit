"""End-to-end crawl, resume, and reporting tests against LocalTestSite routes."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx

from seo_audit.analyzers.content import analyze_content
from seo_audit.analyzers.images import analyze_images
from seo_audit.analyzers.sitemap_robots import analyze_sitemaps_and_robots
from seo_audit.analyzers.technical import analyze_technical_seo
from seo_audit.config import AppConfig
from seo_audit.crawler.engine import CrawlEngine
from seo_audit.reports.generator import compute_summary, generate_all_reports
from seo_audit.storage.database import ScanDatabase
from tests.fixtures.test_site import _build_routes


def _make_mock_transport(base_url: str) -> httpx.MockTransport:
    routes = _build_routes(base_url)

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path or "/"
        if path in routes:
            status, ctype, hdrs, body = routes[path]
            headers = {"Content-Type": ctype, **hdrs}
            content = b"" if request.method == "HEAD" else body.encode("utf-8")
            return httpx.Response(status, headers=headers, content=content)
        return httpx.Response(404, headers={"Content-Type": "text/html"}, content=b"<h1>404</h1>")

    return httpx.MockTransport(handler)


def test_e2e_crawl_detects_planted_issues(tmp_path: Path):
    base_url = "http://127.0.0.1:8765"
    transport = _make_mock_transport(base_url)

    cfg = AppConfig()
    cfg.security.allow_local = True
    cfg.crawler.crawl_delay = 0.0
    cfg.crawler.max_pages = 50

    db_path = tmp_path / "crawl-data.sqlite"
    db = ScanDatabase(db_path)
    db.init_scan("test-e2e", base_url, "127.0.0.1", cfg.model_dump())

    engine = CrawlEngine(cfg, db, base_url, transport=transport)
    pages = asyncio.run(engine.run(is_resume=False))

    sm_analysis, sm_issues = analyze_sitemaps_and_robots(
        pages, engine.robots_info, engine.sitemap_result
    )
    issues = (
        analyze_technical_seo(pages, cfg)
        + sm_issues
        + analyze_content(pages, cfg)
        + analyze_images(pages, cfg)
    )
    found_ids = {i.issue_id for i in issues}

    # Verify planted SEO defects were caught
    assert "TECH-003" in found_ids  # 404 page
    assert "TECH-006" in found_ids  # redirect chain
    assert "TECH-010" in found_ids  # missing H1
    assert "TECH-015" in found_ids  # broken internal link
    assert "TECH-016" in found_ids  # orphan page
    assert "META-001" in found_ids  # missing title
    assert "META-004" in found_ids  # missing description
    assert "SITE-005" in found_ids  # redirected sitemap URL
    assert "SITE-006" in found_ids  # non-indexable sitemap URL
    assert "CONT-003" in found_ids  # duplicate title
    assert "CONT-005" in found_ids  # exact duplicate content
    assert "SCHEMA-001" in found_ids  # invalid JSON-LD / missing Article props
    assert "IMG-001" in found_ids  # broken image
    assert "IMG-002" in found_ids  # missing alt

    summary = compute_summary(
        "test-e2e", base_url, "127.0.0.1", pages, issues, sm_analysis, len(pages)
    )
    out_dir = generate_all_reports(tmp_path / "rep", summary, sm_analysis, pages, issues, [])
    assert (out_dir / "dashboard.html").exists()
    assert (out_dir / "AI-FIX-PROMPT.md").exists()
    report_json = json.loads((out_dir / "seo-report.json").read_text(encoding="utf-8"))
    assert report_json["summary"]["urls_crawled"] >= 10
    db.close()


def test_resume_interrupted_crawl(tmp_path: Path):
    base_url = "http://127.0.0.1:8765"
    transport = _make_mock_transport(base_url)

    cfg = AppConfig()
    cfg.security.allow_local = True
    cfg.crawler.crawl_delay = 0.0
    cfg.crawler.max_pages = 2  # Stop early to simulate partial crawl

    db_path = tmp_path / "resume.sqlite"
    db = ScanDatabase(db_path)
    db.init_scan("test-resume", base_url, "127.0.0.1", cfg.model_dump())

    engine1 = CrawlEngine(cfg, db, base_url, transport=transport)
    pages_part1 = asyncio.run(engine1.run(is_resume=False))
    assert len(pages_part1) == 2

    # Resume with higher max_pages
    cfg.crawler.max_pages = 50
    engine2 = CrawlEngine(cfg, db, base_url, transport=transport)
    pages_part2 = asyncio.run(engine2.run(is_resume=True))
    assert len(pages_part2) >= 10
    db.close()
