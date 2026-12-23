"""Async website crawler engine with SSRF protection, redirect tracking, and Playwright support."""

from __future__ import annotations

import asyncio
import time
from typing import Callable, Optional
from urllib.parse import urljoin

import httpx

from seo_audit.analyzers.structured_data import extract_and_validate_schemas
from seo_audit.config import AppConfig
from seo_audit.crawler.robots import RobotsInfo, fetch_robots_txt
from seo_audit.crawler.sitemap import SitemapParseResult, fetch_and_parse_sitemaps
from seo_audit.models import CrawlPage, RedirectHop
from seo_audit.parsers.html_parser import parse_html_page
from seo_audit.security.ssrf import SSRFError, validate_url_ssrf
from seo_audit.storage.database import ScanDatabase
from seo_audit.utils.url import is_same_scope, matches_patterns, normalize_url


ProgressCallback = Callable[[int, int, str], None]


async def _fetch_with_ssrf_redirects(
    client: httpx.AsyncClient,
    url: str,
    max_redirects: int,
    allow_local: bool,
    max_bytes: int,
) -> tuple[Optional[httpx.Response], list[RedirectHop], bool, float, Optional[str]]:
    """Fetch URL manually following redirects while revalidating SSRF on every hop."""
    current = url
    hops: list[RedirectHop] = []
    seen: set[str] = {url}
    start = time.perf_counter()

    for _ in range(max_redirects + 1):
        try:
            validate_url_ssrf(current, allow_local=allow_local)
        except SSRFError as exc:
            elapsed = (time.perf_counter() - start) * 1000.0
            return None, hops, False, elapsed, str(exc)

        resp = await client.get(current)
        if resp.status_code in (301, 302, 303, 307, 308):
            location = resp.headers.get("location")
            hops.append(
                RedirectHop(
                    url=current, status_code=resp.status_code, location=location
                )
            )
            if not location:
                elapsed = (time.perf_counter() - start) * 1000.0
                return resp, hops, False, elapsed, None
            next_url = urljoin(current, location)
            if next_url in seen:
                elapsed = (time.perf_counter() - start) * 1000.0
                return resp, hops, True, elapsed, f"Redirect loop detected at {next_url}"
            seen.add(next_url)
            current = next_url
            continue

        elapsed = (time.perf_counter() - start) * 1000.0
        if len(resp.content) > max_bytes:
            return (
                resp,
                hops,
                False,
                elapsed,
                f"Response exceeded max_response_bytes ({max_bytes})",
            )
        return resp, hops, False, elapsed, None

    elapsed = (time.perf_counter() - start) * 1000.0
    return None, hops, False, elapsed, f"Exceeded max_redirects ({max_redirects})"


async def _check_image_headers(
    client: httpx.AsyncClient,
    page: CrawlPage,
    max_checks: int,
    allow_local: bool,
) -> None:
    """Perform lightweight HEAD requests for unique page images."""
    checked = 0
    for img in page.images:
        if checked >= max_checks:
            break
        if img.src.startswith("data:"):
            continue
        try:
            validate_url_ssrf(img.src, allow_local=allow_local)
            resp = await client.head(img.src, follow_redirects=True, timeout=8.0)
            img.status_code = resp.status_code
            if resp.status_code >= 400:
                img.is_broken = True
                page.broken_resources.append(img.src)
            cl = resp.headers.get("content-length")
            if cl and cl.isdigit():
                img.file_size_bytes = int(cl)
        except Exception:
            img.is_broken = True
            page.broken_resources.append(img.src)
        checked += 1


