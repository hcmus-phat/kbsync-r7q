"""kb-sync entry point.

    python main.py                          # daily job: scrape -> Markdown -> sync the delta, then exit
    python main.py --limit 5 --out demo     # quick try on 5 articles (never deletes from the store)
    python main.py ask "How do I add a YouTube video?"
    python main.py status [article_id]      # read-only: store vs local files
    python main.py web                      # chat UI on http://127.0.0.1:8000

With no command it runs the daily job, so `docker run ... main.py` runs once and exits 0.
"""

from __future__ import annotations

import argparse
import logging
import sys


def _logging(level: int) -> None:
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s", stream=sys.stdout)
    for noisy in ("httpx", "httpx2", "httpcore"):  # the SDK logs every HTTP request otherwise
        logging.getLogger(noisy).setLevel(logging.WARNING)


def sync(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="main.py", description="Scrape the Help Center and sync the delta.",
                                     epilog="other commands: ask, status, web")
    parser.add_argument("--limit", type=int, help="only the first N articles (default: MAX_ARTICLES, 0 = all)")
    parser.add_argument("--out", help="folder for the Markdown files (default: OUTPUT_DIR, articles)")
    args = parser.parse_args(argv)
    _logging(logging.INFO)
    from kbsync.job import run

    try:
        return run(args.limit, args.out)
    except Exception:
        logging.getLogger("main").exception("Run failed")
        return 1


def ask(argv: list[str]) -> int:
    _logging(logging.WARNING)
    from kbsync.ask import ask as ask_bot

    return ask_bot(" ".join(argv) or "How do I add a YouTube video?")


def status(argv: list[str]) -> int:
    from kbsync.status import show

    return show(argv[0] if argv else None)


def web(argv: list[str]) -> int:
    _logging(logging.INFO)
    from kbsync.web.app import serve

    serve()
    return 0


COMMANDS = {"ask": ask, "status": status, "web": web}

if __name__ == "__main__":
    args = sys.argv[1:]
    command = COMMANDS.get(args[0]) if args else None
    sys.exit(command(args[1:]) if command else sync(args))
