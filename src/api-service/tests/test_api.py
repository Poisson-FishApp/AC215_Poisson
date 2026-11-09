"""Check the endpoints return the shapes the frontend (src/frontend/api.js) expects."""
import httpx
from fastapi.testclient import TestClient

from api.main import app

client = TestClient(app)


def test_health():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_predict_returns_species_and_confidence(monkeypatch):
    # /predict forwards the photo to cnn-deploy; stand in for it so the test
    # needs no running model server
    class FakeCnnResponse:
        status_code = 200

        @staticmethod
        def json():
            return {"species": "mahi_mahi", "confidence": 0.91,
                    "top_k": [{"species": "mahi_mahi", "confidence": 0.91}],
                    "model": "experiment_test/MobileNetV2_finetuning"}

    async def fake_post(self, url, **kwargs):
        return FakeCnnResponse()

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    response = client.post("/predict", files={"file": ("fish.jpg", b"fake image bytes", "image/jpeg")})
    assert response.status_code == 200
    body = response.json()
    assert body["species"] == "mahi_mahi"
    assert 0 <= body["confidence"] <= 1
    # extra cnn-deploy fields (top_k, model) are filtered out by the response model
    assert set(body) == {"species", "confidence"}


def test_predict_503_when_cnn_deploy_is_down(monkeypatch):
    async def fake_post(self, url, **kwargs):
        raise httpx.ConnectError("cnn-deploy is down")

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    response = client.post("/predict", files={"file": ("fish.jpg", b"fake image bytes", "image/jpeg")})
    assert response.status_code == 503


def test_predict_rejects_non_images():
    response = client.post("/predict", files={"file": ("notes.txt", b"hello", "text/plain")})
    assert response.status_code == 400


def test_chat_first_answer_after_photo():
    response = client.post("/chat", json={"message": None, "species": "Largemouth bass", "history": []})
    assert response.status_code == 200
    body = response.json()
    assert "Largemouth bass" in body["answer"]
    assert set(body["sources"][0]) == {"state", "title", "section", "link"}


def test_chat_question_with_history():
    history = [{"role": "bot", "text": "Hi!"}, {"role": "user", "text": "Hello"}]
    response = client.post("/chat", json={"message": "What is the bag limit?", "species": None, "history": history})
    assert response.status_code == 200
    assert "What is the bag limit?" in response.json()["answer"]


def test_chat_needs_message_or_species():
    response = client.post("/chat", json={"message": None, "species": None, "history": []})
    assert response.status_code == 400


def test_chat_first_answer_with_location():
    location = {"jurisdiction": "Federal - Gulf", "kind": "federal", "nearest_state": "Florida",
                "catch_date": "2026-11-08"}
    response = client.post("/chat", json={"message": None, "species": "Mahi mahi", "history": [],
                                          "location": location})
    assert response.status_code == 200
    answer = response.json()["answer"]
    assert "federal waters (Gulf), off Florida on 2026-11-08" in answer
    assert "Which state are you fishing in?" not in answer


def test_chat_outside_us_waters():
    response = client.post("/chat", json={"message": None, "species": "Cod", "history": [],
                                          "location": {"jurisdiction": "none", "kind": "none"}})
    assert "don't apply outside US waters" in response.json()["answer"]


def test_chat_rejects_unknown_location_kind():
    response = client.post("/chat", json={"message": "Hi", "location": {"jurisdiction": "Mars", "kind": "planet"}})
    assert response.status_code == 422


# /locate*: forwarded to location-service; stand in for it so the tests need no running service
class FakeLocationResponse:
    def __init__(self, status_code, body):
        self.status_code, self._body = status_code, body

    def json(self):
        return self._body


LOCATION = {"found": True, "jurisdiction": "Florida", "kind": "state", "nearest_state": "Florida",
            "label": "Florida", "latitude": 27.95, "longitude": -82.46, "accuracy_m": 50.0, "alternatives": [],
            "catch_date": "2026-11-08", "date_source": "photo", "photo_taken_at": "2026-11-08T07:15:00",
            "photo_age_days": 1, "source": "photo", "needs_confirmation": False, "release": "release_test"}


def test_locate_photo_passes_location_through(monkeypatch):
    sent = {}

    async def fake_post(self, url, **kwargs):
        sent.update(url=url, **kwargs)
        return FakeLocationResponse(200, LOCATION)

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    response = client.post("/locate/photo", files={"file": ("fish.jpg", b"fake image bytes", "image/jpeg")},
                           data={"client_date": "2026-11-09"})
    assert response.status_code == 200
    assert response.json() == LOCATION
    assert sent["url"].endswith("/locate/photo") and sent["data"] == {"client_date": "2026-11-09"}


def test_locate_forwards_json_and_errors(monkeypatch):
    async def fake_post(self, url, **kwargs):
        if kwargs["json"].get("jurisdiction") == "Atlantis":
            return FakeLocationResponse(400, {"detail": "Unknown jurisdiction 'Atlantis'"})
        return FakeLocationResponse(200, {**LOCATION, "source": "device", "needs_confirmation": True})

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    ok = client.post("/locate", json={"latitude": 27.95, "longitude": -82.46, "accuracy_m": 20})
    assert ok.status_code == 200 and ok.json()["needs_confirmation"] is True
    bad = client.post("/locate", json={"jurisdiction": "Atlantis"})
    assert bad.status_code == 400 and "Atlantis" in bad.json()["detail"]


def test_jurisdictions(monkeypatch):
    choices = {"states": ["Alabama"], "federal": ["Federal - Gulf"], "outside": "Outside US waters"}

    async def fake_get(self, url, **kwargs):
        return FakeLocationResponse(200, choices)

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
    response = client.options("/chat", headers={
        "Origin": "http://localhost:8080",
        "Access-Control-Request-Method": "POST",
    })
    assert response.headers["access-control-allow-origin"] == "http://localhost:8080"
