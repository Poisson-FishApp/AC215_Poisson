"""Check the endpoints return the shapes the frontend (src/frontend/src/api.js) expects."""

import httpx
from api import main
from api.main import app
from fastapi.testclient import TestClient

client = TestClient(app)


def test_health():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


ZERO_SHOT = {
    "species": "dolphin",
    "common_name": "dolphin",
    "scientific_name": "Coryphaena hippurus",
    "confidence": 0.82,
    "tier": "home",
    "confirmed": True,
    "rag_keys": ["dolphin"],
    "state": "Florida",
    "top_k": [
        {
            "species": "dolphin",
            "common_name": "dolphin",
            "scientific_name": "Coryphaena hippurus",
            "confidence": 0.82,
            "tier": "home",
        },
        {
            "species": "cero",
            "common_name": "cero",
            "scientific_name": "Scomberomorus regalis",
            "confidence": 0.07,
            "tier": "home",
        },
    ],
    "model": "release_test/bioclip-2@2957b32",
}


class FakeResponse:
    def __init__(self, status_code, body):
        self.status_code, self._body = status_code, body

    def json(self):
        return self._body


def test_predict_zero_shot_sends_the_jurisdiction(monkeypatch):
    sent = {}

    async def fake_post(self, url, **kwargs):
        sent.update(url=url, **kwargs)
        return FakeResponse(200, ZERO_SHOT)

    monkeypatch.setattr(main, "CLASSIFIER", "zero-shot")
    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    response = client.post(
        "/predict",
        files={"file": ("fish.jpg", b"fake image bytes", "image/jpeg")},
        data={"jurisdiction": "Federal - Gulf"},
    )
    assert response.status_code == 200
    body = response.json()
    assert sent["url"].endswith(":8002/predict") and sent["params"] == {"state": "Federal - Gulf"}
    assert (body["species"], body["confirmed"], body["rag_keys"]) == ("dolphin", True, ["dolphin"])
    assert body["top_k"][1]["common_name"] == "cero"


def test_predict_zero_shot_without_location(monkeypatch):
    sent = {}

    async def fake_post(self, url, **kwargs):
        sent.update(**kwargs)
        return FakeResponse(200, {**ZERO_SHOT, "confirmed": False, "tier": None})

    monkeypatch.setattr(main, "CLASSIFIER", "zero-shot")
    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    for data in ({}, {"jurisdiction": "none"}):  # unknown, or outside US waters: no location prior
        response = client.post("/predict", files={"file": ("fish.jpg", b"x", "image/jpeg")}, data=data)
        assert response.status_code == 200 and sent["params"] == {}
        assert response.json()["confirmed"] is False


def test_predict_zero_shot_unknown_jurisdiction(monkeypatch):
    async def fake_post(self, url, **kwargs):
        return FakeResponse(400, {"detail": "Unknown state 'Atlantis'"})

    monkeypatch.setattr(main, "CLASSIFIER", "zero-shot")
    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    response = client.post(
        "/predict", files={"file": ("fish.jpg", b"x", "image/jpeg")}, data={"jurisdiction": "Atlantis"}
    )
    assert response.status_code == 400 and "Atlantis" in response.json()["detail"]


