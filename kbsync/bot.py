"""OptiBot core: Gemini + the verbatim system prompt + File Search over the synced store.

Shared by the CLI (`main.py ask`) and the local chat UI (`main.py web`).
"""

from __future__ import annotations

import logging
import re
import time
from urllib.parse import unquote, urlparse

from .config import Config, load_config

log = logging.getLogger("bot")

SYSTEM_PROMPT = """You are OptiBot, the customer-support bot for OptiSigns.com.
• Tone: helpful, factual, concise.
• Only answer using the uploaded docs.
• Max 5 bullet points; else link to the doc.
• Cite up to 3 "Article URL:" lines per reply."""

RETRYABLE = {429, 500, 503, 504}  # rate limited / model overloaded: worth another try
HISTORY_TURNS = 6  # previous messages sent along for multi-turn context


class AllModelsFailed(RuntimeError):
    """Every configured model errored (overloaded, rate limited or retired)."""


def find_store(client, display_name: str, explicit_name: str) -> str:
    if explicit_name:
        return explicit_name
    for store in client.file_search_stores.list(config={"page_size": 20}):
        if store.display_name == display_name:
            return store.name
    raise RuntimeError(f'No File Search store named "{display_name}". Run main.py first.')


def title_from_url(url: str) -> str:
    """'.../articles/360051014713-How-to-Use-YouTube-with-OptiSigns' -> 'How to Use YouTube with OptiSigns'."""
    slug = unquote(urlparse(url).path.rstrip("/").rsplit("/", 1)[-1])
    slug = re.sub(r"^\d+-?", "", slug)
    title = re.sub(r"[-_]+", " ", slug).strip()
    return title or "Help Center article"


def sources_from(response, limit: int = 3) -> list[dict]:
    """[{title, url}] of the documents the answer was grounded on, best first, deduplicated."""
    seen, out = set(), []
    candidate = response.candidates[0] if response.candidates else None
    meta = getattr(candidate, "grounding_metadata", None)
    for chunk in getattr(meta, "grounding_chunks", None) or []:
        ctx = getattr(chunk, "retrieved_context", None)
        if ctx is None:
            continue
        custom = {m.key: m.string_value for m in (ctx.custom_metadata or [])}
        url = custom.get("url") or ctx.uri or ""
        if url and url not in seen:
            seen.add(url)
            out.append({"title": title_from_url(url), "url": url})
    return out[:limit]


def generate(client, models: list[str], contents, config, attempts: int = 3, sleep=time.sleep):
    """Try each model in turn; retry transient errors with backoff. Returns (model, response)."""
    from google.genai import errors

    last_error: Exception | None = None
    for model in models:
        for attempt in range(1, attempts + 1):
            try:
                return model, client.models.generate_content(model=model, contents=contents, config=config)
            except errors.APIError as exc:
                last_error = exc
                if exc.code not in RETRYABLE and exc.code != 404:
                    raise
                if exc.code == 404 or attempt == attempts:  # model retired or still busy: next model
                    log.warning("[%s] %s %s, trying next model", model, exc.code, exc.status)
                    break
                wait = 2**attempt
                log.warning("[%s] %s %s, retrying in %ss", model, exc.code, exc.status, wait)
                sleep(wait)
    raise AllModelsFailed(f"All models failed, last error: {last_error}")


def build_contents(question: str, history: list[dict] | None) -> list[dict]:
    """Gemini 'contents' from the last few chat messages plus the new question."""
    contents = []
    for msg in (history or [])[-HISTORY_TURNS:]:
        text = (msg.get("content") or "").strip()
        if text:
            role = "model" if msg.get("role") == "assistant" else "user"
            contents.append({"role": role, "parts": [{"text": text}]})
    contents.append({"role": "user", "parts": [{"text": question}]})
    return contents


class Bot:
    """Holds the Gemini client and resolved store so each question is a single API call."""

    def __init__(self, cfg: Config | None = None, client=None):
        self.cfg = cfg or load_config()
        if client is None:
            from google import genai

            if not self.cfg.gemini_api_key:
                raise RuntimeError("GEMINI_API_KEY (or API_KEY) is not set")
            client = genai.Client(api_key=self.cfg.gemini_api_key)
        self.client = client
        self._store: str | None = None
        self.models = [self.cfg.model] + [m for m in self.cfg.fallback_models if m != self.cfg.model]

    @property
    def store(self) -> str:
        if self._store is None:
            self._store = find_store(self.client, self.cfg.store_display_name, self.cfg.store_name)
        return self._store

    def _config(self):
        from google.genai import types

        return types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            tools=[types.Tool(file_search=types.FileSearch(file_search_store_names=[self.store]))],
        )

    def answer(self, question: str, history: list[dict] | None = None) -> dict:
        """-> {"text", "sources": [{title, url}], "model"}"""
        model, response = generate(self.client, self.models, build_contents(question, history), self._config())
        return {"text": response.text or "", "sources": sources_from(response), "model": model}
