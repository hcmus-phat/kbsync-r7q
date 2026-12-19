# kb-sync: Help Center → Markdown → Gemini File Search

Scrapes the OptiSigns Help Center (Zendesk API), converts each article to clean Markdown, and keeps a
**Gemini File Search** store in sync (upload via API, delta only). OptiBot is Gemini + the
required system prompt + File Search over that store, usable from the CLI or a local chat UI.

```
main.py              the only entry point (daily job by default; ask / status / web commands)
kbsync/              config · scraper · converter · uploader (delta sync) · job · bot · ask · status
kbsync/web/          chat UI: FastAPI app + static/index.html
tests/  articles/  logs/  docs/  .do/app.yaml (DigitalOcean spec)
```

## Setup

```bash
cp .env.sample .env            # set GEMINI_API_KEY (free key: https://aistudio.google.com/apikey)
python -m venv .venv && .venv/Scripts/activate      # macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
```

## Run locally

```bash
python main.py                                  # scrape → articles/*.md → sync store, then exit
python main.py --limit 5 --out demo_out         # quick try on 5 articles (never deletes from the store)
python main.py status [article_id]              # read-only: what the next sync would do / hashes of one article
python main.py ask "How do I add a YouTube video?"   # ask OptiBot (retries, falls back to other models)
pip install -r requirements-web.txt && python main.py web   # chat UI on http://127.0.0.1:8000 (local only)
pytest                                          # 38 offline unit tests

docker build -t kb-sync .
docker run --rm -e API_KEY=... kb-sync main.py  # runs once, exits 0
```

`main.py` logs one summary line per run, e.g.
`RUN SUMMARY added=0 updated=2 skipped=397 deleted=0 failed=0 | embedded files=2 chunks~9 | store active=399`.

## How it works

- **Scrape:** `GET /api/v2/help_center/en-us/articles.json` (paged, with retry/backoff). The API body has
  no nav/ads/footer to begin with.
- **Clean:** strip scripts and pasted UI widgets; relative links, in-page anchors and image `src` become absolute
  `support.optisigns.com` URLs; video iframes become links; single-cell "NOTE/TIP" tables become
  blockquotes, layout tables are flattened, data tables stay tables; code blocks stay fenced and verbatim.
  Each file is `<article-id>-<slug>.md` and starts with `# Title`, `Article URL:` and `Last updated:`.
- **Delta:** no database. Each document in the store carries `article_id` + `content_hash` (SHA-256 of the
  Markdown) as custom metadata. A run lists the store and compares: new → upload, hash changed → upload new
  then delete old, same → skip, gone upstream → delete. Content hashes, plus Zendesk's `edited_at`
  (not `updated_at`, which also moves on metadata-only changes) in the header, avoid re-uploading unchanged text.
- **Chunking:** File Search's whitespace chunker, **300 words per chunk, 40 words overlap**. Help articles
  are short step-by-step sections; ~300 words holds one or two steps with their heading, which keeps
  retrieval precise, and the overlap avoids cutting a step in half. Because this chunker counts
  whitespace-separated words, the chunk count logged per run is computed locally with the same
  parameters (the API does not report it). Citations come back with the document's `url` metadata, so
  every chunk can be cited, not only the first one.

## Daily job

DigitalOcean App Platform **scheduled job** built from this Dockerfile, cron `0 2 * * *`
(Asia/Ho_Chi_Minh), `GEMINI_API_KEY` set as an encrypted env var.
Latest scheduled run on DigitalOcean: [`logs/do_scheduled_run_2026-12-18.txt`](logs/do_scheduled_run_2026-12-18.txt)
(DO logs need a login, so the run log is copied here) · first full sync: [`logs/first_full_run.txt`](logs/first_full_run.txt)

## Sample answer

![OptiBot answering "How do I add a YouTube video?" with cited sources](docs/ui-chat.png)

Local chat UI (`python main.py web`: FastAPI + one static page; multi-turn, last 6 messages sent as context; sources are
the grounded articles, up to 3). CLI output for the same question: [`docs/sample_answer.txt`](docs/sample_answer.txt).

## Notes

- **Assistant setup:** Google AI Studio's UI cannot attach a File Search store, so the assistant (verbatim system
  prompt + File Search tool) is defined in code (`kbsync/bot.py`) and the sanity check runs through `main.py ask` / the local UI.
- **Relative links** are kept, rewritten to absolute Help Center URLs so they still work outside the site and in citations.
- **Cut for time / next steps:** streamed answers, an automated answer-quality eval set, alerting on failed runs,
  and a public log URL (DigitalOcean logs need a login, so run logs are committed under `logs/`).
