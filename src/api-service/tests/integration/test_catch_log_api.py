"""The catch log endpoints: each signed-in angler's own catches, kept by account (api/catch_log.py),
here in memory. Google's token check is stubbed: the token "ann" is one account, "bob" another."""

import pytest
from api import catch_log, user_auth
from api.main import app
from fastapi.testclient import TestClient

client = TestClient(app)

PHOTO = "data:image/jpeg;base64,/9j/4AAQSkZJRg=="


def entry(id_="a1", **changes):
    return {
        "id": id_,
        "savedAt": "2026-11-08T10:00:00Z",
        "species": "Red drum",
        "scientificName": "Sciaenops ocellatus",
        "confidence": 0.92,
        "corrected": False,
        "ragKeys": ["red_drum"],
        "date": "2026-11-08",
        "jurisdiction": "Florida",
        "placeLabel": "Florida",
        "place": {
            "jurisdiction": "Florida",
            "kind": "state",
            "nearest_state": "Florida",
            "label": "Florida",
            "catch_date": "2026-11-08",
        },
        "photo": PHOTO,
        "note": "",
        **changes,
    }


@pytest.fixture(autouse=True)
def accounts(monkeypatch):
    """Sign-in on, two accounts, and a fresh in-memory store."""

    def verify(token):
        if token not in ("ann", "bob"):
            raise ValueError("bad token")
        return {
            "iss": "https://accounts.google.com",
            "sub": f"id-{token}",
            "email": f"{token}@gmail.com",
            "email_verified": True,
            "exp": 4_102_444_800,
        }

    monkeypatch.setattr(user_auth, "GOOGLE_CLIENT_ID", "client-123")
    monkeypatch.setattr(user_auth, "ALLOWED_EMAILS", set())
    monkeypatch.setattr(user_auth, "ALLOWED_DOMAINS", set())
    monkeypatch.setattr(user_auth, "_verify", verify)
    monkeypatch.setattr(user_auth, "_checked", {})
    store = catch_log.MemoryStore()
    monkeypatch.setattr(catch_log, "_store", store)
    return store


def as_(who):
    return {"Authorization": f"Bearer {who}"}


def test_an_empty_log():
    assert client.get("/log", headers=as_("ann")).json() == {"entries": []}


def test_add_list_edit_and_delete():
    assert client.put("/log/a1", json=entry(), headers=as_("ann")).status_code == 200
    client.put("/log/a2", json=entry("a2", species="Pinfish", savedAt="2026-11-09T10:00:00Z"), headers=as_("ann"))
    entries = client.get("/log", headers=as_("ann")).json()["entries"]
    assert [e["id"] for e in entries] == ["a2", "a1"]  # newest first
    assert entries[1] == {**entry(), "latitude": None, "longitude": None, "spotSource": None}  # no spot

    changed = client.patch("/log/a1", json={"note": "24 inches, released"}, headers=as_("ann"))
    assert changed.status_code == 200 and changed.json()["note"] == "24 inches, released"
    assert changed.json()["species"] == "Red drum"  # the rest kept

    assert client.delete("/log/a2", headers=as_("ann")).json() == {"deleted": 1}
    assert [e["id"] for e in client.get("/log", headers=as_("ann")).json()["entries"]] == ["a1"]


def test_a_retried_save_replaces_rather_than_duplicates():
    client.put("/log/a1", json=entry(), headers=as_("ann"))
    client.put("/log/a1", json=entry(note="again"), headers=as_("ann"))
    entries = client.get("/log", headers=as_("ann")).json()["entries"]
    assert len(entries) == 1 and entries[0]["note"] == "again"


def test_each_account_sees_only_its_own_catches():
    client.put("/log/a1", json=entry(), headers=as_("ann"))
    assert client.get("/log", headers=as_("bob")).json() == {"entries": []}
    assert client.patch("/log/a1", json={"note": "mine now"}, headers=as_("bob")).status_code == 404
    assert client.delete("/log/a1", headers=as_("bob")).status_code == 404
    assert client.get("/log", headers=as_("ann")).json()["entries"][0]["note"] == ""


def test_the_account_comes_from_the_token_not_the_request(accounts):
    client.put("/log/a1", json={**entry(), "owner": "id-bob"}, headers=as_("ann"))
    assert accounts.list("id-bob") == []
    assert len(accounts.list("id-ann")) == 1


def test_the_log_needs_a_signed_in_angler():
    for method, path in [
        ("get", "/log"),
        ("put", "/log/a1"),
        ("patch", "/log/a1"),
        ("delete", "/log/a1"),
        ("delete", "/log"),
        ("post", "/log/import"),
    ]:
        assert getattr(client, method)(path).status_code == 401, path


def test_with_sign_in_off_it_says_to_sign_in(monkeypatch):
    monkeypatch.setattr(user_auth, "GOOGLE_CLIENT_ID", "")
    response = client.get("/log")
    assert response.status_code == 400 and "Sign in" in response.json()["detail"]


