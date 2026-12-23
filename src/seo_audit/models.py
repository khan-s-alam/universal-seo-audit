"""Pydantic data models for Universal SEO Audit CLI."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field


class Severity(str, Enum):
    """Issue severity levels aligned with SEO triage."""

    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class IssueKind(str, Enum):
    """Distinguishes confirmed technical errors from optimization recommendations."""

    ERROR = "error"
    WARNING = "warning"
    RECOMMENDATION = "recommendation"


class RedirectHop(BaseModel):
    """Single hop in an HTTP redirect chain."""

    url: str
    status_code: int
    location: Optional[str] = None


class LinkInfo(BaseModel):
    """Extracted hyperlink from a crawled page."""

    source_url: str
    target_url: str
    anchor_text: str = ""
    is_internal: bool = True
    rel: list[str] = Field(default_factory=list)
    is_empty: bool = False
    status_code: Optional[int] = None


class ImageInfo(BaseModel):
    """Extracted image element and optional HTTP check metadata."""

    page_url: str
    src: str
    alt: Optional[str] = None
    width: Optional[str] = None
    height: Optional[str] = None
    loading: Optional[str] = None
    image_format: Optional[str] = None
    file_size_bytes: Optional[int] = None
    status_code: Optional[int] = None
    is_broken: bool = False


class SchemaEntity(BaseModel):
    """Extracted structured data entity (JSON-LD, Microdata, RDFa)."""

    page_url: str
    format: str  # "json-ld", "microdata", "rdfa"
    schema_type: Optional[str] = None
    raw_data: Any = None
    is_valid: bool = True
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class CrawlPage(BaseModel):
    """Complete parsed & measured representation of a single crawled URL."""

    url: str
    normalized_url: str
    final_url: str
    depth: int = 0
    discovered_from: Optional[str] = None
    in_sitemap: bool = False
    status_code: Optional[int] = None
    content_type: Optional[str] = None
    load_time_ms: float = 0.0
    html_size_bytes: int = 0
    redirect_chain: list[RedirectHop] = Field(default_factory=list)
    redirect_loop: bool = False
    error: Optional[str] = None
    rendered_js: bool = False

    # Metadata & technical tags
    title: Optional[str] = None
    meta_description: Optional[str] = None
    canonical_url: Optional[str] = None
    robots_meta: list[str] = Field(default_factory=list)
    x_robots_tag: list[str] = Field(default_factory=list)
    viewport: Optional[str] = None
    lang: Optional[str] = None
    charset: Optional[str] = None
    is_indexable: bool = True
    non_indexable_reason: Optional[str] = None

    # Headings & content
    h1: list[str] = Field(default_factory=list)
    h2: list[str] = Field(default_factory=list)
    h3: list[str] = Field(default_factory=list)
    word_count: int = 0
    text_length: int = 0
    content_to_html_ratio: float = 0.0
    content_hash: Optional[str] = None
    simhash: Optional[str] = None
    has_breadcrumbs: bool = False
    tech_hints: list[str] = Field(default_factory=list)

    # Extracted collections
    internal_links: list[LinkInfo] = Field(default_factory=list)
    external_links: list[LinkInfo] = Field(default_factory=list)
    images: list[ImageInfo] = Field(default_factory=list)
    schemas: list[SchemaEntity] = Field(default_factory=list)
    broken_resources: list[str] = Field(default_factory=list)
    crawled_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class SEOIssue(BaseModel):
    """Normalized SEO issue with stable ID and AI-friendly remediation guidance."""

    issue_id: str
    title: str
    category: str  # "technical", "sitemap", "structured_data", "content", "images", "performance"
    severity: Severity
    kind: IssueKind = IssueKind.ERROR
    affected_url: str
    evidence: str
    explanation: str
    remediation: str
    verification: str
    requires_human_review: bool = False


class LighthouseOpportunity(BaseModel):
    """Single Lighthouse opportunity or diagnostic item."""

    id: str
    title: str
    description: str = ""
    score: Optional[float] = None
    display_value: Optional[str] = None


class LighthouseResult(BaseModel):
    """Lighthouse lab audit metrics for a URL and form factor."""

    url: str
    form_factor: str  # "mobile" or "desktop"
    available: bool = True
    error: Optional[str] = None
    measurement_type: str = "Lighthouse Lab Data (not CrUX real-user field data)"
    performance_score: Optional[float] = None
    accessibility_score: Optional[float] = None
    best_practices_score: Optional[float] = None
    seo_score: Optional[float] = None
    lcp_ms: Optional[float] = None
    cls: Optional[float] = None
    tbt_ms: Optional[float] = None
    fcp_ms: Optional[float] = None
    speed_index_ms: Optional[float] = None
    opportunities: list[LighthouseOpportunity] = Field(default_factory=list)
    diagnostics: list[LighthouseOpportunity] = Field(default_factory=list)


class SitemapAnalysis(BaseModel):
    """Summary of robots.txt and XML sitemap inspection."""

    robots_txt_url: Optional[str] = None
    robots_txt_status: Optional[int] = None
    robots_txt_sitemaps: list[str] = Field(default_factory=list)
    robots_txt_errors: list[str] = Field(default_factory=list)
    sitemap_urls_checked: list[str] = Field(default_factory=list)
    sitemap_xml_errors: list[str] = Field(default_factory=list)
    total_sitemap_entries: int = 0
    unique_sitemap_urls: list[str] = Field(default_factory=list)
    duplicate_sitemap_urls: list[str] = Field(default_factory=list)
    orphan_urls: list[str] = Field(default_factory=list)
    missing_from_sitemap: list[str] = Field(default_factory=list)
    redirected_sitemap_urls: list[str] = Field(default_factory=list)
    non_indexable_sitemap_urls: list[str] = Field(default_factory=list)


class ScanSummary(BaseModel):
    """High-level statistics for a completed or in-progress scan."""

    scan_id: str
    target_url: str
    domain: str
    status: str = "running"  # "running", "completed", "interrupted", "failed"
    started_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    completed_at: Optional[datetime] = None
    total_urls_discovered: int = 0
    urls_crawled: int = 0
    indexable_pages: int = 0
    non_indexable_pages: int = 0
    broken_urls: int = 0
    redirected_urls: int = 0
    duplicate_titles: int = 0
    duplicate_descriptions: int = 0
    missing_titles: int = 0
    missing_descriptions: int = 0
    sitemap_errors: int = 0
    structured_data_errors: int = 0
    image_issues: int = 0
    detected_technologies: list[str] = Field(default_factory=list)
    issues_by_severity: dict[str, int] = Field(default_factory=dict)


class SEOReport(BaseModel):
    """Top-level JSON report schema."""

    summary: ScanSummary
    sitemap_analysis: SitemapAnalysis
    pages: list[CrawlPage] = Field(default_factory=list)
    issues: list[SEOIssue] = Field(default_factory=list)
    lighthouse_results: list[LighthouseResult] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)

