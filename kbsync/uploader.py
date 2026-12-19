"""Sync local Markdown articles into a Gemini File Search store, uploading only the delta.

State lives in the store itself: every uploaded document carries custom metadata
(`article_id`, `content_hash`, `url`, `updated_at`). Each run lists the store,
compares hashes with the freshly scraped files, and then:

    new article            -> upload                      (added)
    content hash changed   -> upload new, then delete old (updated)
    same hash              -> nothing                     (skipped)
    gone from Help Center  -> delete                      (deleted)

No database or bucket is needed, and re-running after a crash is safe: duplicate
documents for one article are cleaned up on the next run.
"""

from __future__ import annotations

import hashlib
import logging
import math
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Protocol

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# data types
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class LocalDoc:
    article_id: str
    path: Path
    content_hash: str
    url: str
    updated_at: str
    words: int


@dataclass(frozen=True)
class RemoteDoc:
    name: str  # "fileSearchStores/.../documents/..."
    article_id: str | None
    content_hash: str | None
    failed: bool = False


@dataclass
class SyncPlan:
    to_add: list[LocalDoc] = field(default_factory=list)
    to_update: list[tuple[LocalDoc, list[RemoteDoc]]] = field(default_factory=list)
    skipped: list[LocalDoc] = field(default_factory=list)
    to_delete: list[RemoteDoc] = field(default_factory=list)  # articles removed upstream
    duplicates: list[RemoteDoc] = field(default_factory=list)  # extra copies of an unchanged article
    unmanaged: list[RemoteDoc] = field(default_factory=list)  # docs without our metadata: left alone


@dataclass
class SyncResult:
    added: int = 0
    updated: int = 0
    skipped: int = 0
    deleted: int = 0
    failed: int = 0
    files_uploaded: int = 0
    chunks_uploaded: int = 0  # estimate, see estimate_chunks()

    def as_dict(self) -> dict:
        return dict(self.__dict__)


# ---------------------------------------------------------------------------
# pure helpers (unit tested)
# ---------------------------------------------------------------------------

def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def estimate_chunks(words: int, max_words: int, overlap: int) -> int:
    """Chunks produced by the File Search whitespace chunker.

    The service splits on whitespace ("tokens are defined as words"), with a
    window of `max_words` that advances by `max_words - overlap`, so the count
    can be reproduced locally. The API does not report it per document.
    """
    if words <= 0:
        return 0
    if words <= max_words:
        return 1
    step = max(1, max_words - overlap)
    return 1 + math.ceil((words - max_words) / step)


def plan_sync(local: Iterable[LocalDoc], remote: Iterable[RemoteDoc]) -> SyncPlan:
    plan = SyncPlan()
    by_article: dict[str, list[RemoteDoc]] = {}
    for doc in remote:
        if doc.article_id is None:
            plan.unmanaged.append(doc)
        else:
            by_article.setdefault(doc.article_id, []).append(doc)

    local_ids = set()
    for doc in local:
        local_ids.add(doc.article_id)
        existing = by_article.get(doc.article_id, [])
        current = [r for r in existing if r.content_hash == doc.content_hash and not r.failed]
        if not existing:
            plan.to_add.append(doc)
        elif current:
            plan.skipped.append(doc)
            keep = current[0]
            plan.duplicates.extend(r for r in existing if r is not keep)
        else:
            plan.to_update.append((doc, existing))

    for article_id, docs in by_article.items():
        if article_id not in local_ids:
            plan.to_delete.extend(docs)
    return plan


