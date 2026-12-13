"""api/catch_log.py's Firestore store against a small fake Firestore (no network): the document
layout users/<account>/catches/<entry>, ordering, the cap, idempotent import, delete all."""

import pytest
from api import catch_log


class Snap:
    def __init__(self, ref, data):
        self.reference, self.id, self._data = ref, ref.id, data

    @property
    def exists(self):
        return self._data is not None

    def to_dict(self):
        return dict(self._data) if self._data is not None else None


class Doc:
    def __init__(self, db, path):
        self.db, self.path, self.id = db, path, path.split("/")[-1]

    def collection(self, name):
        return Coll(self.db, f"{self.path}/{name}")

    def get(self):
        return Snap(self, self.db.docs.get(self.path))

    def set(self, data):
        self.db.docs[self.path] = dict(data)
        self.db.writes += 1

    def delete(self):
        self.db.docs.pop(self.path, None)


class Query:
    def __init__(self, coll, order=None, desc=False, limit=None):
        self.coll, self.order, self.desc, self._limit = coll, order, desc, limit

    def limit(self, n):
        return Query(self.coll, self.order, self.desc, n)

    def stream(self):
        snaps = self.coll.stream()
        if self.order:
            snaps.sort(key=lambda s: s.to_dict()[self.order], reverse=self.desc)
        return snaps[: self._limit] if self._limit else snaps


class Coll:
    def __init__(self, db, path):
        self.db, self.path = db, path

    def document(self, id_):
        return Doc(self.db, f"{self.path}/{id_}")

    def stream(self):
        prefix = self.path + "/"
        return [
            Snap(Doc(self.db, p), d)
            for p, d in self.db.docs.items()
            if p.startswith(prefix) and "/" not in p[len(prefix) :]
        ]

    def order_by(self, field, direction="ASCENDING"):
        return Query(self, field, direction == "DESCENDING")

    def select(self, fields):
        return self

    def count(self):
        coll = self

        class Agg:
            def get(self):
                return [[type("Result", (), {"value": len(coll.stream())})()]]

        return Agg()


class Batch:
    def __init__(self, db):
        self.db, self.ops = db, []

    def set(self, ref, data):
        self.ops.append(("set", ref, data))

    def delete(self, ref):
        self.ops.append(("delete", ref, None))

    def commit(self):
        self.db.batches += 1
        for op, ref, data in self.ops:
            ref.set(data) if op == "set" else ref.delete()


class FakeFirestore:
    def __init__(self):
        self.docs, self.writes, self.batches = {}, 0, 0

    def collection(self, name):
        return Coll(self, name)

    def batch(self):
        return Batch(self)


@pytest.fixture
def db():
    return FakeFirestore()


@pytest.fixture
def store(db):
    return catch_log.FirestoreStore(client=db)


def e(id_, saved="2026-11-08T10:00:00Z", **more):
    return {"id": id_, "savedAt": saved, "species": "Red drum", **more}


def test_documents_live_under_the_account(store, db):
    store.put("acct-1", e("a1"))
    assert list(db.docs) == ["users/acct-1/catches/a1"]
    assert store.get("acct-1", "a1")["species"] == "Red drum"
    assert store.get("acct-2", "a1") is None


def test_list_is_newest_first_and_per_account(store):
    store.put("acct-1", e("old", "2026-01-01T00:00:00Z"))
    store.put("acct-1", e("new", "2026-06-01T00:00:00Z"))
    store.put("acct-2", e("other"))
    assert [x["id"] for x in store.list("acct-1")] == ["new", "old"]


def test_the_cap_refuses_new_entries_but_allows_replacing(store, monkeypatch):
    monkeypatch.setattr(catch_log, "MAX_ENTRIES", 1)
    store.put("acct-1", e("a1"))
    with pytest.raises(catch_log.LogFull):
        store.put("acct-1", e("a2"))
    store.put("acct-1", e("a1", note="edited"))
    assert store.get("acct-1", "a1")["note"] == "edited"


def test_import_skips_existing_ids_and_respects_the_cap(store, monkeypatch):
    store.put("acct-1", e("a1", note="kept"))
    assert store.put_many("acct-1", [e("a1", note="new"), e("a2"), e("a3")]) == 2
    assert store.get("acct-1", "a1")["note"] == "kept"
    monkeypatch.setattr(catch_log, "MAX_ENTRIES", 4)
    assert store.put_many("acct-1", [e("a4"), e("a5"), e("a6")]) == 1


def test_import_writes_in_batches(store, db):
    assert store.put_many("acct-1", [e(f"x{i}") for i in range(900)]) == 300  # the cap
    assert db.batches == 1
    store.delete_all("acct-1")
    catch_log_cap = catch_log.MAX_ENTRIES
    try:
        catch_log.MAX_ENTRIES = 1000
        store.put_many("acct-1", [e(f"y{i}") for i in range(900)])
        assert db.batches == 1 + 1 + 3  # the delete, then 400 + 400 + 100
    finally:
        catch_log.MAX_ENTRIES = catch_log_cap


def test_delete_one_and_all(store):
    for i in range(3):
        store.put("acct-1", e(f"a{i}"))
    store.put("acct-2", e("b1"))
    assert store.delete("acct-1", "a0") is True
    assert store.delete("acct-1", "a0") is False
    assert store.delete_all("acct-1") == 2
    assert store.list("acct-1") == [] and len(store.list("acct-2")) == 1


def test_memory_store_matches(monkeypatch):
    store = catch_log.MemoryStore()
    store.put("acct-1", e("old", "2026-01-01T00:00:00Z"))
    store.put("acct-1", e("new", "2026-06-01T00:00:00Z"))
    assert [x["id"] for x in store.list("acct-1")] == ["new", "old"]
    assert store.put_many("acct-1", [e("new"), e("third")]) == 1
    assert store.delete("acct-1", "old") and not store.delete("acct-1", "old")
    assert store.delete_all("acct-1") == 2


def test_the_store_is_made_once_and_memory_is_chosen_by_setting(monkeypatch):
    monkeypatch.setattr(catch_log, "_store", None)
    monkeypatch.setattr(catch_log, "CATCH_LOG", "memory")
    first = catch_log.store()
    assert isinstance(first, catch_log.MemoryStore) and catch_log.store() is first
