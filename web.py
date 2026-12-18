"""Local chat UI for OptiBot.

Run:  python web.py   ->  http://127.0.0.1:8000   (PORT env var to change the port)
"""

from __future__ import annotations

import logging
import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, field_validator

from bot import AllModelsFailed, Bot

log = logging.getLogger("web")
STATIC = Path(__file__).parent / "static"
MAX_QUESTION_CHARS = 1000


class Message(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=8000)


class ChatRequest(BaseModel):
    question: str
    history: list[Message] = Field(default_factory=list, max_length=50)

    @field_validator("question")
    @classmethod
    def _check_question(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("question must not be empty")
        if len(value) > MAX_QUESTION_CHARS:
            raise ValueError(f"question must be at most {MAX_QUESTION_CHARS} characters")
        return value


class Source(BaseModel):
    title: str
    url: str


class ChatResponse(BaseModel):
    answer: str
    sources: list[Source]
    model: str


@lru_cache(maxsize=1)
def get_bot() -> Bot:
    return Bot()


app = FastAPI(title="OptiBot demo", docs_url=None, redoc_url=None)


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


@app.post("/api/chat", response_model=ChatResponse)
def chat(req: ChatRequest, bot: Bot = Depends(get_bot)) -> ChatResponse:
    history = [m.model_dump() for m in req.history]
    try:
        reply = bot.answer(req.question, history)
    except AllModelsFailed as exc:
        log.warning("%s", exc)
        raise HTTPException(503, "OptiBot is busy right now (the AI model is overloaded). Please try again.")
    except Exception:
        log.exception("chat failed")
        raise HTTPException(500, "Something went wrong while answering. Please try again.")
    return ChatResponse(answer=reply["text"], sources=reply["sources"], model=reply["model"])


if __name__ == "__main__":
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for noisy in ("httpx", "httpx2", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    uvicorn.run(app, host="127.0.0.1", port=int(os.getenv("PORT", "8000")))
