"""HTML parsing and metadata/content/link/image extraction."""

from __future__ import annotations

import hashlib
import re
from typing import Optional
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from seo_audit.config import QueryParamsConfig
from seo_audit.models import CrawlPage, ImageInfo, LinkInfo
from seo_audit.utils.url import is_same_scope, normalize_url


def _compute_simhash(text: str) -> str:
    """Compute a 64-bit SimHash hex digest over word 3-shingles."""
    words = re.findall(r"\w+", text.lower())
    if not words:
        return "0" * 16
    shingles = (
        [" ".join(words[i : i + 3]) for i in range(len(words) - 2)]
        if len(words) >= 3
        else words
    )
    bits = [0] * 64
    for sh in shingles:
        digest = int.from_bytes(
            hashlib.md5(sh.encode("utf-8", errors="ignore")).digest()[:8], "big"
        )
        for i in range(64):
            bits[i] += 1 if (digest >> i) & 1 else -1
    fingerprint = 0
    for i in range(64):
        if bits[i] > 0:
            fingerprint |= 1 << i
    return f"{fingerprint:016x}"


def simhash_similarity(hex_a: Optional[str], hex_b: Optional[str]) -> float:
    """Return normalized Hamming similarity (0.0 to 1.0) between two 64-bit SimHashes."""
    if not hex_a or not hex_b:
        return 0.0
    try:
        a = int(hex_a, 16)
        b = int(hex_b, 16)
    except ValueError:
        return 0.0
    xor = a ^ b
    dist = xor.bit_count()
    return 1.0 - (dist / 64.0)


def detect_technologies(
    html: str,
    headers: dict[str, str],
    soup: BeautifulSoup,
) -> list[str]:
    """Infer website technology stack from HTTP headers and HTML markers."""
    hints: set[str] = set()
    lower_headers = {k.lower(): v for k, v in headers.items()}
    server = lower_headers.get("server", "").lower()
    powered_by = lower_headers.get("x-powered-by", "").lower()

    if "php" in powered_by:
        hints.add("PHP")
    if "express" in powered_by:
        hints.add("Express/Node.js")
    if "next.js" in powered_by or "__NEXT_DATA__" in html or "/_next/static" in html:
        hints.add("Next.js")
    if "wp-content/" in html or "wp-includes/" in html:
        hints.add("WordPress")
    if "laravel" in lower_headers.get("set-cookie", "").lower():
        hints.add("Laravel")
    if "ci_session" in lower_headers.get("set-cookie", "").lower():
        hints.add("CodeIgniter")
    if "ng-version=" in html or "<app-root" in html:
        hints.add("Angular")
    if 'id="root"' in html or 'id="__next"' in html or "data-reactroot" in html:
        hints.add("React")
    if "jsessionid" in lower_headers.get("set-cookie", "").lower():
        hints.add("Java/Spring")
    if "nginx" in server:
        hints.add("Nginx")
    if "apache" in server:
        hints.add("Apache")
    if "cloudflare" in server or "cf-ray" in lower_headers:
        hints.add("Cloudflare")

    gen = soup.find("meta", attrs={"name": re.compile(r"^generator$", re.I)})
    if gen and gen.get("content"):
        hints.add(f"Generator: {str(gen['content']).strip()[:60]}")

    return sorted(hints)


def _infer_image_format(src: str) -> Optional[str]:
    path = urlparse(src).path.lower()
    for ext in (".avif", ".webp", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".bmp"):
        if path.endswith(ext):
            return ext.lstrip(".")
    if src.startswith("data:image/"):
        return src.split(";")[0].replace("data:image/", "")
    return None


