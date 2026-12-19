"""Runtime configuration, read from environment variables (and .env when running locally)."""

from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

# Locally a .env file is convenient; in Docker / DigitalOcean the real env vars win.
load_dotenv(override=False)


@dataclass(frozen=True)
class Config:
    gemini_api_key: str
    store_name: str  # optional explicit "fileSearchStores/..." override
    store_display_name: str
    model: str
    fallback_models: list[str]
    zendesk_base_url: str
    zendesk_locale: str
    max_articles: int
    output_dir: str
    chunk_max_words: int
    chunk_overlap_words: int


def load_config() -> Config:
    return Config(
        # The assignment's sample command uses API_KEY, so accept it as an alias.
        gemini_api_key=os.getenv("GEMINI_API_KEY") or os.getenv("API_KEY") or "",
        store_name=os.getenv("GEMINI_FILE_SEARCH_STORE", "").strip(),
        store_display_name=os.getenv("GEMINI_STORE_DISPLAY_NAME", "optibot-kb").strip(),
        model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip(),
        fallback_models=[m.strip() for m in os.getenv(
            "GEMINI_FALLBACK_MODELS", "gemini-3.1-flash-lite,gemini-3.6-flash").split(",") if m.strip()],
        zendesk_base_url=os.getenv("ZENDESK_BASE_URL", "https://support.optisigns.com").rstrip("/"),
        zendesk_locale=os.getenv("ZENDESK_LOCALE", "en-us").strip(),
        max_articles=int(os.getenv("MAX_ARTICLES", "0") or 0),
        output_dir=os.getenv("OUTPUT_DIR", "articles"),
        chunk_max_words=int(os.getenv("CHUNK_MAX_WORDS", "300")),
        chunk_overlap_words=int(os.getenv("CHUNK_OVERLAP_WORDS", "40")),
    )
