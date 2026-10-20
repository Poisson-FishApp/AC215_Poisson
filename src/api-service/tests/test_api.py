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


def test_cors_allows_frontend():
    response = client.options("/chat", headers={
        "Origin": "http://localhost:8080",
        "Access-Control-Request-Method": "POST",
    })
    assert response.headers["access-control-allow-origin"] == "http://localhost:8080"