class CrawlEngine:
    """Coordinates discovery, fetching, parsing, and persistence."""

    def __init__(
        self,
        config: AppConfig,
        db: ScanDatabase,
        root_url: str,
        progress_cb: Optional[ProgressCallback] = None,
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ) -> None:
        self.config = config
        self.db = db
        self.root_url = normalize_url(root_url, query_config=config.crawler.query_params) or root_url
        self.progress_cb = progress_cb
        self.transport = transport
        self.robots_info: Optional[RobotsInfo] = None
        self.sitemap_result: Optional[SitemapParseResult] = None
        self._pw_browser = None
        self._pw_context = None

    async def _init_playwright(self) -> None:
        if not self.config.crawler.render_js:
            return
        try:
            from playwright.async_api import async_playwright

            self._pw_mgr = await async_playwright().start()
            self._pw_browser = await self._pw_mgr.chromium.launch(headless=True)
            self._pw_context = await self._pw_browser.new_context(
                user_agent=self.config.crawler.user_agent
            )
        except Exception as exc:
            self._pw_browser = None
            self._pw_context = None
            raise RuntimeError(
                f"Playwright JS rendering requested but failed to start: {exc}"
            ) from exc

    async def _close_playwright(self) -> None:
        if self._pw_context:
            await self._pw_context.close()
        if self._pw_browser:
            await self._pw_browser.close()
        if hasattr(self, "_pw_mgr") and self._pw_mgr:
            await self._pw_mgr.stop()

    async def prepare_discovery(self, is_resume: bool = False) -> None:
        """Fetch robots.txt and XML sitemaps and seed the SQLite frontier."""
        cfg = self.config.crawler
        allow_local = self.config.security.allow_local

        self.robots_info = await fetch_robots_txt(
            self.root_url,
            user_agent=cfg.user_agent,
            timeout=cfg.request_timeout,
            allow_local=allow_local,
            transport=self.transport,
        )

        if cfg.discover_sitemaps:
            self.sitemap_result = await fetch_and_parse_sitemaps(
                self.root_url,
                seed_sitemaps=self.robots_info.sitemaps,
                user_agent=cfg.user_agent,
                timeout=cfg.request_timeout,
                allow_local=allow_local,
                query_config=cfg.query_params,
                transport=self.transport,
            )
        else:
            self.sitemap_result = SitemapParseResult()

        if is_resume:
            self.db.reset_in_progress()
            return

        # Seed root URL and sitemap URLs
        seeds: list[tuple[str, int, Optional[str], bool]] = [
            (self.root_url, 0, None, self.root_url in set(self.sitemap_result.unique_urls))
        ]
        for sm_url in self.sitemap_result.unique_urls:
            if is_same_scope(
                sm_url,
                self.root_url,
                allow_subdomains=cfg.allow_subdomains,
                allow_external=cfg.allow_external_domains,
            ) and matches_patterns(sm_url, cfg.include_patterns, cfg.exclude_patterns):
                seeds.append((sm_url, 1, "sitemap.xml", True))

        self.db.enqueue_urls(seeds)

    async def _crawl_single_url(
        self,
        client: httpx.AsyncClient,
        sem: asyncio.Semaphore,
        item: dict,
    ) -> CrawlPage:
        url: str = item["url"]
        depth: int = int(item["depth"])
        discovered_from: Optional[str] = item.get("discovered_from")
        in_sitemap: bool = bool(item.get("in_sitemap"))

        cfg = self.config.crawler
        sec = self.config.security

        page = CrawlPage(
            url=url,
            normalized_url=url,
            final_url=url,
            depth=depth,
            discovered_from=discovered_from,
            in_sitemap=in_sitemap,
        )

        # Check robots.txt
        if cfg.respect_robots_txt and self.robots_info and not self.robots_info.is_allowed(url, cfg.user_agent):
            page.is_indexable = False
            page.non_indexable_reason = "Blocked by robots.txt"
            page.error = "Disallowed by robots.txt"
            return page

        effective_delay = cfg.crawl_delay
        if self.robots_info and self.robots_info.crawl_delay:
            effective_delay = max(effective_delay, self.robots_info.crawl_delay)

        async with sem:
            if effective_delay > 0:
                await asyncio.sleep(effective_delay)

            last_err: Optional[str] = None
            resp: Optional[httpx.Response] = None
            hops: list[RedirectHop] = []
            loop = False
            elapsed = 0.0

            for attempt in range(cfg.retry_count + 1):
                try:
                    resp, hops, loop, elapsed, err = await _fetch_with_ssrf_redirects(
                        client,
                        url,
                        max_redirects=sec.max_redirects,
                        allow_local=sec.allow_local,
                        max_bytes=sec.max_response_bytes,
                    )
                    last_err = err
                    if resp is not None and resp.status_code < 500:
                        break
                except Exception as exc:
                    last_err = str(exc)
                if attempt < cfg.retry_count:
                    await asyncio.sleep(0.5 * (2**attempt))

            page.redirect_chain = hops
            page.redirect_loop = loop
            page.load_time_ms = round(elapsed, 2)

            if resp is None:
                page.error = last_err or "Request failed"
                page.is_indexable = False
                page.non_indexable_reason = page.error
                return page

            page.status_code = resp.status_code
            page.final_url = str(resp.url)
            page.content_type = resp.headers.get("content-type", "").split(";")[0].strip().lower()
            page.html_size_bytes = len(resp.content)
            if last_err:
                page.error = last_err

            if "text/html" not in (page.content_type or "") and "application/xhtml" not in (page.content_type or ""):
                page.is_indexable = False
                page.non_indexable_reason = f"Non-HTML content-type ({page.content_type})"
                return page

            html_text = resp.text
            headers_dict = dict(resp.headers)

            # Optional Playwright JS rendering
            if cfg.render_js and self._pw_context and resp.status_code == 200:
                try:
                    validate_url_ssrf(page.final_url, allow_local=sec.allow_local)
                    pw_page = await self._pw_context.new_page()
                    try:
                        t0 = time.perf_counter()
                        await pw_page.goto(
                            page.final_url,
                            wait_until="networkidle",
                            timeout=int(cfg.request_timeout * 1000),
                        )
                        html_text = await pw_page.content()
                        page.load_time_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                        page.html_size_bytes = len(html_text.encode("utf-8"))
                        page.rendered_js = True
                    finally:
                        await pw_page.close()
                except Exception as exc:
                    page.error = f"Playwright render fallback to raw HTML: {exc}"

            parse_html_page(
                page,
                html_text,
                headers_dict,
                self.root_url,
                allow_subdomains=cfg.allow_subdomains,
                query_config=cfg.query_params,
            )
            page.schemas = extract_and_validate_schemas(
                html_text, page.normalized_url, page.title, page.h1
            )

            if self.config.analysis.check_images and page.images:
                await _check_image_headers(
                    client,
                    page,
                    max_checks=self.config.analysis.max_image_checks_per_page,
                    allow_local=sec.allow_local,
                )

        return page

    async def run(self, is_resume: bool = False) -> list[CrawlPage]:
        """Execute batch crawl until max_pages is reached or frontier is empty."""
        await self.prepare_discovery(is_resume=is_resume)
        await self._init_playwright()

        cfg = self.config.crawler
        sem = asyncio.Semaphore(max(1, cfg.concurrency))
        existing_pages = self.db.load_pages()
        crawled_count = len(existing_pages)

        try:
            async with httpx.AsyncClient(
                timeout=cfg.request_timeout,
                follow_redirects=False,
                headers={"User-Agent": cfg.user_agent},
                transport=self.transport,
            ) as client:
                while crawled_count < cfg.max_pages:
                    remaining = cfg.max_pages - crawled_count
                    batch_size = min(max(1, cfg.concurrency * 2), remaining)
                    batch = self.db.claim_next_batch(batch_size)
                    if not batch:
                        break

                    tasks = [
                        self._crawl_single_url(client, sem, item) for item in batch
                    ]
                    pages = await asyncio.gather(*tasks)

                    new_urls: list[tuple[str, int, Optional[str], bool]] = []
                    sitemap_set = set(
                        self.sitemap_result.unique_urls if self.sitemap_result else []
                    )

                    for p in pages:
                        self.db.save_page(p)
                        self.db.mark_frontier_done(
                            p.url, status="error" if p.error and not p.status_code else "done"
                        )
                        crawled_count += 1
                        if self.progress_cb:
                            counts = self.db.count_frontier()
                            self.progress_cb(crawled_count, counts.get("total", crawled_count), p.url)

                        if p.depth < cfg.max_depth:
                            for link in p.internal_links:
                                if link.is_empty or not link.target_url:
                                    continue
                                if is_same_scope(
                                    link.target_url,
                                    self.root_url,
                                    allow_subdomains=cfg.allow_subdomains,
                                    allow_external=cfg.allow_external_domains,
                                ) and matches_patterns(
                                    link.target_url,
                                    cfg.include_patterns,
                                    cfg.exclude_patterns,
                                ):
                                    new_urls.append(
                                        (
                                            link.target_url,
                                            p.depth + 1,
                                            p.normalized_url,
                                            link.target_url in sitemap_set,
                                        )
                                    )

                    if new_urls:
                        self.db.enqueue_urls(new_urls)
        finally:
            await self._close_playwright()

        return self.db.load_pages()

