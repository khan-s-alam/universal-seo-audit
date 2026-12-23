"""Structured data extractor and validator (JSON-LD, Microdata, RDFa)."""

from __future__ import annotations

import json
from typing import Any, Optional
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from seo_audit.models import SchemaEntity


# Required / strongly recommended properties per Schema.org type
SCHEMA_RULES: dict[str, dict[str, list[str]]] = {
    "Organization": {"required": ["name"], "recommended": ["url", "logo"]},
    "WebSite": {"required": ["name", "url"], "recommended": []},
    "WebPage": {"required": ["name"], "recommended": ["url"]},
    "Article": {
        "required": ["headline", "author", "datePublished"],
        "recommended": ["image", "publisher"],
    },
    "BlogPosting": {
        "required": ["headline", "author", "datePublished"],
        "recommended": ["image", "publisher"],
    },
    "BreadcrumbList": {"required": ["itemListElement"], "recommended": []},
    "JobPosting": {
        "required": ["title", "description", "datePosted", "hiringOrganization"],
        "recommended": ["jobLocation", "validThrough"],
    },
    "Course": {
        "required": ["name", "description", "provider"],
        "recommended": [],
    },
    "Product": {
        "required": ["name"],
        "recommended": ["image", "description", "offers"],
    },
}


def _is_valid_url(val: Any) -> bool:
    if not isinstance(val, str):
        return False
    p = urlparse(val.strip())
    return p.scheme in ("http", "https") and bool(p.netloc)


def _validate_schema_obj(
    obj: dict[str, Any],
    page_url: str,
    fmt: str,
    page_title: Optional[str],
    page_h1: list[str],
) -> SchemaEntity:
    raw_type = obj.get("@type") or obj.get("type")
    if isinstance(raw_type, list):
        schema_type = ", ".join(str(t) for t in raw_type)
        primary_type = str(raw_type[0]) if raw_type else None
    else:
        schema_type = str(raw_type) if raw_type else None
        primary_type = schema_type

    entity = SchemaEntity(
        page_url=page_url,
        format=fmt,
        schema_type=schema_type,
        raw_data=obj,
    )

    if fmt == "json-ld" and not obj.get("@context"):
        entity.warnings.append("Missing @context in JSON-LD object")

    if not primary_type:
        entity.is_valid = False
        entity.errors.append("Missing @type / item type")
        return entity

    # Validate URL fields
    for url_key in ("url", "@id", "sameAs"):
        val = obj.get(url_key)
        if isinstance(val, str) and not _is_valid_url(val):
            entity.is_valid = False
            entity.errors.append(f"Invalid URL in '{url_key}': {val}")
        elif isinstance(val, list):
            for item in val:
                if isinstance(item, str) and not _is_valid_url(item):
                    entity.is_valid = False
                    entity.errors.append(f"Invalid URL in '{url_key}': {item}")

    rules = SCHEMA_RULES.get(primary_type)
    if rules:
        for req in rules["required"]:
            if req not in obj or obj[req] in (None, "", []):
                entity.is_valid = False
                entity.errors.append(f"Missing required property '{req}' for {primary_type}")
        for rec in rules["recommended"]:
            if rec not in obj or obj[rec] in (None, "", []):
                entity.warnings.append(
                    f"Missing recommended property '{rec}' for {primary_type}"
                )

    # Check consistency with visible content for Article / BlogPosting / WebPage
    if primary_type in ("Article", "BlogPosting"):
        headline = str(obj.get("headline") or "").strip().lower()
        visible_candidates = [c.lower() for c in ([page_title] if page_title else []) + page_h1]
        if headline and visible_candidates and not any(
            headline in vc or vc in headline for vc in visible_candidates
        ):
            entity.warnings.append(
                "Schema 'headline' does not closely match visible <title> or <h1>"
            )

    return entity


def extract_and_validate_schemas(
    html: str,
    page_url: str,
    page_title: Optional[str] = None,
    page_h1: Optional[list[str]] = None,
) -> list[SchemaEntity]:
    """Extract JSON-LD, Microdata, and RDFa blocks and validate them."""
    soup = BeautifulSoup(html, "lxml")
    entities: list[SchemaEntity] = []
    h1_list = page_h1 or []

    # 1. JSON-LD
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw_text = script.string or script.get_text() or ""
        raw_text = raw_text.strip()
        if not raw_text:
            continue
        try:
            parsed = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            entities.append(
                SchemaEntity(
                    page_url=page_url,
                    format="json-ld",
                    schema_type="InvalidJSON",
                    raw_data=raw_text[:300],
                    is_valid=False,
                    errors=[f"Invalid JSON-LD syntax: {exc}"],
                )
            )
            continue

        items: list[dict[str, Any]] = []
        if isinstance(parsed, dict):
            if "@graph" in parsed and isinstance(parsed["@graph"], list):
                ctx = parsed.get("@context")
                for node in parsed["@graph"]:
                    if isinstance(node, dict):
                        if ctx and "@context" not in node:
                            node = {"@context": ctx, **node}
                        items.append(node)
            else:
                items.append(parsed)
        elif isinstance(parsed, list):
            items.extend([x for x in parsed if isinstance(x, dict)])

        for item in items:
            entities.append(
                _validate_schema_obj(item, page_url, "json-ld", page_title, h1_list)
            )

    # 2. Microdata (itemscope + itemtype)
    for scope in soup.find_all(attrs={"itemscope": True}):
        itemtype = str(scope.get("itemtype") or "")
        short_type = itemtype.rstrip("/").split("/")[-1] if itemtype else None
        props: dict[str, Any] = {"@type": short_type}
        for prop_el in scope.find_all(attrs={"itemprop": True}):
            pname = str(prop_el.get("itemprop"))
            pval = (
                prop_el.get("content")
                or prop_el.get("href")
                or prop_el.get("src")
                or prop_el.get_text(" ", strip=True)
            )
            props[pname] = pval
        entities.append(
            _validate_schema_obj(props, page_url, "microdata", page_title, h1_list)
        )

    # 3. RDFa (typeof)
    for rdfa_el in soup.find_all(attrs={"typeof": True}):
        tval = str(rdfa_el.get("typeof"))
        props = {"@type": tval}
        for prop_el in rdfa_el.find_all(attrs={"property": True}):
            pname = str(prop_el.get("property"))
            pval = (
                prop_el.get("content")
                or prop_el.get("href")
                or prop_el.get_text(" ", strip=True)
            )
            props[pname] = pval
        entities.append(
            _validate_schema_obj(props, page_url, "rdfa", page_title, h1_list)
        )

    return entities

