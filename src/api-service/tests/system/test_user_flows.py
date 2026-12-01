"""System tests: the app's user flows, as the web app (src/frontend/src/api.js) drives them, over real HTTP
against running containers: frontend, api-service and location-service are the real ones; the model
services are stand-ins (stub_services.py). See tests/system/README.md to run them.

API_URL and FRONTEND_URL say where the app is (default: the local ports, http://localhost:9000 and :8080).
Skipped when the API isn't reachable, so `pytest` alone runs only the unit and integration tests.
"""

import os
from pathlib import Path

import httpx
import pytest

API_URL = os.environ.get("API_URL", "http://localhost:9000").rstrip("/")
FRONTEND_URL = os.environ.get("FRONTEND_URL", "http://localhost:8080").rstrip("/")
FIXTURES = Path(__file__).parent / "fixtures"
FRONTEND_ORIGIN = "http://localhost:8080"  # the page's origin, as a browser sends it


def _reachable(url):
    try:
        return httpx.get(f"{url}/health", timeout=3).status_code == 200
    except httpx.HTTPError:
        return False


pytestmark = [
    pytest.mark.system,
    pytest.mark.skipif(not _reachable(API_URL), reason=f"the app isn't running at {API_URL}"),
]


@pytest.fixture(scope="module")
def api():
    with httpx.Client(base_url=API_URL, timeout=30, headers={"Origin": FRONTEND_ORIGIN}) as client:
        yield client


def upload(name):
    return {"file": (name, (FIXTURES / name).read_bytes(), "image/jpeg")}


# -- the web app is served and knows where the API is ----------------------------
def test_frontend_serves_the_app():
    page = httpx.get(FRONTEND_URL, timeout=10)
    assert page.status_code == 200
    assert '<div id="root">' in page.text and "config.js" in page.text
    config = httpx.get(f"{FRONTEND_URL}/config.js", timeout=10)
    assert config.status_code == 200 and "POISSON_API_URL" in config.text


def test_api_allows_the_frontends_origin(api):
    response = api.options(
        "/chat", headers={"Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type"}
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == FRONTEND_ORIGIN


# -- flow 1: photo -> where it was caught -> crop -> species -> regulations chat ---
def test_photo_flow_from_upload_to_follow_up_question(api):
    # 1. The photo's GPS and date (real location-service, real boundaries)
    where = api.post("/locate/photo", files=upload("fish_off_tampa.jpg"), data={"client_date": "2026-11-09"})
    assert where.status_code == 200, where.text
    place = where.json()
    assert place["found"] and place["jurisdiction"] == "Florida" and place["kind"] == "state"
    assert place["catch_date"] == "2026-11-08" and place["needs_confirmation"] is False

    # 2. The angler confirms it (the web app sends the point back with the photo's date)
    confirmed = api.post(
        "/locate",
        json={
            "latitude": place["latitude"],
            "longitude": place["longitude"],
            "photo_taken_at": place["photo_taken_at"],
        },
    )
    assert confirmed.status_code == 200 and confirmed.json()["jurisdiction"] == "Florida"

    # 3. The auto-crop preview
    detection = api.post("/detect", files=upload("fish_off_tampa.jpg"))
    assert detection.status_code == 200, detection.text
    assert detection.json()["enabled"] and detection.json()["found"] and len(detection.json()["box"]) == 4

    # 4. The species, weighed by the jurisdiction
    prediction = api.post(
        "/predict", params={"crop": "false"}, files=upload("fish_off_tampa.jpg"), data={"jurisdiction": "Florida"}
    )
    assert prediction.status_code == 200, prediction.text
    fish = prediction.json()
    assert fish["species"] == "dolphin" and fish["confirmed"] and fish["rag_keys"] == ["dolphin"]
    assert fish["tier"] == "home"  # the stand-in answers "home" only when the API passed the jurisdiction on

    # 5. The chat's first answer: no question yet, just the species and where it was caught
    location = {"jurisdiction": place["jurisdiction"], "kind": place["kind"], "catch_date": place["catch_date"]}
    first = api.post(
        "/chat",
        json={"message": None, "species": fish["common_name"], "rag_keys": fish["rag_keys"], "location": location},
    )
    assert first.status_code == 200, first.text
    reply = first.json()
    assert "the rules for dolphin in Florida" in reply["answer"] and "keys: dolphin" in reply["answer"]
    assert reply["sources"][0]["title"] == "Stub regulations"

    # 6. A follow-up question with the conversation so far
    history = [{"role": "bot", "text": reply["answer"]}]
    follow_up = api.post(
        "/chat",
        json={
            "message": "What's the bag limit?",
            "species": fish["common_name"],
            "rag_keys": fish["rag_keys"],
            "location": location,
            "history": history,
        },
    )
    assert follow_up.status_code == 200, follow_up.text
    assert "What's the bag limit? in Florida" in follow_up.json()["answer"]
    assert "history: 1 turns" in follow_up.json()["answer"]


# -- flow 2: no GPS in the photo -> choose the place from the list -> ask --------
def test_photo_without_gps_then_manual_choice(api):
    where = api.post("/locate/photo", files=upload("fish_no_gps.jpg"), data={"client_date": "2026-11-09"})
    assert where.status_code == 200, where.text
    assert where.json()["found"] is False and where.json()["catch_date"] == "2026-10-01"  # kept the photo's date

    choices = api.get("/jurisdictions").json()
    assert "Maine" in choices["states"] and "Federal - Gulf" in choices["federal"]

    chosen = api.post("/locate", json={"jurisdiction": "Federal - Gulf", "nearest_state": "Florida"})
    assert chosen.status_code == 200, chosen.text
    place = chosen.json()
    assert place["kind"] == "federal" and place["nearest_state"] == "Florida"

    answer = api.post(
        "/chat",
        json={
            "message": "Can I keep red snapper?",
            "location": {"jurisdiction": place["jurisdiction"], "kind": "federal", "nearest_state": "Florida"},
        },
    )
    assert answer.status_code == 200 and "in Federal - Gulf" in answer.json()["answer"]


# -- what the angler sees when something is wrong --------------------------------
def test_bad_input_is_refused_before_reaching_the_models(api):
    not_an_image = {"file": ("notes.txt", b"hello", "text/plain")}
    assert api.post("/predict", files=not_an_image).status_code == 400
    assert api.post("/locate/photo", files=not_an_image).status_code == 400
    assert api.post("/locate", json={"jurisdiction": "Atlantis"}).status_code == 400
    assert api.post("/chat", json={"message": None}).status_code == 400
    assert api.post("/chat", json={"message": "x" * 5000}).status_code == 422