def test_predict_returns_species_and_confidence(monkeypatch):
    # With CLASSIFIER=cnn, /predict forwards the photo to cnn-deploy; stand in for it so the test
    # needs no running model server
    monkeypatch.setattr(main, "CLASSIFIER", "cnn")

    class FakeCnnResponse:
        status_code = 200

        @staticmethod
        def json():
            return {
                "species": "mahi_mahi",
                "confidence": 0.91,
                "top_k": [{"species": "mahi_mahi", "confidence": 0.91}],
                "model": "experiment_test/MobileNetV2_finetuning",
            }

    async def fake_post(self, url, **kwargs):
        return FakeCnnResponse()

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    response = client.post(
        "/predict", files={"file": ("fish.jpg", b"fake image bytes", "image/jpeg")}, data={"jurisdiction": "Florida"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["species"] == "mahi_mahi"
    assert 0 <= body["confidence"] <= 1
    # extra cnn-deploy fields (top_k, model) are filtered out, and zero-shot's are left out
    assert set(body) == {"species", "confidence"}


def test_predict_503_when_the_identifier_is_down(monkeypatch):
    async def fake_post(self, url, **kwargs):
        raise httpx.ConnectError("the identifier is down")

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    for classifier in ("zero-shot", "cnn"):
        monkeypatch.setattr(main, "CLASSIFIER", classifier)
        response = client.post("/predict", files={"file": ("fish.jpg", b"fake image bytes", "image/jpeg")})
        assert response.status_code == 503


def test_predict_rejects_non_images():
    response = client.post("/predict", files={"file": ("notes.txt", b"hello", "text/plain")})
    assert response.status_code == 400


# /chat: forwarded to rag-service; stand in for it so the tests need no ChromaDB or Gemini
RAG_ANSWER = {
    "answer": "Mahi-mahi must be at least 20 inches [1]; the bag limit is 10 [2].",
    "sources": [
        {
            "state": "Federal",
            "title": "50 CFR Part 622",
            "section": "622.37 Size limits",
            "link": "https://www.ecfr.gov/current/title-50/section-622.37",
        },
        {"state": "Florida", "title": "Saltwater regulations", "section": "Dolphin", "link": ""},
    ],
}


def fake_rag(sent, status=200, body=RAG_ANSWER):
    async def fake_post(self, url, **kwargs):
        sent.update(url=url, **kwargs)
        return FakeResponse(status, body)

    return fake_post


def test_chat_first_answer_after_photo_forwards_everything(monkeypatch):
    sent = {}
    monkeypatch.setattr(httpx.AsyncClient, "post", fake_rag(sent))
    location = {
        "jurisdiction": "Federal - Gulf",
        "kind": "federal",
        "nearest_state": "Florida",
        "catch_date": "2026-11-08",
    }
    response = client.post(
        "/chat",
        json={"message": None, "species": "dolphin", "rag_keys": ["dolphin"], "history": [], "location": location},
    )
    assert response.status_code == 200
    assert response.json() == RAG_ANSWER
    assert sent["url"].endswith(":8005/chat")
    assert sent["json"] == {
        "question": None,
        "species": "dolphin",
        "rag_keys": ["dolphin"],
        "location": location,
        "history": [],
    }


def test_chat_question_with_history(monkeypatch):
    sent = {}
    monkeypatch.setattr(httpx.AsyncClient, "post", fake_rag(sent))
    history = [{"role": "bot", "text": "Hi!"}, {"role": "user", "text": "Hello"}]
    response = client.post("/chat", json={"message": "What is the bag limit?", "species": None, "history": history})
    assert response.status_code == 200
    assert set(response.json()["sources"][0]) == {"state", "title", "section", "link"}
    assert sent["json"]["question"] == "What is the bag limit?"
    assert sent["json"]["history"] == history and sent["json"]["location"] is None


def test_chat_needs_message_or_species():
    response = client.post("/chat", json={"message": None, "species": None, "history": []})
    assert response.status_code == 400


def test_chat_503_when_rag_service_is_down(monkeypatch):
    async def fake_post(self, url, **kwargs):
        raise httpx.ConnectError("rag-service is down")

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    response = client.post("/chat", json={"message": "Bag limit for red snapper in Texas?"})
    assert response.status_code == 503


def test_chat_passes_on_rag_service_errors(monkeypatch):
    monkeypatch.setattr(httpx.AsyncClient, "post", fake_rag({}, 503, {"detail": "ChromaDB down"}))
    assert client.post("/chat", json={"message": "Hi"}).status_code == 503
    monkeypatch.setattr(httpx.AsyncClient, "post", fake_rag({}, 502, {"detail": "Gemini failed"}))
    assert client.post("/chat", json={"message": "Hi"}).status_code == 502
    monkeypatch.setattr(httpx.AsyncClient, "post", fake_rag({}, 400, {"detail": "Send a question or a species"}))
    assert client.post("/chat", json={"message": "Hi"}).status_code == 400


def test_chat_rejects_unknown_location_kind():
    response = client.post("/chat", json={"message": "Hi", "location": {"jurisdiction": "Mars", "kind": "planet"}})
    assert response.status_code == 422


# /locate*: forwarded to location-service; stand in for it so the tests need no running service
LOCATION = {
    "found": True,
    "jurisdiction": "Florida",
    "kind": "state",
    "nearest_state": "Florida",
    "label": "Florida",
    "latitude": 27.95,
    "longitude": -82.46,
    "accuracy_m": 50.0,
    "alternatives": [],
    "catch_date": "2026-11-08",
    "date_source": "photo",
    "photo_taken_at": "2026-11-08T07:15:00",
    "photo_age_days": 1,
    "source": "photo",
    "needs_confirmation": False,
    "release": "release_test",
}


def test_locate_photo_passes_location_through(monkeypatch):
    sent = {}

    async def fake_post(self, url, **kwargs):
        sent.update(url=url, **kwargs)
        return FakeResponse(200, LOCATION)

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    response = client.post(
        "/locate/photo",
        files={"file": ("fish.jpg", b"fake image bytes", "image/jpeg")},
        data={"client_date": "2026-11-09"},
    )
    assert response.status_code == 200
    assert response.json() == LOCATION
    assert sent["url"].endswith("/locate/photo") and sent["data"] == {"client_date": "2026-11-09"}


def test_locate_forwards_json_and_errors(monkeypatch):
    async def fake_post(self, url, **kwargs):
        if kwargs["json"].get("jurisdiction") == "Atlantis":
            return FakeResponse(400, {"detail": "Unknown jurisdiction 'Atlantis'"})
        return FakeResponse(200, {**LOCATION, "source": "device", "needs_confirmation": True})

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    ok = client.post("/locate", json={"latitude": 27.95, "longitude": -82.46, "accuracy_m": 20})
    assert ok.status_code == 200 and ok.json()["needs_confirmation"] is True
    bad = client.post("/locate", json={"jurisdiction": "Atlantis"})
    assert bad.status_code == 400 and "Atlantis" in bad.json()["detail"]


def test_jurisdictions(monkeypatch):
    choices = {"states": ["Alabama"], "federal": ["Federal - Gulf"], "outside": "Outside US waters"}

    async def fake_get(self, url, **kwargs):
        return FakeResponse(200, choices)

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)
    assert client.get("/jurisdictions").json() == choices


def test_locate_503_when_location_service_is_down(monkeypatch):
    async def fake_post(self, url, **kwargs):
        raise httpx.ConnectError("location-service is down")

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    assert client.post("/locate", json={"jurisdiction": "Florida"}).status_code == 503
    assert client.post("/locate/photo", files={"file": ("fish.jpg", b"x", "image/jpeg")}).status_code == 503


def test_locate_photo_rejects_non_images():
    response = client.post("/locate/photo", files={"file": ("notes.txt", b"hello", "text/plain")})
    assert response.status_code == 400


def test_cors_allows_frontend():
    response = client.options(
        "/chat",
        headers={
            "Origin": "http://localhost:8080",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert response.headers["access-control-allow-origin"] == "http://localhost:8080"


DETECTION = {
    "enabled": True,
    "found": True,
    "width": 1024,
    "height": 768,
    "box": [100, 150, 600, 500],
    "confidence": 0.93,
    "boxes": [{"box": [100, 150, 600, 500], "confidence": 0.93}, {"box": [700, 100, 900, 300], "confidence": 0.41}],
}


def test_detect_forwards_to_the_detector(monkeypatch):
    sent = {}

    async def fake_post(self, url, **kwargs):
        sent.update(url=url, **kwargs)
        return FakeResponse(200, DETECTION)

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    response = client.post("/detect", files={"file": ("fish.jpg", b"fake image bytes", "image/jpeg")})
    assert response.status_code == 200
    assert sent["url"].endswith(":8004/detect")
    assert response.json() == DETECTION


def test_detect_reports_disabled_when_the_detector_is_down(monkeypatch):
    """The crop step is optional: a dead detector-service must not fail the photo flow."""

    async def fake_post(self, url, **kwargs):
        raise httpx.ConnectError("detector-service is down")

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    response = client.post("/detect", files={"file": ("fish.jpg", b"fake image bytes", "image/jpeg")})
    assert response.status_code == 200
    body = response.json()
    assert body["enabled"] is False and body["found"] is False


def test_detect_rejects_non_images():
    response = client.post("/detect", files={"file": ("notes.txt", b"hello", "text/plain")})
    assert response.status_code == 400


def test_detect_passes_every_fish_through(monkeypatch):
    async def fake_post(self, url, **kwargs):
        return FakeResponse(200, DETECTION)

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    body = client.post("/detect", files={"file": ("fish.jpg", b"fake image bytes", "image/jpeg")}).json()
    assert [b["confidence"] for b in body["boxes"]] == [0.93, 0.41]
    assert body["box"] == body["boxes"][0]["box"]


def test_detect_without_boxes_from_an_older_detector(monkeypatch):
    """A detector-service that only answers box / confidence still fits the response shape."""
    older = {key: value for key, value in DETECTION.items() if key != "boxes"}

    async def fake_post(self, url, **kwargs):
        return FakeResponse(200, older)

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    body = client.post("/detect", files={"file": ("fish.jpg", b"fake image bytes", "image/jpeg")}).json()
    assert body["found"] and body["boxes"] == []


SPECIES = {
    "jurisdiction": "Florida",
    "label": "Florida",
    "home": [
        {
            "species": "red_drum",
            "common_name": "red drum",
            "scientific_name": "Sciaenops ocellatus",
            "kind": "fish",
            "regulated": True,
        }
    ],
    "nearby": [],
}


def test_species_forwards_the_jurisdiction(monkeypatch):
    sent = {}

    async def fake_get(self, url, **kwargs):
        sent.update(url=url, **kwargs)
        return FakeResponse(200, SPECIES)

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)
    response = client.get("/species", params={"jurisdiction": "Florida"})
    assert response.status_code == 200 and response.json() == SPECIES
    assert sent["url"].endswith(":8003/species") and sent["params"] == {"jurisdiction": "Florida"}


def test_species_passes_on_an_unknown_jurisdiction(monkeypatch):
    async def fake_get(self, url, **kwargs):
        return FakeResponse(400, {"detail": "Unknown jurisdiction 'Atlantis'"})

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)
    response = client.get("/species", params={"jurisdiction": "Atlantis"})
    assert response.status_code == 400 and "Atlantis" in response.json()["detail"]


def test_species_needs_a_jurisdiction():
    assert client.get("/species").status_code == 422
    assert client.get("/species", params={"jurisdiction": "x" * 101}).status_code == 422


def test_large_responses_are_compressed(monkeypatch):
    big = {**SPECIES, "home": SPECIES["home"] * 200}

    async def fake_get(self, url, **kwargs):
        return FakeResponse(200, big)

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)
    response = client.get("/species", params={"jurisdiction": "Florida"}, headers={"Accept-Encoding": "gzip"})
    assert response.headers["content-encoding"] == "gzip"
    assert len(response.json()["home"]) == 200
