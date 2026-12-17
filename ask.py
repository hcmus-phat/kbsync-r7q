"""Ask OptiBot a question: Gemini + the verbatim system prompt + File Search over the synced store.

Usage:  python ask.py "How do I add a YouTube video?"
"""

from __future__ import annotations

import sys
import time

from config import load_config

SYSTEM_PROMPT = """You are OptiBot, the customer-support bot for OptiSigns.com.
• Tone: helpful, factual, concise.
• Only answer using the uploaded docs.
• Max 5 bullet points; else link to the doc.
• Cite up to 3 "Article URL:" lines per reply."""


def find_store(client, display_name: str, explicit_name: str) -> str:
    if explicit_name:
        return explicit_name
    for store in client.file_search_stores.list(config={"page_size": 20}):
        if store.display_name == display_name:
            return store.name
    raise SystemExit(f'No File Search store named "{display_name}". Run main.py first.')


def sources_from(response, limit: int = 3) -> list[tuple[str, str]]:
    """(title, url) of the documents the answer was grounded on, best first, deduplicated."""
    seen, out = set(), []
    candidate = response.candidates[0] if response.candidates else None
    meta = getattr(candidate, "grounding_metadata", None)
    for chunk in getattr(meta, "grounding_chunks", None) or []:
        ctx = chunk.retrieved_context
        if ctx is None:
            continue
        custom = {m.key: m.string_value for m in (ctx.custom_metadata or [])}
        url = custom.get("url") or ctx.uri or ""
        if url and url not in seen:
            seen.add(url)
            out.append((ctx.title or "", url))
    return out[:limit]


RETRYABLE = {429, 500, 503, 504}  # rate limited / model overloaded: worth another try


def generate(client, models: list[str], question: str, config, attempts: int = 3):
    """Try each model in turn; retry transient errors with backoff. Returns (model, response)."""
    from google.genai import errors

    last_error: Exception | None = None
    for model in models:
        for attempt in range(1, attempts + 1):
            try:
                return model, client.models.generate_content(model=model, contents=question, config=config)
            except errors.APIError as exc:
                last_error = exc
                if exc.code not in RETRYABLE and exc.code != 404:
                    raise
                if exc.code == 404 or attempt == attempts:  # model retired or still busy: next model
                    print(f"[{model}] {exc.code} {exc.status}, trying next model", file=sys.stderr)
                    break
                wait = 2**attempt
                print(f"[{model}] {exc.code} {exc.status}, retrying in {wait}s", file=sys.stderr)
                time.sleep(wait)
    raise SystemExit(f"All models failed, last error: {last_error}")


def ask(question: str) -> None:
    from google import genai
    from google.genai import types

    cfg = load_config()
    client = genai.Client(api_key=cfg.gemini_api_key)
    store = find_store(client, cfg.store_display_name, cfg.store_name)
    config = types.GenerateContentConfig(
        system_instruction=SYSTEM_PROMPT,
        tools=[types.Tool(file_search=types.FileSearch(file_search_store_names=[store]))],
    )
    models = [cfg.model] + [m for m in cfg.fallback_models if m != cfg.model]
    model, response = generate(client, models, question, config)
    print(f"Q: {question}   (model: {model})\n")
    print(response.text or "(no answer)")
    sources = sources_from(response)
    if sources:  # grounded sources, so every reply carries citations even if the model omits them
        print("\nSources:")
        for _, url in sources:
            print(f"Article URL: {url}")


if __name__ == "__main__":
    ask(" ".join(sys.argv[1:]) or "How do I add a YouTube video?")
