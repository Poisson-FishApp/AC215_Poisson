"""/chat sends an ID token to a private Cloud Run rag-service, and answers 503 when it can't get one."""

import httpx
import pytest
from api import main, service_auth
from fastapi.testclient import TestClient

client = TestClient(main.app)


@pytest.fixture(autouse=True)
def no_cached_tokens():
    service_auth._tokens.clear()
    yield
    service_auth._tokens.clear()


def test_chat_sends_the_token_to_a_cloud_run_rag_service(monkeypatch):
    sent = {}

    async def fake_post(self, url, **kwargs):
        sent.update(url=url, **kwargs)
        return httpx.Response(200, json={"answer": "Yes [1].", "sources": []})

    monkeypatch.setattr(main, "RAG_SERVICE_URL", "https://rag-service-abc-uc.a.run.app")
    monkeypatch.setattr(service_auth, "_fetch_id_token", lambda audience: "tok")
    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    assert client.post("/chat", json={"message": "Bag limit?"}).status_code == 200
    assert sent["headers"] == {"Authorization": "Bearer tok"}


def test_chat_503_without_a_token(monkeypatch):
    def no_credentials(audience):
        raise RuntimeError("no credentials")

    monkeypatch.setattr(main, "RAG_SERVICE_URL", "https://rag-service-abc-uc.a.run.app")
    monkeypatch.setattr(service_auth, "_fetch_id_token", no_credentials)
    assert client.post("/chat", json={"message": "Bag limit?"}).status_code == 503