def test_bad_entries_are_refused():
    assert client.put("/log/a1", json=entry("a2"), headers=as_("ann")).status_code == 400  # id mismatch
    assert client.put("/log/a1", json=entry(species=""), headers=as_("ann")).status_code == 422
    assert client.put("/log/a1", json=entry(date="Nov 8"), headers=as_("ann")).status_code == 422
    assert client.put("/log/a1", json=entry(photo="https://evil.example/x.jpg"), headers=as_("ann")).status_code == 422
    assert (
        client.put(
            "/log/a1", json=entry(photo="data:image/jpeg;base64," + "A" * 400_000), headers=as_("ann")
        ).status_code
        == 422
    )
    assert client.put("/log/a1", json=entry(note="x" * 501), headers=as_("ann")).status_code == 422
    assert client.put("/log/bad%20id", json=entry("bad id"), headers=as_("ann")).status_code == 422


def test_an_edit_cant_break_an_entry():
    client.put("/log/a1", json=entry(), headers=as_("ann"))
    assert client.patch("/log/a1", json={"species": None}, headers=as_("ann")).status_code == 422
    assert client.patch("/log/zz", json={"note": "x"}, headers=as_("ann")).status_code == 404
    removed = client.patch(
        "/log/a1", json={"photo": None, "place": None, "jurisdiction": None}, headers=as_("ann")
    ).json()
    assert removed["photo"] is None and removed["place"] is None


def test_a_catch_keeps_its_spot_for_the_map():
    spot = {"latitude": 27.950123456, "longitude": -82.457891234, "spotSource": "photo"}
    saved = client.put("/log/a1", json=entry(**spot), headers=as_("ann")).json()
    # Kept to ~10 m, as location-service rounds: a fishing spot, no finer
    assert (saved["latitude"], saved["longitude"], saved["spotSource"]) == (27.9501, -82.4579, "photo")

    # The angler moves the pin: the spot, and the waters it's in now
    moved = client.patch(
        "/log/a1",
        json={"latitude": 28.1, "longitude": -83.2, "spotSource": "pin", "jurisdiction": "Federal - Gulf"},
        headers=as_("ann"),
    ).json()
    assert (moved["latitude"], moved["longitude"], moved["spotSource"]) == (28.1, -83.2, "pin")
    assert moved["jurisdiction"] == "Federal - Gulf" and moved["species"] == "Red drum"

    # Removing the pin clears all three
    removed = client.patch(
        "/log/a1", json={"latitude": None, "longitude": None, "spotSource": None}, headers=as_("ann")
    ).json()
    assert (removed["latitude"], removed["longitude"], removed["spotSource"]) == (None, None, None)


def test_a_bad_spot_is_refused():
    client.put("/log/a1", json=entry(), headers=as_("ann"))
    for bad in (
        {"latitude": 91, "longitude": 0},
        {"latitude": 0, "longitude": -181},
        {"latitude": 27.9},  # half a spot
        {"latitude": 27.9, "longitude": -82.4, "spotSource": "satellite"},
    ):
        assert client.put("/log/a2", json=entry("a2", **bad), headers=as_("ann")).status_code == 422, bad
    # An edit that would leave half a spot
    client.put("/log/a1", json=entry(latitude=27.9, longitude=-82.4, spotSource="pin"), headers=as_("ann"))
    assert client.patch("/log/a1", json={"longitude": None}, headers=as_("ann")).status_code == 422
    # A source without a spot is dropped, not kept
    saved = client.put("/log/a3", json=entry("a3", spotSource="pin"), headers=as_("ann")).json()
    assert saved["spotSource"] is None


def test_delete_the_whole_log():
    for i in range(3):
        client.put(f"/log/a{i}", json=entry(f"a{i}"), headers=as_("ann"))
    client.put("/log/b1", json=entry("b1"), headers=as_("bob"))
    assert client.delete("/log", headers=as_("ann")).json() == {"deleted": 3}
    assert client.get("/log", headers=as_("ann")).json() == {"entries": []}
    assert len(client.get("/log", headers=as_("bob")).json()["entries"]) == 1


def test_import_adds_only_what_isnt_there_yet():
    client.put("/log/a1", json=entry(note="already here"), headers=as_("ann"))
    body = {"entries": [entry("a1", note="from the browser"), entry("a2"), entry("a3")]}
    assert client.post("/log/import", json=body, headers=as_("ann")).json() == {"imported": 2}
    assert client.post("/log/import", json=body, headers=as_("ann")).json() == {"imported": 0}  # twice: nothing new
    notes = {e["id"]: e["note"] for e in client.get("/log", headers=as_("ann")).json()["entries"]}
    assert notes == {"a1": "already here", "a2": "", "a3": ""}


def test_a_full_log(monkeypatch):
    monkeypatch.setattr(catch_log, "MAX_ENTRIES", 2)
    client.put("/log/a1", json=entry("a1"), headers=as_("ann"))
    client.put("/log/a2", json=entry("a2"), headers=as_("ann"))
    response = client.put("/log/a3", json=entry("a3"), headers=as_("ann"))
    assert response.status_code == 409 and "full" in response.json()["detail"]
    assert (
        client.put("/log/a2", json=entry("a2", note="edit"), headers=as_("ann")).status_code == 200
    )  # replacing is fine
    assert client.post("/log/import", json={"entries": [entry("a3")]}, headers=as_("ann")).json() == {"imported": 0}


def test_an_unavailable_store_is_a_503(monkeypatch):
    class Broken:
        def list(self, user_id):
            raise RuntimeError("Firestore is down")

    monkeypatch.setattr(catch_log, "_store", Broken())
    response = client.get("/log", headers=as_("ann"))
    assert response.status_code == 503 and "isn't available" in response.json()["detail"]
