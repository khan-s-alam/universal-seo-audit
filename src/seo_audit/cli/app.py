"""Typer CLI application for Universal SEO Audit."""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn
from rich.table import Table

from seo_audit.analyzers.content import analyze_content
from seo_audit.analyzers.images import analyze_images
from seo_audit.analyzers.sitemap_robots import analyze_sitemaps_and_robots
from seo_audit.analyzers.technical import analyze_technical_seo
from seo_audit.config import AppConfig, load_config
from seo_audit.crawler.engine import CrawlEngine
from seo_audit.models import SEOIssue
from seo_audit.performance.lighthouse import run_lighthouse_suite
from seo_audit.reports.generator import compute_summary, generate_all_reports
from seo_audit.security.ssrf import SSRFError, validate_url_ssrf
from seo_audit.storage.database import (
    ScanDatabase,
    delete_scan_data,
    find_scan_dir,
    list_all_scans,
)
from seo_audit.utils.url import extract_domain, normalize_url

app = typer.Typer(
    name="seo-audit",
    help="Universal, technology-agnostic CLI website SEO crawler and audit report generator.",
    no_args_is_help=True,
)
console = Console()


def _generate_scan_id() -> str:
    ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    short = uuid.uuid4().hex[:6]
    return f"{ts}-{short}"


def _run_analyzers_and_reports(
    engine: CrawlEngine,
    db: ScanDatabase,
    config: AppConfig,
    scan_id: str,
    target_url: str,
    domain: str,
    output_dir: Path,
) -> Path:
    pages = db.load_pages()
    sitemap_analysis, sitemap_issues = analyze_sitemaps_and_robots(
        pages, engine.robots_info, engine.sitemap_result
    )
    tech_issues = analyze_technical_seo(pages, config)
    content_issues = analyze_content(pages, config)
    image_issues = analyze_images(pages, config)
    lh_results, lh_issues = run_lighthouse_suite(pages, config)

    all_issues: list[SEOIssue] = [
        *tech_issues,
        *sitemap_issues,
        *content_issues,
        *image_issues,
        *lh_issues,
    ]
    sev_order = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    all_issues.sort(key=lambda i: (sev_order.get(i.severity.value, 9), i.issue_id))

    counts = db.count_frontier()
    summary = compute_summary(
        scan_id=scan_id,
        target_url=target_url,
        domain=domain,
        pages=pages,
        issues=all_issues,
        sitemap_analysis=sitemap_analysis,
        total_discovered=counts.get("total", len(pages)),
        status="completed",
    )

    db.save_issues(all_issues)
    db.save_lighthouse_results(lh_results)
    db.save_summary_and_sitemap(summary, sitemap_analysis)

    return generate_all_reports(
        output_dir=output_dir,
        summary=summary,
        sitemap_analysis=sitemap_analysis,
        pages=pages,
        issues=all_issues,
        lighthouse_results=lh_results,
    )


def _print_scan_summary(summary_dir: Path, db: ScanDatabase) -> None:
    summary, _ = db.load_summary_and_sitemap()
    if not summary:
        return
    table = Table(title=f"SEO Audit Summary — {summary.domain} ({summary.scan_id})")
    table.add_column("Metric", style="cyan")
    table.add_column("Value", style="bold")
    table.add_row("URLs Discovered / Crawled", f"{summary.total_urls_discovered} / {summary.urls_crawled}")
    table.add_row("Indexable / Non-Indexable", f"{summary.indexable_pages} / {summary.non_indexable_pages}")
    table.add_row("Broken URLs (4xx/5xx)", str(summary.broken_urls))
    table.add_row("Redirected URLs", str(summary.redirected_urls))
    table.add_row(
        "Issues (C / H / M / L)",
        f"{summary.issues_by_severity.get('critical', 0)} / "
        f"{summary.issues_by_severity.get('high', 0)} / "
        f"{summary.issues_by_severity.get('medium', 0)} / "
        f"{summary.issues_by_severity.get('low', 0)}",
    )
    table.add_row("Reports Directory", str(summary_dir.resolve()))
    console.print(table)


