"""Daily job: scrape the Help Center, convert to Markdown, sync the delta to Gemini File Search.

Exit code 0 on success, 1 if anything failed (so the scheduler marks the run as failed).

    python main.py                          # full run (what the daily job does)
    python main.py --limit 5 --out demo     # quick try: 5 articles into demo/, deletes nothing in the store
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import logging
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from config import load_config
from converter import article_filename, article_to_markdown
from scraper import fetch_articles
from uploader import GeminiStore, estimate_chunks, load_local_docs, sync

log = logging.getLogger("main")


def write_markdown(articles, out_dir: Path) -> int:
    out_dir.mkdir(parents=True, exist_ok=True)
    wanted = set()
    for a in articles:
        name = article_filename(a.id, a.title)
        wanted.add(name)
        (out_dir / name).write_text(article_to_markdown(a.title, a.body, a.html_url, a.updated_at), encoding="utf-8", newline="\n")
    for stale in out_dir.glob("*.md"):  # articles removed upstream (or renamed)
        if stale.name not in wanted:
            stale.unlink()
    return len(wanted)


def run(limit: int | None = None, out: str | None = None) -> int:
    cfg = load_config()
    if limit is not None:
        cfg = dataclasses.replace(cfg, max_articles=limit)
    if out is not None:
        cfg = dataclasses.replace(cfg, output_dir=out)
    started = time.monotonic()
    if not cfg.gemini_api_key:
        log.error("GEMINI_API_KEY (or API_KEY) is not set")
        return 1

    articles = fetch_articles(cfg.zendesk_base_url, cfg.zendesk_locale, cfg.max_articles)
    if not articles:
        log.error("No articles fetched; refusing to sync (would delete everything)")
        return 1
    out_dir = Path(cfg.output_dir)
    written = write_markdown(articles, out_dir)
    local_docs = load_local_docs(out_dir)
    total_chunks = sum(estimate_chunks(d.words, cfg.chunk_max_words, cfg.chunk_overlap_words) for d in local_docs)
    log.info("Wrote %d Markdown files to %s/ (%d words, ~%d chunks at %d words/%d overlap)",
             written, out_dir, sum(d.words for d in local_docs), total_chunks,
             cfg.chunk_max_words, cfg.chunk_overlap_words)

    from google import genai  # imported late so --help style failures stay cheap

    client = genai.Client(api_key=cfg.gemini_api_key)
    store = GeminiStore.find_or_create(client, cfg.store_display_name, cfg.store_name,
                                       max_words=cfg.chunk_max_words, overlap=cfg.chunk_overlap_words)
    result = sync(store, local_docs, cfg.chunk_max_words, cfg.chunk_overlap_words,
                  allow_delete=cfg.max_articles == 0)  # a capped scrape is not the full picture
    stats = store.stats()

    summary = {
        "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "store": store.name,
        "articles_scraped": len(articles),
        **result.as_dict(),
        "store_active_documents": stats["active"],
        "store_failed_documents": stats["failed"],
        "duration_s": round(time.monotonic() - started, 1),
    }
    Path("last_run.json").write_text(json.dumps(summary, indent=2), encoding="utf-8", newline="\n")
    log.info(
        "RUN SUMMARY added=%d updated=%d skipped=%d deleted=%d failed=%d | embedded files=%d chunks~%d "
        "| store active=%d failed=%d | %.0fs",
        result.added, result.updated, result.skipped, result.deleted, result.failed,
        result.files_uploaded, result.chunks_uploaded, stats["active"], stats["failed"], summary["duration_s"],
    )
    return 1 if result.failed else 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Scrape the Help Center and sync the delta to File Search.")
    parser.add_argument("--limit", type=int, help="only the first N articles (default: MAX_ARTICLES, 0 = all)")
    parser.add_argument("--out", help="folder for the Markdown files (default: OUTPUT_DIR, articles)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
                        stream=sys.stdout)
    for noisy in ("httpx", "httpx2", "httpcore"):  # the SDK logs every HTTP request otherwise
        logging.getLogger(noisy).setLevel(logging.WARNING)
    try:
        code = run(args.limit, args.out)
    except Exception:
        log.exception("Run failed")
        code = 1
    sys.exit(code)


if __name__ == "__main__":
    main()
