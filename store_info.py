"""Look inside the File Search store and compare it with the local Markdown files (read-only).

    python store_info.py                 # what would the next sync do? (new / changed / same / removed)
    python store_info.py 360051014713    # one article: local hash vs the hash stored in its metadata
"""

from __future__ import annotations

import sys
from pathlib import Path

from bot import find_store
from config import load_config
from uploader import RemoteDoc, load_local_docs, plan_sync


def short(h: str | None) -> str:
    return (h or "-")[:16] + ("…" if h else "")


def main(argv: list[str]) -> int:
    from google import genai

    cfg = load_config()
    client = genai.Client(api_key=cfg.gemini_api_key)
    store_name = find_store(client, cfg.store_display_name, cfg.store_name)
    raw = list(client.file_search_stores.documents.list(parent=store_name, config={"page_size": 20}))
    meta = {d.name: {m.key: m.string_value for m in (d.custom_metadata or [])} for d in raw}
    state = {d.name: str(getattr(d.state, "value", d.state)).replace("STATE_", "") for d in raw}
    remote = [RemoteDoc(d.name, meta[d.name].get("article_id"), meta[d.name].get("content_hash"),
                        failed=state[d.name].endswith("FAILED")) for d in raw]
    local = load_local_docs(Path(cfg.output_dir))

    active = sum(1 for s in state.values() if s == "ACTIVE")
    print(f'Store  {store_name} ("{cfg.store_display_name}"): {len(raw)} documents, {active} active')
    print(f"Local  {cfg.output_dir}/: {len(local)} Markdown files\n")

    if argv:  # one article in detail
        article_id = argv[0]
        mine = next((d for d in local if d.article_id == article_id), None)
        theirs = [d for d in raw if meta[d.name].get("article_id") == article_id]
        print(f"Article {article_id}")
        if mine:
            print(f"  local : {mine.path.as_posix()}")
            print(f"          hash {short(mine.content_hash)}   last updated {mine.updated_at}")
        else:
            print("  local : (no file: removed from the Help Center?)")
        for d in theirs:
            m = meta[d.name]
            print(f"  store : {d.display_name}   [{state[d.name]}]")
            print(f"          hash {short(m.get('content_hash'))}   last updated {m.get('updated_at')}")
            print(f"          url  {m.get('url')}")
        if not theirs:
            print("  store : (not uploaded yet)")
        if mine and not theirs:
            verdict = "not in the store yet -> main.py will ADD it"
        elif not mine:
            verdict = "gone from the Help Center -> main.py will DELETE it from the store"
        elif any(meta[d.name].get("content_hash") == mine.content_hash for d in theirs):
            verdict = "hashes match -> main.py will SKIP it (nothing re-uploaded)"
        else:
            verdict = "hashes differ -> main.py will UPDATE it (upload new version, then delete old)"
        print(f"\n  => {verdict}")
        return 0

    plan = plan_sync(local, remote)
    rows = [
        ("new      -> upload", [d.path.name for d in plan.to_add]),
        ("changed  -> re-upload", [d.path.name for d, _ in plan.to_update]),
        ("same     -> skip", [d.path.name for d in plan.skipped]),
        ("removed  -> delete", [meta[r.name].get("article_id") for r in plan.to_delete]),
    ]
    print("If main.py synced these files now:")
    for label, names in rows:
        print(f"  {label:<24}{len(names):>5}")
        if 0 < len(names) <= 10 and not label.startswith("same"):
            for n in names:
                print(f"      {n}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