@app.command()
def scan(
    url: str = typer.Argument(..., help="Target website root URL (e.g. https://example.com)"),
    max_pages: Optional[int] = typer.Option(None, "--max-pages", help="Maximum pages to crawl."),
    render_js: bool = typer.Option(False, "--render-js", help="Enable Playwright JS rendering."),
    full: bool = typer.Option(False, "--full", help="Run full audit including Lighthouse performance tests."),
    concurrency: Optional[int] = typer.Option(None, "--concurrency", help="Concurrent requests."),
    config_path: Optional[Path] = typer.Option(None, "--config", help="Path to config.yaml."),
    output_dir: Optional[Path] = typer.Option(None, "--output-dir", help="Custom reports root directory."),
    allow_local: bool = typer.Option(False, "--allow-local", help="Allow localhost/private IPs (for local testing only)."),
) -> None:
    """Crawl a website and generate comprehensive SEO audit reports."""
    cfg = load_config(config_path)
    if max_pages is not None:
        cfg.crawler.max_pages = max_pages
    if render_js:
        cfg.crawler.render_js = True
    if full:
        cfg.performance.enabled = True
    if concurrency is not None:
        cfg.crawler.concurrency = concurrency
    if allow_local:
        cfg.security.allow_local = True
    if output_dir is not None:
        cfg.output.reports_dir = str(output_dir)

    norm_url = normalize_url(url, query_config=cfg.crawler.query_params)
    if not norm_url:
        console.print(f"[red]Invalid URL:[/red] {url}")
        raise typer.Exit(code=1)

    try:
        validate_url_ssrf(norm_url, allow_local=cfg.security.allow_local)
    except SSRFError as exc:
        console.print(f"[red]SSRF Protection Blocked URL:[/red] {exc}")
        raise typer.Exit(code=1)

    domain = extract_domain(norm_url)
    scan_id = _generate_scan_id()
    scan_dir = Path(cfg.output.reports_dir) / domain / scan_id
    db = ScanDatabase(scan_dir / "crawl-data.sqlite")
    db.init_scan(scan_id, norm_url, domain, cfg.model_dump())

    console.print(f"[bold cyan]Starting SEO Audit[/bold cyan] | Scan ID: [bold]{scan_id}[/bold] | Target: {norm_url}")

    try:
        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            console=console,
        ) as progress:
            task = progress.add_task("Crawling website...", total=None)

            def _on_progress(crawled: int, discovered: int, current_url: str) -> None:
                progress.update(
                    task,
                    description=f"Crawled {crawled} (discovered {discovered}): {current_url[:70]}",
                )

            engine = CrawlEngine(cfg, db, norm_url, progress_cb=_on_progress)
            asyncio.run(engine.run(is_resume=False))
            progress.update(task, description="Analyzing pages & generating reports...")
            _run_analyzers_and_reports(engine, db, cfg, scan_id, norm_url, domain, scan_dir)

        _print_scan_summary(scan_dir, db)
    finally:
        db.close()


@app.command()
def resume(
    scan_id: str = typer.Option(..., "--scan-id", help="Scan ID to resume."),
    reports_dir: Path = typer.Option(Path("reports"), "--reports-dir", help="Reports root directory."),
) -> None:
    """Resume an interrupted crawl from its SQLite frontier."""
    scan_dir = find_scan_dir(scan_id, reports_dir)
    if not scan_dir:
        console.print(f"[red]Scan ID not found:[/red] {scan_id}")
        raise typer.Exit(code=1)

    db = ScanDatabase(scan_dir / "crawl-data.sqlite")
    try:
        rec = db.get_scan_record()
        if not rec:
            console.print("[red]Corrupted scan database: missing scan record.[/red]")
            raise typer.Exit(code=1)
        import json

        cfg = AppConfig.model_validate(json.loads(rec["config_json"]))
        target_url = rec["target_url"]
        domain = rec["domain"]

        console.print(f"[bold cyan]Resuming Scan[/bold cyan] {scan_id} ({target_url})")
        engine = CrawlEngine(cfg, db, target_url)
        asyncio.run(engine.run(is_resume=True))
        _run_analyzers_and_reports(engine, db, cfg, scan_id, target_url, domain, scan_dir)
        _print_scan_summary(scan_dir, db)
    finally:
        db.close()


