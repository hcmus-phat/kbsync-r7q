from pathlib import Path

from kbsync.uploader import LocalDoc, RemoteDoc, estimate_chunks, load_local_docs, plan_sync, sync


def local(article_id: str, h: str, words: int = 100) -> LocalDoc:
    return LocalDoc(article_id=article_id, path=Path(f"{article_id}-x.md"), content_hash=h,
                    url=f"https://x/{article_id}", updated_at="2026-01-01", words=words)


def remote(name: str, article_id: str | None, h: str | None, failed: bool = False) -> RemoteDoc:
    return RemoteDoc(name=name, article_id=article_id, content_hash=h, failed=failed)


# -- estimate_chunks ---------------------------------------------------------

def test_estimate_chunks():
    assert estimate_chunks(0, 300, 40) == 0
    assert estimate_chunks(1, 300, 40) == 1
    assert estimate_chunks(300, 300, 40) == 1
    assert estimate_chunks(301, 300, 40) == 2
    assert estimate_chunks(560, 300, 40) == 2  # 300 + 260
    assert estimate_chunks(561, 300, 40) == 3


# -- plan_sync ----------------------------------------------------------------

def test_plan_classifies_added_updated_skipped_deleted():
    plan = plan_sync(
        [local("1", "a"), local("2", "b-new"), local("3", "c")],
        [remote("d2", "2", "b-old"), remote("d3", "3", "c"), remote("d4", "4", "gone")],
    )
    assert [d.article_id for d in plan.to_add] == ["1"]
    assert [(d.article_id, [r.name for r in old]) for d, old in plan.to_update] == [("2", ["d2"])]
    assert [d.article_id for d in plan.skipped] == ["3"]
    assert [r.name for r in plan.to_delete] == ["d4"]


def test_plan_removes_duplicates_of_unchanged_article():
    plan = plan_sync([local("1", "a")], [remote("d1", "1", "a"), remote("d1b", "1", "a"), remote("d1c", "1", "old")])
    assert [d.article_id for d in plan.skipped] == ["1"]
    assert sorted(r.name for r in plan.duplicates) == ["d1b", "d1c"]


def test_failed_copy_is_reuploaded():
    plan = plan_sync([local("1", "a")], [remote("d1", "1", "a", failed=True)])
    assert [d.article_id for d, _ in plan.to_update] == ["1"]


def test_unmanaged_documents_are_left_alone():
    plan = plan_sync([], [remote("manual", None, None)])
    assert [r.name for r in plan.unmanaged] == ["manual"]
    assert plan.to_delete == []


# -- sync against an in-memory store ------------------------------------------

class FakeStore:
    def __init__(self, docs, fail_ids=()):
        self.docs = {d.name: d for d in docs}
        self.fail_ids = set(fail_ids)
        self.events = []
        self._n = 0

    def list_documents(self):
        return list(self.docs.values())

    def upload(self, doc):
        self._n += 1
        name = f"new{self._n}"
        self.events.append(("upload", doc.article_id))
        if doc.article_id not in self.fail_ids:
            self.docs[name] = remote(name, doc.article_id, doc.content_hash)
        return doc.article_id

    def wait(self, handles):
        return [h not in self.fail_ids for h in handles]

    def delete(self, name):
        self.events.append(("delete", name))
        del self.docs[name]


def test_sync_end_to_end_and_idempotent():
    store = FakeStore([remote("d2", "2", "old"), remote("d4", "4", "x")])
    docs = [local("1", "a", words=500), local("2", "new")]

    r = sync(store, docs, max_words=300, overlap=40)
    assert (r.added, r.updated, r.skipped, r.deleted, r.failed) == (1, 1, 0, 1, 0)
    assert r.files_uploaded == 2 and r.chunks_uploaded == 2 + 1
    # new copy of article 2 is uploaded before the old one is deleted
    assert store.events.index(("upload", "2")) < store.events.index(("delete", "d2"))

    again = sync(store, docs, max_words=300, overlap=40)
    assert (again.added, again.updated, again.skipped, again.deleted) == (0, 0, 2, 0)


def test_failed_upload_keeps_old_copy_and_is_counted():
    store = FakeStore([remote("d2", "2", "old")], fail_ids={"2"})
    r = sync(store, [local("2", "new")], max_words=300, overlap=40)
    assert r.failed == 1 and r.updated == 0
    assert "d2" in store.docs  # nothing lost


def test_partial_scrape_does_not_delete():
    store = FakeStore([remote("d9", "9", "x")])
    r = sync(store, [local("1", "a")], max_words=300, overlap=40, allow_delete=False)
    assert r.deleted == 0 and "d9" in store.docs


# -- load_local_docs ----------------------------------------------------------

def test_load_local_docs_reads_header(tmp_path):
    (tmp_path / "77-hello.md").write_text(
        "# Hello\n\nArticle URL: https://x/77\nLast updated: 2026-02-03\n\nbody words here\n", encoding="utf-8")
    [doc] = load_local_docs(tmp_path)
    assert (doc.article_id, doc.url, doc.updated_at) == ("77", "https://x/77", "2026-02-03")
    assert doc.words == 11 and len(doc.content_hash) == 64
