"""Configuration loading and validation using PyYAML and Pydantic."""

from __future__ import annotations

from pathlib import Path
from typing import Literal, Optional

import yaml
from pydantic import BaseModel, Field


class QueryParamsConfig(BaseModel):
    """Query parameter normalization policy."""

    mode: Literal["preserve", "strip_tracking", "strip_all"] = "preserve"
    strip_params: list[str] = Field(
        default_factory=lambda: [
            "utm_source",
            "utm_medium",
            "utm_campaign",
            "utm_term",
            "utm_content",
            "fbclid",
            "gclid",
            "msclkid",
        ]
    )


class CrawlerConfig(BaseModel):
    """Crawler runtime parameters."""

    max_pages: int = 500
    max_depth: int = 10
    concurrency: int = 5
    request_timeout: float = 15.0
    retry_count: int = 2
    crawl_delay: float = 0.5
    user_agent: str = "UniversalSEOAuditBot/0.1 (+https://github.com/universal-seo-audit)"
    respect_robots_txt: bool = True
    discover_sitemaps: bool = True
    render_js: bool = False
    allow_subdomains: bool = False
    allow_external_domains: bool = False
    check_external_links: bool = False
    include_patterns: list[str] = Field(default_factory=list)
    exclude_patterns: list[str] = Field(
        default_factory=lambda: [
            r".*\.(pdf|zip|tar|gz|mp4|mp3|avi|mov|exe|dmg)$"
        ]
    )
    query_params: QueryParamsConfig = Field(default_factory=QueryParamsConfig)


class AnalysisConfig(BaseModel):
    """Thresholds for SEO checks."""

    title_min_length: int = 30
    title_max_length: int = 60
    description_min_length: int = 70
    description_max_length: int = 160
    thin_content_words: int = 250
    near_duplicate_threshold: float = 0.85
    check_images: bool = True
    max_image_checks_per_page: int = 20
    oversized_image_kb: int = 300


class PerformanceConfig(BaseModel):
    """Lighthouse CLI settings."""

    enabled: bool = False
    max_urls: int = 5
    form_factors: list[Literal["mobile", "desktop"]] = Field(
        default_factory=lambda: ["mobile", "desktop"]
    )
    timeout_seconds: int = 60


class SecurityConfig(BaseModel):
    """SSRF and resource limits."""

    allow_local: bool = False
    max_redirects: int = 10
    max_response_bytes: int = 10 * 1024 * 1024


class OutputConfig(BaseModel):
    """Report output directory settings."""

    reports_dir: str = "reports"


class AppConfig(BaseModel):
    """Root configuration model."""

    crawler: CrawlerConfig = Field(default_factory=CrawlerConfig)
    analysis: AnalysisConfig = Field(default_factory=AnalysisConfig)
    performance: PerformanceConfig = Field(default_factory=PerformanceConfig)
    security: SecurityConfig = Field(default_factory=SecurityConfig)
    output: OutputConfig = Field(default_factory=OutputConfig)


def load_config(config_path: Optional[Path] = None) -> AppConfig:
    """Load configuration from YAML file, falling back to defaults."""
    candidate = config_path
    if candidate is None:
        default_yaml = Path("config.yaml")
        if default_yaml.exists():
            candidate = default_yaml

    if candidate is None or not candidate.exists():
        return AppConfig()

    with candidate.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}
    return AppConfig.model_validate(raw)

