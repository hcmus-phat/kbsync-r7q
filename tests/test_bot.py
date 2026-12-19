from types import SimpleNamespace as NS

import pytest
from google.genai import errors

from kbsync.bot import AllModelsFailed, Bot, build_contents, generate, sources_from, title_from_url
from kbsync.config import load_config

YT = "https://support.optisigns.com/hc/en-us/articles/360051014713-How-to-Use-YouTube-with-OptiSigns"


def api_error(code, status):
    return errors.APIError(code, {"error": {"code": code, "status": status, "message": status}})


def grounded_response(text, urls):
    chunks = [
        NS(retrieved_context=NS(title=f"{i}.md", uri=None, custom_metadata=[NS(key="url", string_value=u)]))
        for i, u in enumerate(urls)
    ]
    return NS(text=text, candidates=[NS(grounding_metadata=NS(grounding_chunks=chunks))])


class FakeModels:
    """Raises the queued errors in order, then answers."""

    def __init__(self, failures):
        self.failures = list(failures)
        self.calls = []

    def generate_content(self, model, contents, config):
        self.calls.append(model)
        if self.failures:
            raise self.failures.pop(0)
        return grounded_response(f"answer from {model}", [YT])


def test_title_from_url():
    assert title_from_url(YT) == "How to Use YouTube with OptiSigns"
    assert title_from_url("https://x.com/hc/en-us/articles/123") == "Help Center article"


def test_sources_dedup_limit_and_titles():
    urls = [YT, YT, "https://s/articles/1-A", "https://s/articles/2-B", "https://s/articles/3-C"]
    sources = sources_from(grounded_response("x", urls))
    assert [s["url"] for s in sources] == [YT, "https://s/articles/1-A", "https://s/articles/2-B"]
    assert sources[0]["title"] == "How to Use YouTube with OptiSigns"
    assert sources_from(NS(text="", candidates=[])) == []


def test_build_contents_keeps_last_turns_and_maps_roles():
    history = [{"role": "user" if i % 2 == 0 else "assistant", "content": f"m{i}"} for i in range(10)]
    contents = build_contents("new?", history)
    assert len(contents) == 7  # 6 history messages + the question
    assert contents[0] == {"role": "user", "parts": [{"text": "m4"}]}
    assert contents[1]["role"] == "model"
    assert contents[-1] == {"role": "user", "parts": [{"text": "new?"}]}


def test_generate_retries_then_falls_back():
    models = FakeModels([api_error(503, "UNAVAILABLE")] * 3 + [api_error(404, "NOT_FOUND")])
    model, resp = generate(NS(models=models), ["a", "b", "c"], "q", None, sleep=lambda s: None)
    assert model == "c"
    assert models.calls == ["a", "a", "a", "b", "c"]
    assert resp.text == "answer from c"


def test_generate_all_failed_and_non_retryable():
    with pytest.raises(AllModelsFailed):
        generate(NS(models=FakeModels([api_error(429, "RESOURCE_EXHAUSTED")] * 6)), ["a", "b"], "q", None,
                 sleep=lambda s: None)
    with pytest.raises(errors.APIError):  # a bad request is a bug, not something to retry
        generate(NS(models=FakeModels([api_error(400, "INVALID_ARGUMENT")])), ["a", "b"], "q", None)


def test_bot_answer_with_fake_client(monkeypatch):
    monkeypatch.setenv("GEMINI_FILE_SEARCH_STORE", "fileSearchStores/test")
    bot = Bot(cfg=load_config(), client=NS(models=FakeModels([])))
    reply = bot.answer("How do I add a YouTube video?", [{"role": "user", "content": "hi"}])
    assert reply["text"].startswith("answer from")
    assert reply["sources"] == [{"title": "How to Use YouTube with OptiSigns", "url": YT}]
