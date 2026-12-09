"""location-service over HTTP: the FastAPI app's routes, status codes and response shapes,
with the real LocationService behind them (boundaries from tests/fixtures)."""

import location_service as ls
from helpers import photo


def test_health_counts_the_jurisdictions(client):
    body = client.get("/health").json()
    assert body["jurisdictions"] == 58 and body["species"] == 5  # non_fish left out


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


def test_species_around_a_state(client):
    response = client.get("/species", params={"jurisdiction": "Florida"})
    assert response.status_code == 200
    body = response.json()
    assert body["jurisdiction"] == "Florida" and body["label"] == "Florida"
    assert [s["species"] for s in body["home"]] == ["blue_crab", "red_drum", "pinfish", "procambarus_clarkii"]
    assert [s["species"] for s in body["nearby"]] == ["striped_bass"]
    assert body["home"][0] == {
        "species": "blue_crab",
        "common_name": "blue crab",
        "scientific_name": "Callinectes sapidus",
        "kind": "shellfish",
        "rag_keys": ["blue_crab"],
        "regulated": True,
    }


def test_species_needs_a_known_jurisdiction(client):
    assert client.get("/species", params={"jurisdiction": "Atlantis"}).status_code == 400
    assert client.get("/species").status_code == 422
