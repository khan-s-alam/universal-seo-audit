"""Image SEO analyzer."""

from __future__ import annotations

from seo_audit.config import AppConfig
from seo_audit.models import CrawlPage, IssueKind, SEOIssue, Severity


_INEFFICIENT_FORMATS = {"bmp", "tiff", "tif"}


def analyze_images(pages: list[CrawlPage], config: AppConfig) -> list[SEOIssue]:
    """Inspect extracted images for alt text, dimensions, size, format, and broken status."""
    issues: list[SEOIssue] = []
    oversized_bytes = config.analysis.oversized_image_kb * 1024

    for page in pages:
        if not (page.status_code and 200 <= page.status_code < 300):
            continue

        missing_alt: list[str] = []
        missing_dims: list[str] = []
        broken_imgs: list[str] = []
        oversized_imgs: list[str] = []
        inefficient_imgs: list[str] = []

        for img in page.images:
            if img.alt is None or img.alt.strip() == "":
                missing_alt.append(img.src)
            if not img.width or not img.height:
                missing_dims.append(img.src)
            if img.is_broken:
                broken_imgs.append(f"{img.src} ({img.status_code or 'error'})")
            if img.file_size_bytes and img.file_size_bytes > oversized_bytes:
                kb = img.file_size_bytes // 1024
                oversized_imgs.append(f"{img.src} ({kb} KB)")
            if img.image_format and img.image_format in _INEFFICIENT_FORMATS:
                inefficient_imgs.append(f"{img.src} ({img.image_format})")

        if broken_imgs:
            issues.append(
                SEOIssue(
                    issue_id="IMG-001",
                    title="Broken Image References",
                    category="images",
                    severity=Severity.HIGH,
                    kind=IssueKind.ERROR,
                    affected_url=page.normalized_url,
                    evidence=", ".join(broken_imgs[:5]),
                    explanation="Broken images degrade user experience and indicate missing or misconfigured assets.",
                    remediation="Restore the image file or update the `src` attribute to a valid URL.",
                    verification="Confirm all image URLs return HTTP 200.",
                )
            )
        if missing_alt:
            issues.append(
                SEOIssue(
                    issue_id="IMG-002",
                    title="Images Missing Alt Text",
                    category="images",
                    severity=Severity.MEDIUM,
                    kind=IssueKind.WARNING,
                    affected_url=page.normalized_url,
                    evidence=f"{len(missing_alt)} image(s) missing alt text (e.g. {missing_alt[0]})",
                    explanation="Alt attributes are essential for screen-reader accessibility and image search indexing.",
                    remediation="Add descriptive `alt` text for meaningful images (or `alt=\"\"` for purely decorative images).",
                    verification="Verify all content <img> elements have descriptive alt attributes.",
                )
            )
        if missing_dims:
            issues.append(
                SEOIssue(
                    issue_id="IMG-003",
                    title="Images Missing Width/Height Attributes",
                    category="images",
                    severity=Severity.LOW,
                    kind=IssueKind.RECOMMENDATION,
                    affected_url=page.normalized_url,
                    evidence=f"{len(missing_dims)} image(s) without explicit width/height",
                    explanation="Explicit dimensions allow browsers to reserve layout space and reduce Cumulative Layout Shift (CLS).",
                    remediation="Set `width` and `height` attributes on <img> elements.",
                    verification="Check CLS and <img> attributes.",
                )
            )
        if oversized_imgs:
            issues.append(
                SEOIssue(
                    issue_id="IMG-004",
                    title="Oversized Image Files",
                    category="images",
                    severity=Severity.MEDIUM,
                    kind=IssueKind.RECOMMENDATION,
                    affected_url=page.normalized_url,
                    evidence=", ".join(oversized_imgs[:3]),
                    explanation="Large image payloads slow down Largest Contentful Paint (LCP) and waste bandwidth.",
                    remediation="Compress images and serve modern formats (WebP/AVIF) at appropriate display dimensions.",
                    verification="Verify image file sizes are under threshold.",
                )
            )
        if inefficient_imgs:
            issues.append(
                SEOIssue(
                    issue_id="IMG-005",
                    title="Inefficient Image Format",
                    category="images",
                    severity=Severity.LOW,
                    kind=IssueKind.RECOMMENDATION,
                    affected_url=page.normalized_url,
                    evidence=", ".join(inefficient_imgs[:3]),
                    explanation="Legacy formats like BMP/TIFF are uncompressed and poorly suited for web delivery.",
                    remediation="Convert images to WebP, AVIF, or optimized PNG/JPEG.",
                    verification="Verify served image formats.",
                )
            )

    return issues