def parse_html_page(
    page: CrawlPage,
    html: str,
    headers: dict[str, str],
    root_url: str,
    allow_subdomains: bool = False,
    query_config: Optional[QueryParamsConfig] = None,
) -> CrawlPage:
    """Populate CrawlPage fields from raw HTML and HTTP response headers."""
    soup = BeautifulSoup(html, "lxml")
    base_tag = soup.find("base", href=True)
    effective_base = urljoin(page.final_url, base_tag["href"]) if base_tag else page.final_url

    # Title
    title_tag = soup.find("title")
    if title_tag:
        t = " ".join(title_tag.get_text(" ", strip=True).split())
        page.title = t if t else None

    # Meta description
    desc_tag = soup.find("meta", attrs={"name": re.compile(r"^description$", re.I)})
    if desc_tag and desc_tag.get("content") is not None:
        d = " ".join(str(desc_tag["content"]).split())
        page.meta_description = d if d else None

    # Canonical
    canon_tag = soup.find("link", rel=lambda r: r and "canonical" in [x.lower() for x in (r if isinstance(r, list) else [r])])
    if canon_tag and canon_tag.get("href"):
        page.canonical_url = urljoin(effective_base, str(canon_tag["href"]).strip())

    # Robots meta & X-Robots-Tag
    for rmeta in soup.find_all("meta", attrs={"name": re.compile(r"^(robots|googlebot)$", re.I)}):
        content = rmeta.get("content")
        if content:
            for token in str(content).split(","):
                tok = token.strip().lower()
                if tok and tok not in page.robots_meta:
                    page.robots_meta.append(tok)

    for k, v in headers.items():
        if k.lower() == "x-robots-tag":
            for token in v.split(","):
                tok = token.strip().lower()
                if tok and tok not in page.x_robots_tag:
                    page.x_robots_tag.append(tok)

    # Viewport, lang, charset
    vp_tag = soup.find("meta", attrs={"name": re.compile(r"^viewport$", re.I)})
    if vp_tag and vp_tag.get("content"):
        page.viewport = str(vp_tag["content"]).strip()

    html_tag = soup.find("html")
    if html_tag and html_tag.get("lang"):
        page.lang = str(html_tag["lang"]).strip()

    charset_tag = soup.find("meta", charset=True)
    if charset_tag:
        page.charset = str(charset_tag["charset"]).strip()
    else:
        ct_meta = soup.find("meta", attrs={"http-equiv": re.compile(r"^content-type$", re.I)})
        if ct_meta and ct_meta.get("content") and "charset=" in str(ct_meta["content"]).lower():
            page.charset = str(ct_meta["content"]).lower().split("charset=")[-1].strip()

    # Indexability assessment
    if page.status_code and page.status_code >= 400:
        page.is_indexable = False
        page.non_indexable_reason = f"HTTP {page.status_code}"
    elif "noindex" in page.robots_meta or "none" in page.robots_meta:
        page.is_indexable = False
        page.non_indexable_reason = "meta robots noindex"
    elif "noindex" in page.x_robots_tag or "none" in page.x_robots_tag:
        page.is_indexable = False
        page.non_indexable_reason = "X-Robots-Tag noindex"
    elif page.canonical_url:
        norm_canon = normalize_url(page.canonical_url, query_config=query_config)
        norm_final = normalize_url(page.final_url, query_config=query_config)
        if norm_canon and norm_final and norm_canon != norm_final:
            page.is_indexable = False
            page.non_indexable_reason = f"Canonical points elsewhere ({page.canonical_url})"

    # Headings
    page.h1 = [" ".join(h.get_text(" ", strip=True).split()) for h in soup.find_all("h1")]
    page.h2 = [" ".join(h.get_text(" ", strip=True).split()) for h in soup.find_all("h2")]
    page.h3 = [" ".join(h.get_text(" ", strip=True).split()) for h in soup.find_all("h3")]

    # Breadcrumbs detection
    if soup.find(attrs={"aria-label": re.compile(r"breadcrumb", re.I)}) or soup.find(
        class_=re.compile(r"breadcrumb", re.I)
    ):
        page.has_breadcrumbs = True

    # Links
    for a in soup.find_all("a"):
        href = a.get("href")
        anchor = " ".join(a.get_text(" ", strip=True).split())
        rel_vals = a.get("rel") or []
        if isinstance(rel_vals, str):
            rel_vals = rel_vals.split()

        if not href or str(href).strip() == "" or str(href).strip() == "#":
            page.internal_links.append(
                LinkInfo(
                    source_url=page.normalized_url,
                    target_url="",
                    anchor_text=anchor,
                    is_internal=True,
                    rel=[str(r).lower() for r in rel_vals],
                    is_empty=True,
                )
            )
            continue

        norm_target = normalize_url(
            str(href), base_url=effective_base, query_config=query_config
        )
        if not norm_target:
            continue

        internal = is_same_scope(
            norm_target, root_url, allow_subdomains=allow_subdomains
        )
        link_obj = LinkInfo(
            source_url=page.normalized_url,
            target_url=norm_target,
            anchor_text=anchor,
            is_internal=internal,
            rel=[str(r).lower() for r in rel_vals],
            is_empty=False,
        )
        if internal:
            page.internal_links.append(link_obj)
        else:
            page.external_links.append(link_obj)

    # Images
    for img in soup.find_all("img"):
        src_raw = img.get("src") or img.get("data-src") or ""
        if not src_raw:
            continue
        src_abs = urljoin(effective_base, str(src_raw).strip())
        alt_val = img.get("alt")
        page.images.append(
            ImageInfo(
                page_url=page.normalized_url,
                src=src_abs,
                alt=str(alt_val) if alt_val is not None else None,
                width=str(img["width"]) if img.get("width") is not None else None,
                height=str(img["height"]) if img.get("height") is not None else None,
                loading=str(img["loading"]).lower() if img.get("loading") else None,
                image_format=_infer_image_format(src_abs),
            )
        )

    # Visible text & content metrics (strip script/style/noscript)
    text_soup = BeautifulSoup(html, "lxml")
    for tag in text_soup(["script", "style", "noscript", "svg"]):
        tag.decompose()
    visible_text = " ".join(text_soup.get_text(" ", strip=True).split())
    words = re.findall(r"\b\w+\b", visible_text)
    page.word_count = len(words)
    page.text_length = len(visible_text)
    if page.html_size_bytes > 0:
        page.content_to_html_ratio = round(
            len(visible_text.encode("utf-8")) / page.html_size_bytes, 4
        )
    page.content_hash = hashlib.sha256(visible_text.encode("utf-8")).hexdigest()
    page.simhash = _compute_simhash(visible_text)

    page.tech_hints = detect_technologies(html, headers, soup)
    return page

