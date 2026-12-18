"""Fetch published Help Center articles through the public Zendesk API.

The API returns the article body without the site chrome (header, nav, footer,
sidebars), which is a much cleaner starting point than scraping the HTML pages.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass

import requests

log = logging.getLogger(__name__)

RETRY_STATUSES = {429, 500, 502, 503, 504}


@dataclass(frozen=True)
class Article:
    id: int
    title: str
    html_url: str
    body: str  # HTML
    updated_at: str  # ISO-8601: Zendesk edited_at (last content edit), else updated_at


def _get_json(session: requests.Session, url: str, retries: int = 5) -> dict:
    for attempt in range(1, retries + 1):
        try:
            resp = session.get(url, timeout=30)
        except requests.RequestException as exc:
            if attempt == retries:
                raise
            wait = 2**attempt
            log.warning("GET %s failed (%s), retrying in %ss", url, exc, wait)
            time.sleep(wait)
            continue
        if resp.status_code in RETRY_STATUSES and attempt < retries:
            wait = int(resp.headers.get("Retry-After", 2**attempt))
            log.warning("GET %s -> %s, retrying in %ss", url, resp.status_code, wait)
            time.sleep(wait)
            continue
        resp.raise_for_status()
        return resp.json()
    raise RuntimeError("unreachable")


def fetch_articles(base_url: str, locale: str = "en-us", limit: int = 0) -> list[Article]:
    """Return published articles; `limit` > 0 caps how many are returned."""
    url: str | None = f"{base_url}/api/v2/help_center/{locale}/articles.json?per_page=100"
    articles: list[Article] = []
    with requests.Session() as session:
        session.headers["User-Agent"] = "kb-sync/1.0 (+help-center-mirror)"
        while url:
            data = _get_json(session, url)
            for raw in data.get("articles", []):
                if raw.get("draft") or not (raw.get("body") or "").strip():
                    continue
                articles.append(
                    Article(
                        id=raw["id"],
                        title=(raw.get("title") or "").strip(),
                        html_url=raw["html_url"],
                        body=raw["body"],
                        # updated_at also moves on metadata-only changes (labels, bulk edits);
                        # edited_at only moves when the title/body is edited.
                        updated_at=raw.get("edited_at") or raw.get("updated_at") or "",
                    )
                )
                if limit and len(articles) >= limit:
                    break
            url = None if limit and len(articles) >= limit else data.get("next_page")
    log.info("Fetched %d published articles from %s", len(articles), base_url)
    return articles
