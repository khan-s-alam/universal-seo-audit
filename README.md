# Universal SEO Audit CLI

A production-quality, technology-agnostic command-line SEO crawler and technical audit tool built in Python. It crawls any publicly accessible website (WordPress, Laravel, CodeIgniter, Spring Boot, Next.js/React/Angular, or static HTML) and generates human-readable dashboards and AI-ready remediation prompts (`AI-FIX-PROMPT.md`, `seo-report.json`).

## Features

- **Async HTTP & Optional Playwright JS Rendering** (`--render-js`)
- **SSRF Protection**: Blocks localhost, private networks, link-local/cloud metadata endpoints, and unsafe redirects (opt-in `--allow-local` for local dev/test sites).
- **Robots & XML Sitemap Analysis**: Parses `robots.txt`, `sitemap.xml`, sitemap indexes, and `.xml.gz` sitemaps; detects orphan URLs and non-indexable sitemap entries.
- **Technical, Content, Image & Structured Data Audits**: Checks titles, meta descriptions, canonicals, H1–H3, viewport/lang, redirect chains/loops, broken internal links, thin/duplicate content (SimHash), image alt/dimensions/sizes, and JSON-LD/Microdata/RDFa validation.
- **Google Lighthouse CLI Integration** (`--full`): Collects lab performance metrics (Performance, Accessibility, Best Practices, SEO, LCP, CLS, TBT, FCP, Speed Index) for mobile and desktop.
- **SQLite Persistence**: Supports resuming interrupted scans (`resume`) and comparing historical scans (`compare`).
- **Multi-Format Reports**: Interactive HTML dashboard (`dashboard.html`, `index.html`), `seo-report.json`, `AI-FIX-PROMPT.md`, Markdown category reports, and CSV exports.

## Installation

Requires Python 3.10+ (3.11+ recommended).

```bash
pip install -e .
```

Optional dependencies for JavaScript rendering and tests:

```bash
pip install -e ".[js,dev]"
playwright install chromium
```

Optional Google Lighthouse CLI (for `--full` performance audits):

```bash
npm install -g lighthouse
```

## Usage Examples

```bash
# Display help
seo-audit --help

# Standard website scan
seo-audit scan https://example.com

# Scan with custom page limit (default in config.yaml is 500)
seo-audit scan https://example.com --max-pages 5000

# Faster large-site crawl with higher concurrency
seo-audit scan https://example.com --max-pages 5000 --concurrency 10

# Large-site full audit (including Lighthouse performance tests)
seo-audit scan https://example.com --max-pages 5000 --full

# JavaScript-rendered scan (SPAs: React, Next.js, Angular)
seo-audit scan https://example.com --max-pages 5000 --render-js

# Windows local virtual environment example
.\.venv\Scripts\seo-audit.exe scan https://example.com --max-pages 5000

# Full audit (including Lighthouse performance tests)
seo-audit scan https://example.com --full

# Inspect a single URL
seo-audit inspect https://example.com/page

# Resume an interrupted scan
seo-audit resume --scan-id SCAN_ID

# Regenerate reports from SQLite
seo-audit report --scan-id SCAN_ID

# Compare two scans
seo-audit compare --before SCAN_ID_1 --after SCAN_ID_2

# List or delete saved scans
seo-audit list
seo-audit delete --scan-id SCAN_ID
```

## Report Output Structure

Every scan writes to `reports/<domain>/<SCAN_ID>/`:

- `index.html` / `dashboard.html` — Interactive enterprise dashboard
- `AI-FIX-PROMPT.md` — Prioritized remediation prompt for AI coding agents
- `seo-report.json` — Structured JSON report
- `INITIAL-AUDIT.md`, `SEO-ISSUES.md`, `TECHNICAL-SEO.md`, `CONTENT-SEO.md`, `PERFORMANCE.md`, `STRUCTURED-DATA.md`, `INTERNAL-LINKS.md`, `SITEMAP-ANALYSIS.md`
- `URL-INVENTORY.csv`, `ALL-ISSUES.csv`
- `crawl-data.sqlite`

