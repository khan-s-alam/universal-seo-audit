"""Local HTTP test website with planted SEO issues for automated & live verification."""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional


def _build_routes(base_url: str) -> dict[str, tuple[int, str, dict[str, str], str]]:
    """Return mapping path -> (status_code, content_type, headers, body)."""
    return {
        "/robots.txt": (
            200,
            "text/plain; charset=utf-8",
            {},
            f"User-agent: *\nAllow: /\nSitemap: {base_url}/sitemap.xml\n",
        ),
        "/sitemap.xml": (
            200,
            "application/xml; charset=utf-8",
            {},
            f"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url><loc>{base_url}/</loc></url>
  <url><loc>{base_url}/about</loc></url>
  <url><loc>{base_url}/orphan</loc></url>
  <url><loc>{base_url}/redirect-old</loc></url>
  <url><loc>{base_url}/noindex-page</loc></url>
</urlset>""",
        ),
        "/": (
            200,
            "text/html; charset=utf-8",
            {},
            f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Universal Test Site - Home Page for SEO Audit</title>
  <meta name="description" content="This is the home page of the universal test site used to verify the SEO crawler and reporting engine." />
  <link rel="canonical" href="{base_url}/" />
  <script type="application/ld+json">
  {{
    "@context": "https://schema.org",
    "@type": "Organization",
    "name": "Universal Test Org",
    "url": "{base_url}/"
  }}
  </script>
</head>
<body>
  <h1>Welcome to Universal Test Site</h1>
  <nav>
    <a href="/about">About Us</a>
    <a href="/missing-meta">Missing Meta Page</a>
    <a href="/broken-link-page">Broken Link Page</a>
    <a href="/redirect-old">Redirect Chain</a>
    <a href="/noindex-page">Noindex Page</a>
    <a href="/duplicate-a">Duplicate A</a>
    <a href="/duplicate-b">Duplicate B</a>
    <a href="/bad-schema">Bad Schema</a>
    <a href="/images-page">Images Page</a>
    <a href="">Empty Link</a>
  </nav>
  <p>{" ".join(["seo testing content"] * 120)}</p>
</body>
</html>""",
        ),
        "/about": (
            200,
            "text/html; charset=utf-8",
            {},
            f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>About Universal Test Site - Clean Page</title>
  <meta name="description" content="Learn more about the Universal Test Site and how it validates technical SEO auditing rules." />
  <link rel="canonical" href="{base_url}/about" />
</head>
<body>
  <h1>About Us</h1>
  <p>{" ".join(["about our mission and engineering"] * 90)}</p>
</body>
</html>""",
        ),
        "/missing-meta": (
            200,
            "text/html; charset=utf-8",
            {},
            """<!DOCTYPE html>
<html>
<head></head>
<body>
  <h2>No H1, No Title, No Description, No Canonical</h2>
  <p>Short thin page.</p>
</body>
</html>""",
        ),
        "/broken-link-page": (
            200,
            "text/html; charset=utf-8",
            {},
            f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Page With Broken Internal Link Example</title>
  <meta name="description" content="This page intentionally contains a broken internal link to a 404 endpoint for testing." />
  <link rel="canonical" href="{base_url}/broken-link-page" />
</head>
<body>
  <h1>Broken Link Test</h1>
  <a href="/does-not-exist-404">Broken Target</a>
</body>
</html>""",
        ),
        "/redirect-old": (
            301,
            "text/plain",
            {"Location": f"{base_url}/redirect-mid"},
            "",
        ),
        "/redirect-mid": (
            302,
            "text/plain",
            {"Location": f"{base_url}/redirect-final"},
            "",
        ),
        "/redirect-final": (
            200,
            "text/html; charset=utf-8",
            {},
            f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Final Redirect Destination Page</title>
  <meta name="description" content="Final destination after a two-hop redirect chain for SEO audit testing." />
  <link rel="canonical" href="{base_url}/redirect-final" />
</head>
<body><h1>Redirect Final</h1></body>
</html>""",
        ),
        "/noindex-page": (
            200,
            "text/html; charset=utf-8",
            {},
            f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="robots" content="noindex, follow" />
  <title>Noindex Page Listed In Sitemap</title>
  <meta name="description" content="This page has a noindex meta tag while also appearing in sitemap.xml." />
  <link rel="canonical" href="{base_url}/noindex-page" />
</head>
<body><h1>Noindex Page</h1></body>
</html>""",
        ),
        "/orphan": (
            200,
            "text/html; charset=utf-8",
            {},
            f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Orphan Page In Sitemap Only</title>
  <meta name="description" content="This page is in sitemap.xml but has zero internal links pointing to it." />
  <link rel="canonical" href="{base_url}/orphan" />
</head>
<body><h1>Orphan Page</h1></body>
</html>""",
        ),
        "/duplicate-a": (
            200,
            "text/html; charset=utf-8",
            {},
            f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Identical Duplicate Page Title For Testing</title>
  <meta name="description" content="Identical duplicate meta description across two indexable URLs for testing." />
  <link rel="canonical" href="{base_url}/duplicate-a" />
</head>
<body>
  <h1>Duplicate Content</h1>
  <p>{" ".join(["identical duplicate paragraph text"] * 80)}</p>
</body>
</html>""",
        ),
        "/duplicate-b": (
            200,
            "text/html; charset=utf-8",
            {},
            f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Identical Duplicate Page Title For Testing</title>
  <meta name="description" content="Identical duplicate meta description across two indexable URLs for testing." />
  <link rel="canonical" href="{base_url}/duplicate-b" />
</head>
<body>
  <h1>Duplicate Content</h1>
  <p>{" ".join(["identical duplicate paragraph text"] * 80)}</p>
</body>
</html>""",
        ),
        "/bad-schema": (
            200,
            "text/html; charset=utf-8",
            {},
            f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Invalid Structured Data Test Page</title>
  <meta name="description" content="Tests invalid JSON-LD syntax and missing required Article properties." />
  <link rel="canonical" href="{base_url}/bad-schema" />
  <script type="application/ld+json">{{ invalid json !!</script>
  <script type="application/ld+json">
  {{
    "@context": "https://schema.org",
    "@type": "Article",
    "headline": "Incomplete Article"
  }}
  </script>
</head>
<body><h1>Bad Schema Page</h1></body>
</html>""",
        ),
        "/images-page": (
            200,
            "text/html; charset=utf-8",
            {},
            f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Image SEO Audit Test Page</title>
  <meta name="description" content="Tests missing alt text, missing dimensions, and broken image URLs." />
  <link rel="canonical" href="{base_url}/images-page" />
</head>
<body>
  <h1>Images Test</h1>
  <img src="/missing-image.png" />
</body>
</html>""",
        ),
    }


class LocalTestSite:
    """Context manager running a threaded local HTTP test server."""

    def __init__(self) -> None:
        self.server: Optional[ThreadingHTTPServer] = None
        self.thread: Optional[threading.Thread] = None
        self.base_url: str = ""

    def __enter__(self) -> "LocalTestSite":
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                routes = _build_routes(outer.base_url)
                path = self.path.split("?", 1)[0]
                if path in routes:
                    status, ctype, hdrs, body = routes[path]
                    self.send_response(status)
                    self.send_header("Content-Type", ctype)
                    for k, v in hdrs.items():
                        self.send_header(k, v)
                    encoded = body.encode("utf-8")
                    self.send_header("Content-Length", str(len(encoded)))
                    self.end_headers()
                    self.wfile.write(encoded)
                else:
                    self.send_response(404)
                    self.send_header("Content-Type", "text/html")
                    self.end_headers()
                    self.wfile.write(b"<h1>404 Not Found</h1>")

            def do_HEAD(self) -> None:  # noqa: N802
                routes = _build_routes(outer.base_url)
                path = self.path.split("?", 1)[0]
                if path in routes:
                    status, ctype, hdrs, body = routes[path]
                    self.send_response(status)
                    self.send_header("Content-Type", ctype)
                    for k, v in hdrs.items():
                        self.send_header(k, v)
                    self.send_header("Content-Length", str(len(body.encode("utf-8"))))
                    self.end_headers()
                else:
                    self.send_response(404)
                    self.end_headers()

            def log_message(self, format: str, *args) -> None:  # noqa: A003
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = self.server.server_address[1]
        self.base_url = f"http://127.0.0.1:{port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        if self.server:
            self.server.shutdown()
            self.server.server_close()

