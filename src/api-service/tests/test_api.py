"""Check the endpoints return the shapes the frontend (src/frontend/api.js) expects."""
from fastapi.testclient import TestClient

from api.main import app

client = TestClient(app)


def test_health():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_predict_returns_species_and_confidence():
    response = client.post("/predict", files={"file": ("fish.jpg", b"fake image bytes", "image/jpeg")})
    assert response.status_code == 200
    body = response.json()
    assert isinstance(body["species"], str) and body["species"]
    assert 0 <= body["confidence"] <= 1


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
