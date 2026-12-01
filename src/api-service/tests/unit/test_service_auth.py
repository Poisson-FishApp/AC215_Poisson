"""service_auth: ID tokens for private Cloud Run services (https://), none in docker compose (http://)."""

import pytest
from api import service_auth


@pytest.fixture(autouse=True)
def no_cached_tokens():
    service_auth._tokens.clear()
    yield
    service_auth._tokens.clear()


def test_no_token_for_compose_services(monkeypatch):
    monkeypatch.setattr(service_auth, "_fetch_id_token", lambda audience: pytest.fail("fetched a token"))
    assert service_auth.auth_headers("http://rag-service:8005/chat") == {}


def test_token_for_the_service_base_url_reused(monkeypatch):
    fetched = []
    monkeypatch.setattr(service_auth, "_fetch_id_token", lambda audience: fetched.append(audience) or "tok")
    url = "https://rag-service-abc-uc.a.run.app"
    assert service_auth.auth_headers(f"{url}/chat") == {"Authorization": "Bearer tok"}
    assert service_auth.auth_headers(f"{url}/health") == {"Authorization": "Bearer tok"}
    assert fetched == [url]  # one token per service, audience without the path


def test_expired_token_is_refetched(monkeypatch):
    tokens = iter(["old", "new"])
    monkeypatch.setattr(service_auth, "_fetch_id_token", lambda audience: next(tokens))
    service_auth.auth_headers("https://svc.a.run.app")
    audience = "https://svc.a.run.app"
    service_auth._tokens[audience] = ("old", 0)  # fetched long ago
    assert service_auth.auth_headers("https://svc.a.run.app") == {"Authorization": "Bearer new"}
