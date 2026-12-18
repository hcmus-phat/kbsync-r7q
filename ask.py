"""Ask OptiBot a question from the command line.

Usage:  python ask.py "How do I add a YouTube video?"
"""

from __future__ import annotations

import logging
import sys

from bot import AllModelsFailed, Bot


def ask(question: str) -> int:
    logging.basicConfig(level=logging.WARNING, format="%(message)s", stream=sys.stderr)
    try:
        reply = Bot().answer(question)
    except AllModelsFailed as exc:
        print(exc, file=sys.stderr)
        return 1
    print(f"Q: {question}   (model: {reply['model']})\n")
    print(reply["text"] or "(no answer)")
    if reply["sources"]:  # grounded sources, so every reply carries citations even if the model omits them
        print("\nSources:")
        for src in reply["sources"]:
            print(f"Article URL: {src['url']}")
    return 0


if __name__ == "__main__":
    sys.exit(ask(" ".join(sys.argv[1:]) or "How do I add a YouTube video?"))
