from kbsync import scraper


def page(ids, next_page=None, **extra):
    arts = [{"id": i, "title": f" T{i} ", "html_url": f"https://s/articles/{i}", "body": "<p>x</p>",
             "updated_at": "2026-12-17T20:43:12Z", "edited_at": "2026-11-25T17:31:43Z", **extra} for i in ids]
    return {"articles": arts, "next_page": next_page}


def test_fetch_follows_pages_skips_drafts_and_uses_edited_at(monkeypatch):
    pages = {"p1": page([1, 2], next_page="p2"), "p2": page([3])}
    pages["p2"]["articles"].append({"id": 4, "title": "d", "html_url": "u", "body": "<p>x</p>", "draft": True})
    pages["p2"]["articles"].append({"id": 5, "title": "e", "html_url": "u", "body": "  "})
    monkeypatch.setattr(scraper, "_get_json", lambda s, url: pages["p1" if "articles.json" in url else url])
    arts = scraper.fetch_articles("https://s")
    assert [a.id for a in arts] == [1, 2, 3]
    assert arts[0].title == "T1"
    assert arts[0].updated_at == "2026-11-25T17:31:43Z"  # content edit date, not metadata churn


def test_fetch_limit_stops_paging(monkeypatch):
    calls = []

    def fake(s, url):
        calls.append(url)
        return page([1, 2, 3], next_page="more")

    monkeypatch.setattr(scraper, "_get_json", fake)
    assert [a.id for a in scraper.fetch_articles("https://s", limit=2)] == [1, 2]
    assert len(calls) == 1
