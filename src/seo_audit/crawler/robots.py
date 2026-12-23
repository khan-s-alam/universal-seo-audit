"""robots.txt fetcher and RFC-9309-aligned rule evaluator."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import httpx

from seo_audit.security.ssrf import SSRFError, validate_url_ssrf


@dataclass
class RobotsInfo:
    """Parsed robots.txt state."""

    robots_url: str
    status_code: Optional[int] = None
    raw_content: str = ""
    sitemaps: list[str] = field(default_factory=list)
    crawl_delay: Optional[float] = None
    errors: list[str] = field(default_factory=list)
    parser: Optional[RobotFileParser] = None

    def is_allowed(self, url: str, user_agent: str) -> bool:
        """Return True if crawling url is permitted for user_agent."""
        if self.parser is None:
            return True
        try:
            return self.parser.can_fetch(user_agent, url)
        except Exception:
            return True


async def fetch_robots_txt(
    root_url: str,
    user_agent: str,
    timeout: float = 10.0,
    allow_local: bool = False,
    transport: Optional[httpx.AsyncBaseTransport] = None,
) -> RobotsInfo:
    """Fetch and parse /robots.txt for the target site."""
    parsed = urlparse(root_url)
    robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
    info = RobotsInfo(robots_url=robots_url)

    try:
        validate_url_ssrf(robots_url, allow_local=allow_local)
    except SSRFError as exc:
        info.errors.append(str(exc))
        return info

    try:
        async with httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": user_agent},
            transport=transport,
        ) as client:
            resp = await client.get(robots_url)
            info.status_code = resp.status_code
            if resp.status_code == 200:
                info.raw_content = resp.text
                rp = RobotFileParser()
                rp.parse(resp.text.splitlines())
                info.parser = rp

                delay = rp.crawl_delay(user_agent)
                if delay is not None:
                    info.crawl_delay = float(delay)

                for line in resp.text.splitlines():
                    stripped = line.split("#", 1)[0].strip()
                    if stripped.lower().startswith("sitemap:"):
                        sm_url = stripped.split(":", 1)[1].strip()
                        if sm_url:
                            info.sitemaps.append(urljoin(robots_url, sm_url))
            elif resp.status_code >= 500:
                info.errors.append(f"robots.txt returned HTTP {resp.status_code}")
    except Exception as exc:
        info.errors.append(f"Failed to fetch robots.txt: {exc}")

    return info