@app.command()
def report(
    scan_id: str = typer.Option(..., "--scan-id", help="Scan ID to regenerate reports for."),
    reports_dir: Path = typer.Option(Path("reports"), "--reports-dir", help="Reports root directory."),
) -> None:
    """Regenerate HTML, JSON, CSV, and Markdown reports from persisted SQLite data."""
    scan_dir = find_scan_dir(scan_id, reports_dir)
    if not scan_dir:
        console.print(f"[red]Scan ID not found:[/red] {scan_id}")
        raise typer.Exit(code=1)

    db = ScanDatabase(scan_dir / "crawl-data.sqlite")
    try:
        summary, sitemap = db.load_summary_and_sitemap()
        pages = db.load_pages()
        issues = db.load_issues()
        lh = db.load_lighthouse_results()
        if not summary or not sitemap:
            console.print("[red]Scan has no completed summary yet. Run `resume` first.[/red]")
            raise typer.Exit(code=1)
        out = generate_all_reports(scan_dir, summary, sitemap, pages, issues, lh)
        console.print(f"[green]Reports regenerated in:[/green] {out.resolve()}")
    finally:
        db.close()


@app.command()
def compare(
    before: str = typer.Option(..., "--before", help="Baseline Scan ID."),
    after: str = typer.Option(..., "--after", help="Follow-up Scan ID."),
    reports_dir: Path = typer.Option(Path("reports"), "--reports-dir", help="Reports root directory."),
) -> None:
    """Compare two historical scans to verify fixes and detect regressions."""
    dir_a = find_scan_dir(before, reports_dir)
    dir_b = find_scan_dir(after, reports_dir)
    if not dir_a or not dir_b:
        console.print("[red]One or both Scan IDs could not be found.[/red]")
        raise typer.Exit(code=1)

    db_a = ScanDatabase(dir_a / "crawl-data.sqlite")
    db_b = ScanDatabase(dir_b / "crawl-data.sqlite")
    try:
        sum_a, _ = db_a.load_summary_and_sitemap()
        sum_b, _ = db_b.load_summary_and_sitemap()
        iss_a = db_a.load_issues()
        iss_b = db_b.load_issues()

        set_a = {(i.issue_id, i.affected_url) for i in iss_a}
        set_b = {(i.issue_id, i.affected_url) for i in iss_b}
        resolved = set_a - set_b
        new_issues = set_b - set_a

        table = Table(title=f"Scan Comparison: {before} -> {after}")
        table.add_column("Metric", style="cyan")
        table.add_column("Before", justify="right")
        table.add_column("After", justify="right")
        if sum_a and sum_b:
            table.add_row("URLs Crawled", str(sum_a.urls_crawled), str(sum_b.urls_crawled))
            table.add_row("Indexable Pages", str(sum_a.indexable_pages), str(sum_b.indexable_pages))
            table.add_row("Broken URLs", str(sum_a.broken_urls), str(sum_b.broken_urls))
        table.add_row("Total Issues", str(len(iss_a)), str(len(iss_b)))
        table.add_row("Resolved Issues", "—", f"[green]{len(resolved)}[/green]")
        table.add_row("New Issues", "—", f"[red]{len(new_issues)}[/red]")
        console.print(table)
    finally:
        db_a.close()
        db_b.close()


