"""SQLite storage layer for crawl persistence, resuming, and historical comparison."""

from __future__ import annotations

import json
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from seo_audit.models import (
    CrawlPage,
    LighthouseResult,
    SEOIssue,
    ScanSummary,
    SitemapAnalysis,
)


SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS scans (
    scan_id TEXT PRIMARY KEY,
    target_url TEXT NOT NULL,
    domain TEXT NOT NULL,
    status TEXT NOT NULL,
    config_json TEXT NOT NULL,
    summary_json TEXT,
    sitemap_json TEXT,
    started_at TEXT NOT NULL,
    completed_at TEXT
);

CREATE TABLE IF NOT EXISTS frontier (
    url TEXT PRIMARY KEY,
    depth INTEGER NOT NULL DEFAULT 0,
    discovered_from TEXT,
    in_sitemap INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending', -- pending | in_progress | done | error
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pages (
    normalized_url TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    final_url TEXT NOT NULL,
    status_code INTEGER,
    depth INTEGER NOT NULL,
    is_indexable INTEGER NOT NULL,
    title TEXT,
    word_count INTEGER NOT NULL DEFAULT 0,
    page_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_url TEXT NOT NULL,
    target_url TEXT NOT NULL,
    anchor_text TEXT,
    is_internal INTEGER NOT NULL,
    status_code INTEGER
);

CREATE TABLE IF NOT EXISTS issues (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    issue_id TEXT NOT NULL,
    title TEXT NOT NULL,
    category TEXT NOT NULL,
    severity TEXT NOT NULL,
    kind TEXT NOT NULL,
    affected_url TEXT NOT NULL,
    issue_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS lighthouse_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    url TEXT NOT NULL,
    form_factor TEXT NOT NULL,
    result_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS crawl_errors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    url TEXT NOT NULL,
    error TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_frontier_status ON frontier(status);
CREATE INDEX IF NOT EXISTS idx_issues_severity ON issues(severity);
CREATE INDEX IF NOT EXISTS idx_links_target ON links(target_url);
"""


class ScanDatabase:
    """Manages SQLite persistence for a single scan."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA_SQL)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def init_scan(
        self,
        scan_id: str,
        target_url: str,
        domain: str,
        config_dict: dict[str, Any],
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            """
            INSERT OR REPLACE INTO scans
            (scan_id, target_url, domain, status, config_json, started_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (scan_id, target_url, domain, "running", json.dumps(config_dict), now),
        )
        self.conn.commit()

    def get_scan_record(self) -> Optional[dict[str, Any]]:
        row = self.conn.execute("SELECT * FROM scans LIMIT 1").fetchone()
        return dict(row) if row else None

    def enqueue_urls(
        self, items: list[tuple[str, int, Optional[str], bool]]
    ) -> int:
        """Insert URLs into frontier if not already present. Returns count added."""
        now = datetime.now(timezone.utc).isoformat()
        added = 0
        for url, depth, discovered_from, in_sitemap in items:
            cur = self.conn.execute(
                """
                INSERT OR IGNORE INTO frontier
                (url, depth, discovered_from, in_sitemap, status, updated_at)
                VALUES (?, ?, ?, ?, 'pending', ?)
                """,
                (url, depth, discovered_from, int(in_sitemap), now),
            )
            if cur.rowcount > 0:
                added += 1
            elif in_sitemap:
                self.conn.execute(
                    "UPDATE frontier SET in_sitemap = 1 WHERE url = ?", (url,)
                )
        self.conn.commit()
        return added

    def claim_next_batch(self, batch_size: int) -> list[dict[str, Any]]:
        """Claim up to batch_size pending URLs for crawling."""
        now = datetime.now(timezone.utc).isoformat()
        rows = self.conn.execute(
            """
            SELECT url, depth, discovered_from, in_sitemap
            FROM frontier
            WHERE status = 'pending'
            ORDER BY depth ASC, rowid ASC
            LIMIT ?
            """,
            (batch_size,),
        ).fetchall()
        result = [dict(r) for r in rows]
        if result:
            urls = [r["url"] for r in result]
            placeholders = ",".join("?" for _ in urls)
            self.conn.execute(
                f"UPDATE frontier SET status = 'in_progress', updated_at = ? WHERE url IN ({placeholders})",
                [now, *urls],
            )
            self.conn.commit()
        return result

    def reset_in_progress(self) -> int:
        """Reset interrupted in_progress URLs back to pending for resume."""
        now = datetime.now(timezone.utc).isoformat()
        cur = self.conn.execute(
            "UPDATE frontier SET status = 'pending', updated_at = ? WHERE status = 'in_progress'",
            (now,),
        )
        self.conn.commit()
        return cur.rowcount

    def mark_frontier_done(self, url: str, status: str = "done") -> None:
        now = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            "UPDATE frontier SET status = ?, updated_at = ? WHERE url = ?",
            (status, now, url),
        )
        self.conn.commit()

    def count_frontier(self) -> dict[str, int]:
        rows = self.conn.execute(
            "SELECT status, COUNT(*) as cnt FROM frontier GROUP BY status"
        ).fetchall()
        counts = {r["status"]: r["cnt"] for r in rows}
        counts["total"] = sum(counts.values())
        return counts

    def save_page(self, page: CrawlPage) -> None:
        self.conn.execute(
            """
            INSERT OR REPLACE INTO pages
            (normalized_url, url, final_url, status_code, depth, is_indexable, title, word_count, page_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                page.normalized_url,
                page.url,
                page.final_url,
                page.status_code,
                page.depth,
                int(page.is_indexable),
                page.title,
                page.word_count,
                page.model_dump_json(),
            ),
        )
        # Save links
        self.conn.execute("DELETE FROM links WHERE source_url = ?", (page.normalized_url,))
        for link in [*page.internal_links, *page.external_links]:
            self.conn.execute(
                """
                INSERT INTO links (source_url, target_url, anchor_text, is_internal, status_code)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    page.normalized_url,
                    link.target_url,
                    link.anchor_text,
                    int(link.is_internal),
                    link.status_code,
                ),
            )
        if page.error:
            self.conn.execute(
                "INSERT INTO crawl_errors (url, error, created_at) VALUES (?, ?, ?)",
                (page.normalized_url, page.error, datetime.now(timezone.utc).isoformat()),
            )
        self.conn.commit()

    def load_pages(self) -> list[CrawlPage]:
        rows = self.conn.execute("SELECT page_json FROM pages ORDER BY depth ASC, rowid ASC").fetchall()
        return [CrawlPage.model_validate_json(r["page_json"]) for r in rows]

    def save_issues(self, issues: list[SEOIssue]) -> None:
        self.conn.execute("DELETE FROM issues")
        for issue in issues:
            self.conn.execute(
                """
                INSERT INTO issues (issue_id, title, category, severity, kind, affected_url, issue_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    issue.issue_id,
                    issue.title,
                    issue.category,
                    issue.severity.value,
                    issue.kind.value,
                    issue.affected_url,
                    issue.model_dump_json(),
                ),
            )
        self.conn.commit()

    def load_issues(self) -> list[SEOIssue]:
        rows = self.conn.execute("SELECT issue_json FROM issues").fetchall()
        return [SEOIssue.model_validate_json(r["issue_json"]) for r in rows]

    def save_lighthouse_results(self, results: list[LighthouseResult]) -> None:
        self.conn.execute("DELETE FROM lighthouse_results")
        for res in results:
            self.conn.execute(
                "INSERT INTO lighthouse_results (url, form_factor, result_json) VALUES (?, ?, ?)",
                (res.url, res.form_factor, res.model_dump_json()),
            )
        self.conn.commit()

    def load_lighthouse_results(self) -> list[LighthouseResult]:
        rows = self.conn.execute("SELECT result_json FROM lighthouse_results").fetchall()
        return [LighthouseResult.model_validate_json(r["result_json"]) for r in rows]

    def save_summary_and_sitemap(
        self,
        summary: ScanSummary,
        sitemap: SitemapAnalysis,
    ) -> None:
        completed = summary.completed_at.isoformat() if summary.completed_at else None
        self.conn.execute(
            """
            UPDATE scans
            SET status = ?, summary_json = ?, sitemap_json = ?, completed_at = ?
            WHERE scan_id = ?
            """,
            (
                summary.status,
                summary.model_dump_json(),
                sitemap.model_dump_json(),
                completed,
                summary.scan_id,
            ),
        )
        self.conn.commit()

    def load_summary_and_sitemap(self) -> tuple[Optional[ScanSummary], Optional[SitemapAnalysis]]:
        row = self.conn.execute("SELECT summary_json, sitemap_json FROM scans LIMIT 1").fetchone()
        if not row:
            return None, None
        summary = ScanSummary.model_validate_json(row["summary_json"]) if row["summary_json"] else None
        sitemap = SitemapAnalysis.model_validate_json(row["sitemap_json"]) if row["sitemap_json"] else None
        return summary, sitemap


def find_scan_dir(scan_id: str, reports_root: Path = Path("reports")) -> Optional[Path]:
    """Locate a scan directory by SCAN_ID under reports/<domain>/<SCAN_ID>."""
    if not reports_root.exists():
        return None
    for domain_dir in reports_root.iterdir():
        if not domain_dir.is_dir():
            continue
        candidate = domain_dir / scan_id
        if candidate.is_dir() and (candidate / "crawl-data.sqlite").exists():
            return candidate
    return None


def list_all_scans(reports_root: Path = Path("reports")) -> list[dict[str, Any]]:
    """List all persisted scans across all domains."""
    results: list[dict[str, Any]] = []
    if not reports_root.exists():
        return results
    for db_file in reports_root.glob("*/*/crawl-data.sqlite"):
        try:
            db = ScanDatabase(db_file)
            rec = db.get_scan_record()
            db.close()
            if rec:
                rec["scan_dir"] = str(db_file.parent)
                results.append(rec)
        except Exception:
            continue
    results.sort(key=lambda r: r.get("started_at", ""), reverse=True)
    return results


def delete_scan_data(scan_id: str, reports_root: Path = Path("reports")) -> bool:
    """Delete a scan directory and its SQLite database."""
    scan_dir = find_scan_dir(scan_id, reports_root)
    if not scan_dir:
        return False
    shutil.rmtree(scan_dir)
    return True

