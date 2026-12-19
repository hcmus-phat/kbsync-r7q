"""Ask OptiBot one question and print the answer with its cited Article URLs."""

from __future__ import annotations

import sys

from .bot import AllModelsFailed, Bot


def ask(question: str) -> int:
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