@app.command()
def inspect(
    url: str = typer.Argument(..., help="Single URL to inspect."),
    render_js: bool = typer.Option(False, "--render-js", help="Enable Playwright JS rendering."),
    allow_local: bool = typer.Option(False, "--allow-local", help="Allow localhost/private IPs."),
    config_path: Optional[Path] = typer.Option(None, "--config", help="Path to config.yaml."),
) -> None:
    """Inspect a single URL immediately without a full site crawl."""
    cfg = load_config(config_path)
    cfg.crawler.max_pages = 1
    cfg.crawler.max_depth = 0
    cfg.crawler.discover_sitemaps = False
    if render_js:
        cfg.crawler.render_js = True
    if allow_local:
        cfg.security.allow_local = True

    norm_url = normalize_url(url, query_config=cfg.crawler.query_params)
    if not norm_url:
        console.print(f"[red]Invalid URL:[/red] {url}")
        raise typer.Exit(code=1)

    try:
        validate_url_ssrf(norm_url, allow_local=cfg.security.allow_local)
    except SSRFError as exc:
        console.print(f"[red]SSRF Blocked:[/red] {exc}")
        raise typer.Exit(code=1)

    import tempfile

    with tempfile.TemporaryDirectory() as tmpdir:
        db = ScanDatabase(Path(tmpdir) / "inspect.sqlite")
        try:
            db.init_scan("inspect", norm_url, extract_domain(norm_url), cfg.model_dump())
            engine = CrawlEngine(cfg, db, norm_url)
            pages = asyncio.run(engine.run(is_resume=False))
            if not pages:
                console.print("[red]No page data retrieved.[/red]")
                raise typer.Exit(code=1)
            page = pages[0]
            issues = analyze_technical_seo(pages, cfg)

            table = Table(title=f"Page Inspection: {page.normalized_url}")
            table.add_column("Field", style="cyan")
            table.add_column("Value")
            table.add_row("Status Code", str(page.status_code or page.error))
            table.add_row("Final URL", page.final_url)
            table.add_row("Indexable", f"{page.is_indexable} ({page.non_indexable_reason or 'OK'})")
            table.add_row("Title", page.title or "[red]Missing[/red]")
            table.add_row("Meta Description", page.meta_description or "[yellow]Missing[/yellow]")
            table.add_row("Canonical", page.canonical_url or "[yellow]Missing[/yellow]")
            table.add_row("H1 Count / H1s", f"{len(page.h1)}: {page.h1[:2]}")
            table.add_row("Word Count", str(page.word_count))
            table.add_row("Load Time", f"{page.load_time_ms} ms")
            table.add_row("Schemas", str(len(page.schemas)))
            table.add_row("Issues Found", str(len(issues)))
            console.print(table)
            for iss in issues:
                console.print(f"  - [{iss.severity.value.upper()}] {iss.issue_id} {iss.title}: {iss.evidence}")
        finally:
            db.close()


@app.command(name="list")
def list_scans(
    reports_dir: Path = typer.Option(Path("reports"), "--reports-dir", help="Reports root directory."),
) -> None:
    """List all saved SEO audit scans."""
    scans = list_all_scans(reports_dir)
    if not scans:
        console.print("No saved scans found.")
        return
    table = Table(title="Saved SEO Audit Scans")
    table.add_column("Scan ID", style="cyan")
    table.add_column("Domain")
    table.add_column("Status")
    table.add_column("Started At")
    for s in scans:
        table.add_row(s["scan_id"], s["domain"], s["status"], s["started_at"])
    console.print(table)


@app.command()
def delete(
    scan_id: str = typer.Option(..., "--scan-id", help="Scan ID to delete."),
    reports_dir: Path = typer.Option(Path("reports"), "--reports-dir", help="Reports root directory."),
) -> None:
    """Delete a saved scan and its report/SQLite data."""
    if delete_scan_data(scan_id, reports_dir):
        console.print(f"[green]Deleted scan:[/green] {scan_id}")
    else:
        console.print(f"[red]Scan ID not found:[/red] {scan_id}")
        raise typer.Exit(code=1)


def main() -> None:
    app()


if __name__ == "__main__":
    main()