def load_local_docs(directory: Path) -> list[LocalDoc]:
    """Read the Markdown files written by the converter (file name: <id>-<slug>.md)."""
    docs = []
    for path in sorted(directory.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        url = updated = ""
        for line in text.splitlines()[:6]:
            if line.startswith("Article URL:"):
                url = line.split(":", 1)[1].strip()
            elif line.startswith("Last updated:"):
                updated = line.split(":", 1)[1].strip()
        docs.append(
            LocalDoc(
                article_id=path.name.split("-", 1)[0],
                path=path,
                content_hash=content_hash(text),
                url=url,
                updated_at=updated,
                words=len(text.split()),
            )
        )
    return docs


# ---------------------------------------------------------------------------
# store access
# ---------------------------------------------------------------------------

class Store(Protocol):
    def list_documents(self) -> list[RemoteDoc]: ...
    def upload(self, doc: LocalDoc) -> object: ...  # returns a pending handle
    def wait(self, handles: list[object]) -> list[bool]: ...  # success flag per handle
    def delete(self, name: str) -> None: ...


class GeminiStore:
    """Gemini File Search store, via the google-genai SDK."""

    def __init__(self, client, store_name: str, max_words: int, overlap: int,
                 upload_delay: float = 1.0, max_retries: int = 6):
        self.client = client
        self.name = store_name
        self.max_words = max_words
        self.overlap = overlap
        self.upload_delay = upload_delay
        self.max_retries = max_retries

    @classmethod
    def find_or_create(cls, client, display_name: str, explicit_name: str = "", **kwargs) -> "GeminiStore":
        if explicit_name:
            store = client.file_search_stores.get(name=explicit_name)
            log.info("Using store %s (%s) from GEMINI_FILE_SEARCH_STORE", store.name, store.display_name)
            return cls(client, store.name, **kwargs)
        for store in client.file_search_stores.list(config={"page_size": 20}):
            if store.display_name == display_name:
                log.info("Using existing store %s (%s)", store.name, display_name)
                return cls(client, store.name, **kwargs)
        store = client.file_search_stores.create(config={"display_name": display_name})
        log.info("Created store %s (%s)", store.name, display_name)
        return cls(client, store.name, **kwargs)

    # -- retry wrapper for rate limits / transient errors ------------------
    def _call(self, fn, *args, **kwargs):
        from google.genai import errors

        for attempt in range(1, self.max_retries + 1):
            try:
                return fn(*args, **kwargs)
            except errors.APIError as exc:
                if exc.code not in (429, 500, 502, 503, 504) or attempt == self.max_retries:
                    raise
                wait = min(60, 2**attempt)
                log.warning("Gemini API %s, retrying in %ss (%d/%d)", exc.code, wait, attempt, self.max_retries)
                time.sleep(wait)

    def list_documents(self) -> list[RemoteDoc]:
        docs = []
        for d in self._call(self.client.file_search_stores.documents.list, parent=self.name,
                            config={"page_size": 20}):
            meta = {m.key: m.string_value for m in (d.custom_metadata or [])}
            state = str(getattr(d.state, "value", d.state) or "")
            docs.append(RemoteDoc(name=d.name, article_id=meta.get("article_id"),
                                  content_hash=meta.get("content_hash"), failed=state.endswith("FAILED")))
        return docs

    def upload(self, doc: LocalDoc):
        config = {
            "display_name": doc.path.name,
            "mime_type": "text/markdown",
            "custom_metadata": [
                {"key": "article_id", "string_value": doc.article_id},
                {"key": "content_hash", "string_value": doc.content_hash},
                {"key": "url", "string_value": doc.url},
                {"key": "updated_at", "string_value": doc.updated_at},
            ],
            "chunking_config": {
                "white_space_config": {"max_tokens_per_chunk": self.max_words, "max_overlap_tokens": self.overlap}
            },
        }
        op = self._call(self.client.file_search_stores.upload_to_file_search_store,
                        file_search_store_name=self.name, file=str(doc.path), config=config)
        time.sleep(self.upload_delay)  # stay polite with free-tier rate limits
        return op

    def wait(self, handles: list, timeout: float = 900) -> list[bool]:
        deadline = time.monotonic() + timeout
        ops = list(handles)
        while any(not op.done for op in ops) and time.monotonic() < deadline:
            time.sleep(3)
            ops = [op if op.done else self._call(self.client.operations.get, op) for op in ops]
        results = []
        for op in ops:
            ok = bool(op.done) and not op.error
            if not ok:
                log.error("Indexing failed or timed out: %s", op.error or op.name)
            results.append(ok)
        return results

    def delete(self, name: str) -> None:
        self._call(self.client.file_search_stores.documents.delete, name=name, config={"force": True})

    def stats(self) -> dict:
        s = self._call(self.client.file_search_stores.get, name=self.name)
        return {"active": s.active_documents_count or 0, "pending": s.pending_documents_count or 0,
                "failed": s.failed_documents_count or 0, "size_bytes": s.size_bytes or 0}


# ---------------------------------------------------------------------------
# orchestration
# ---------------------------------------------------------------------------

def sync(store: Store, local_docs: list[LocalDoc], max_words: int, overlap: int,
         batch_size: int = 20, allow_delete: bool = True, workers: int = 4) -> SyncResult:
    """Apply the delta. `allow_delete=False` (partial scrape) keeps docs missing locally."""
    plan = plan_sync(local_docs, store.list_documents())
    result = SyncResult(skipped=len(plan.skipped))
    if not allow_delete and plan.to_delete:
        log.info("Partial scrape: keeping %d store documents not seen in this run", len(plan.to_delete))
        plan.to_delete = []
    log.info("Plan: add=%d update=%d skip=%d delete=%d duplicates=%d unmanaged=%d",
             len(plan.to_add), len(plan.to_update), len(plan.skipped), len(plan.to_delete),
             len(plan.duplicates), len(plan.unmanaged))
    for doc in plan.unmanaged:
        log.warning("Leaving document without article metadata untouched: %s", doc.name)

    # (doc, old remote copies to remove once the new copy is indexed)
    work: list[tuple[LocalDoc, list[RemoteDoc]]] = [(d, []) for d in plan.to_add] + plan.to_update

    def start_upload(item):
        doc, _ = item
        try:
            return store.upload(doc)
        except Exception as exc:  # one bad file must not stop the run
            log.error("Upload failed for %s: %s", doc.path.name, exc)
            return None

    # Upload in batches: start a batch of uploads (a few in parallel), then wait for all of them.
    for start in range(0, len(work), batch_size):
        batch = work[start:start + batch_size]
        with ThreadPoolExecutor(max_workers=workers) as pool:
            ops = list(pool.map(start_upload, batch))
        handles = [op for op in ops if op is not None]
        started = [item for item, op in zip(batch, ops) if op is not None]
        result.failed += len(batch) - len(started)
        for (doc, old), ok in zip(started, store.wait(handles)):
            if not ok:
                result.failed += 1
                continue
            chunks = estimate_chunks(doc.words, max_words, overlap)
            result.files_uploaded += 1
            result.chunks_uploaded += chunks
            if old:
                result.updated += 1
                for r in old:  # new copy is live, now drop the stale one(s)
                    store.delete(r.name)
                log.info("updated %s (%d chunks)", doc.path.name, chunks)
            else:
                result.added += 1
                log.info("added   %s (%d chunks)", doc.path.name, chunks)
        log.info("Progress: %d/%d uploads processed", min(start + batch_size, len(work)), len(work))

    for r in plan.to_delete + plan.duplicates:
        store.delete(r.name)
        if r in plan.to_delete:
            result.deleted += 1
        log.info("deleted %s (article %s)", r.name, r.article_id)
    return result
