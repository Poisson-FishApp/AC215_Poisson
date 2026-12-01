"""location-service over HTTP: the FastAPI app's routes, status codes and response shapes,
with the real LocationService behind them (boundaries from tests/fixtures)."""

import location_service as ls
from helpers import photo


def test_health_counts_the_jurisdictions(client):
    assert client.get("/health").json()["jurisdictions"] == 58


def test_jurisdictions_lists_the_choices(client):
    choices = client.get("/jurisdictions").json()
    assert len(choices["states"]) == 51 and len(choices["federal"]) == 7 and choices["outside"] == ls.OUTSIDE


def test_locate_photo_from_its_gps(client):
    r = client.post(
        "/locate/photo",
        files={"file": ("fish.jpg", photo(27.95, -82.46), "image/jpeg")},
        data={"client_date": "2026-11-09"},
    )
    assert r.status_code == 200
    assert r.json()["jurisdiction"] == "Florida" and r.json()["needs_confirmation"] is False


def test_locate_photo_rejects_empty_and_unreadable_files(client):
    assert client.post("/locate/photo", files={"file": ("empty.jpg", b"", "image/jpeg")}).status_code == 400
    assert client.post("/locate/photo", files={"file": ("x.jpg", b"text", "image/jpeg")}).status_code == 400


def test_locate_from_the_devices_gps(client):
    r = client.post("/locate", json={"latitude": 41.40, "longitude": -67.80, "accuracy_m": 15})
    assert r.status_code == 200 and r.json()["jurisdiction"] == "Federal - New England"


def test_locate_rejects_bad_requests(client):
    assert client.post("/locate", json={"latitude": 95, "longitude": 0}).status_code == 422
    assert client.post("/locate", json={"jurisdiction": "Atlantis"}).status_code == 400
    assert client.post("/locate", json={"jurisdiction": "Maine", "catch_date": "May 1"}).status_code == 400
