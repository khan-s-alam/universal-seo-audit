"""Google Lighthouse CLI integration for lab performance audits."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Optional

from seo_audit.config import AppConfig
from seo_audit.models import (
    CrawlPage,
    IssueKind,
    LighthouseOpportunity,
    LighthouseResult,
    SEOIssue,
    Severity,
)
from seo_audit.security.ssrf import SSRFError, validate_url_ssrf


def _sanitized_env() -> dict[str, str]:
    """Return subprocess environment, clearing broken OPENSSL_CONF if unreadable."""
    env = dict(os.environ)
    openssl_conf = env.get("OPENSSL_CONF")
    if openssl_conf and not Path(openssl_conf).is_file():
        env.pop("OPENSSL_CONF", None)
    return env


def select_representative_urls(
    pages: list[CrawlPage], max_urls: int = 5
) -> list[str]:
    """Pick homepage plus representative HTTP 200 HTML pages across depths/templates."""
    ok_pages = [
        p
        for p in pages
        if p.status_code == 200 and (not p.content_type or "html" in p.content_type)
    ]
    if not ok_pages:
        return []
    selected: list[str] = [ok_pages[0].final_url]
    for p in ok_pages[1:]:
        if len(selected) >= max_urls:
            break
        if p.final_url not in selected:
            selected.append(p.final_url)
    return selected


def run_lighthouse_for_url(
    url: str,
    form_factor: str = "mobile",
    timeout_seconds: int = 60,
    allow_local: bool = False,
) -> LighthouseResult:
    """Invoke Lighthouse CLI for a single URL and form factor."""
    lh_bin = shutil.which("lighthouse")
    if not lh_bin:
        return LighthouseResult(
            url=url,
            form_factor=form_factor,
            available=False,
            error="Lighthouse CLI ('lighthouse') not found on PATH. Install via `npm install -g lighthouse`.",
        )

    try:
        validate_url_ssrf(url, allow_local=allow_local)
    except SSRFError as exc:
        return LighthouseResult(
            url=url,
            form_factor=form_factor,
            available=False,
            error=f"SSRF blocked: {exc}",
        )

    with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as tmp:
        out_path = Path(tmp.name)

    cmd = [
        lh_bin,
        url,
        "--output=json",
        f"--output-path={out_path}",
        "--quiet",
        '--chrome-flags=--headless --no-sandbox --disable-gpu',
    ]
    if form_factor == "desktop":
        cmd.append("--preset=desktop")

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            env=_sanitized_env(),
        )
        if proc.returncode != 0 or not out_path.exists():
            return LighthouseResult(
                url=url,
                form_factor=form_factor,
                available=False,
                error=f"Lighthouse exited with code {proc.returncode}: {proc.stderr.strip()[:300]}",
            )
        data = json.loads(out_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return LighthouseResult(
            url=url,
            form_factor=form_factor,
            available=False,
            error=f"Lighthouse execution error: {exc}",
        )
    finally:
        out_path.unlink(missing_ok=True)

    cats = data.get("categories", {})
    audits = data.get("audits", {})

    def _score(cat_key: str) -> Optional[float]:
        val = cats.get(cat_key, {}).get("score")
        return round(float(val) * 100.0, 1) if val is not None else None

    def _num(audit_key: str) -> Optional[float]:
        val = audits.get(audit_key, {}).get("numericValue")
        return round(float(val), 2) if val is not None else None

    opportunities: list[LighthouseOpportunity] = []
    diagnostics: list[LighthouseOpportunity] = []
    for aid, audit in audits.items():
        details = audit.get("details") or {}
        dtype = details.get("type")
        score = audit.get("score")
        if dtype == "opportunity" and score is not None and score < 0.9:
            opportunities.append(
                LighthouseOpportunity(
                    id=aid,
                    title=audit.get("title", aid),
                    description=audit.get("description", ""),
                    score=score,
                    display_value=audit.get("displayValue"),
                )
            )
        elif dtype in ("table", "list") and score is not None and score < 0.9:
            diagnostics.append(
                LighthouseOpportunity(
                    id=aid,
                    title=audit.get("title", aid),
                    description=audit.get("description", ""),
                    score=score,
                    display_value=audit.get("displayValue"),
                )
            )

    return LighthouseResult(
        url=url,
        form_factor=form_factor,
        available=True,
        performance_score=_score("performance"),
        accessibility_score=_score("accessibility"),
        best_practices_score=_score("best-practices"),
        seo_score=_score("seo"),
        lcp_ms=_num("largest-contentful-paint"),
        cls=_num("cumulative-layout-shift"),
        tbt_ms=_num("total-blocking-time"),
        fcp_ms=_num("first-contentful-paint"),
        speed_index_ms=_num("speed-index"),
        opportunities=opportunities[:10],
        diagnostics=diagnostics[:10],
    )


def run_lighthouse_suite(
    pages: list[CrawlPage], config: AppConfig
) -> tuple[list[LighthouseResult], list[SEOIssue]]:
    """Run Lighthouse on selected representative pages and convert findings into SEOIssues."""
    pcfg = config.performance
    if not pcfg.enabled:
        return [], []

    urls = select_representative_urls(pages, max_urls=pcfg.max_urls)
    results: list[LighthouseResult] = []
    issues: list[SEOIssue] = []

    lh_bin = shutil.which("lighthouse")
    if not lh_bin and urls:
        res = LighthouseResult(
            url=urls[0],
            form_factor=pcfg.form_factors[0] if pcfg.form_factors else "mobile",
            available=False,
            error="Lighthouse CLI ('lighthouse') is not installed or not on PATH.",
        )
        results.append(res)
        return results, issues

    for url in urls:
        for ff in pcfg.form_factors:
            res = run_lighthouse_for_url(
                url,
                form_factor=ff,
                timeout_seconds=pcfg.timeout_seconds,
                allow_local=config.security.allow_local,
            )
            results.append(res)
            if res.available and res.performance_score is not None:
                if res.performance_score < 50:
                    issues.append(
                        SEOIssue(
                            issue_id="PERF-001",
                            title=f"Low Lighthouse Performance Score ({ff})",
                            category="performance",
                            severity=Severity.HIGH,
                            kind=IssueKind.WARNING,
                            affected_url=url,
                            evidence=f"Lighthouse lab performance score: {res.performance_score}/100 (LCP: {res.lcp_ms} ms, CLS: {res.cls}, TBT: {res.tbt_ms} ms)",
                            explanation="Slow lab performance metrics indicate rendering bottlenecks (note: lab data differs from CrUX real-user field data).",
                            remediation="Address top Lighthouse opportunities such as render-blocking resources, image sizing, and unused JS.",
                            verification="Re-run Lighthouse audit and verify Performance score >= 80.",
                        )
                    )
                elif res.performance_score < 80:
                    issues.append(
                        SEOIssue(
                            issue_id="PERF-002",
                            title=f"Moderate Lighthouse Performance Score ({ff})",
                            category="performance",
                            severity=Severity.MEDIUM,
                            kind=IssueKind.RECOMMENDATION,
                            affected_url=url,
                            evidence=f"Lighthouse lab performance score: {res.performance_score}/100",
                            explanation="There are optimization opportunities to improve lab loading speed.",
                            remediation="Review Lighthouse opportunities and diagnostics in PERFORMANCE.md.",
                            verification="Re-run Lighthouse audit.",
                        )
                    )

    return results, issues

