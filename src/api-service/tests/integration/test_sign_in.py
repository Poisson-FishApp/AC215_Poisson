"""Sign-in (api/user_auth.py): off by default; on, every endpoint but /health needs
a valid Google ID token from an allowed account. Google's signature check is stubbed."""

import httpx
import pytest
from api import user_auth
from api.main import app
from fastapi.testclient import TestClient

client = TestClient(app)

CLAIMS = {
    "iss": "https://accounts.google.com",
    "aud": "client-123.apps.googleusercontent.com",
    "sub": "1234567890",
    "email": "angler@g.harvard.edu",
    "email_verified": True,
    "name": "An Angler",
    "picture": "https://example.com/a.png",
    "exp": 4_102_444_800,  # 2100
}


@pytest.fixture
def sign_in_on(monkeypatch):
    """Sign-in on, with a fake verifier: "good" is a valid token, anything else is refused."""
    checks = []

    def verify(token):
        checks.append(token)
        if token == "good":
            return dict(CLAIMS)
        if token == "unverified":
            return {**CLAIMS, "email_verified": False}
        if token == "outsider":
            return {**CLAIMS, "email": "someone@gmail.com"}
        if token == "wrong-issuer":
            return {**CLAIMS, "iss": "evil.example"}
        raise ValueError("Token expired")

    monkeypatch.setattr(user_auth, "GOOGLE_CLIENT_ID", "client-123.apps.googleusercontent.com")
    monkeypatch.setattr(user_auth, "SIGN_IN_REQUIRED", True)  # these tests: the wall; optional ones below
    monkeypatch.setattr(user_auth, "ALLOWED_EMAILS", set())
    monkeypatch.setattr(user_auth, "ALLOWED_DOMAINS", set())
    monkeypatch.setattr(user_auth, "_verify", verify)
    monkeypatch.setattr(user_auth, "_checked", {})
    return checks


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


# -- off (the default) ------------------------------------


def test_off_by_default_everything_is_open(monkeypatch):
    monkeypatch.setattr(user_auth, "GOOGLE_CLIENT_ID", "")
    assert client.get("/me").json() == {"signed_in": False}
    assert client.get("/jurisdictions").status_code != 401


# -- on ---------------------------------------------------


def test_health_stays_public(sign_in_on):
    assert client.get("/health").status_code == 200


@pytest.mark.parametrize(
    "method, path",
    [
        ("get", "/me"),
        ("get", "/jurisdictions"),
        ("get", "/species"),
        ("post", "/locate"),
        ("post", "/locate/photo"),
        ("post", "/detect"),
        ("post", "/predict"),
        ("post", "/chat"),
        ("post", "/feedback"),
    ],
)
def test_every_other_endpoint_needs_a_token(sign_in_on, method, path):
    response = getattr(client, method)(path)
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_a_valid_token_signs_the_angler_in(sign_in_on):
    body = client.get("/me", headers=bearer("good")).json()
    assert body == {
        "signed_in": True,
        "id": "1234567890",
        "email": "angler@g.harvard.edu",
        "name": "An Angler",
        "picture": "https://example.com/a.png",
    }


def test_a_signed_in_request_reaches_the_service(sign_in_on, monkeypatch):
    async def fake_get(self, url, **kwargs):
        return httpx.Response(
            200,
            json={"states": ["Florida"], "federal": [], "outside": "Outside US waters"},
            request=httpx.Request("GET", url),
        )

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)
    response = client.get("/jurisdictions", headers=bearer("good"))
    assert response.status_code == 200 and response.json()["states"] == ["Florida"]


@pytest.mark.parametrize("header", ["good", "Basic good", "Bearer ", "Bearer"])
def test_a_malformed_header_is_a_401(sign_in_on, header):
    assert client.get("/me", headers={"Authorization": header}).status_code == 401


@pytest.mark.parametrize("token", ["expired", "wrong-issuer"])
def test_an_invalid_token_is_a_401(sign_in_on, token):
    response = client.get("/me", headers=bearer(token))
    assert response.status_code == 401 and response.json()["detail"] == "Please sign in again"


def test_an_unverified_email_is_a_403(sign_in_on):
    assert client.get("/me", headers=bearer("unverified")).status_code == 403


def test_only_allowed_accounts_get_in(sign_in_on, monkeypatch):
    monkeypatch.setattr(user_auth, "ALLOWED_DOMAINS", {"g.harvard.edu"})
    assert client.get("/me", headers=bearer("good")).status_code == 200
    response = client.get("/me", headers=bearer("outsider"))
    assert response.status_code == 403 and "isn't allowed" in response.json()["detail"]


def test_a_named_email_is_allowed_outside_the_domains(sign_in_on, monkeypatch):
    monkeypatch.setattr(user_auth, "ALLOWED_DOMAINS", {"g.harvard.edu"})
    monkeypatch.setattr(user_auth, "ALLOWED_EMAILS", {"someone@gmail.com"})
    assert client.get("/me", headers=bearer("outsider")).status_code == 200


def test_a_checked_token_isnt_verified_again(sign_in_on):
    for _ in range(3):
        assert client.get("/me", headers=bearer("good")).status_code == 200
    assert sign_in_on == ["good"]


def test_a_refused_token_is_never_cached(sign_in_on, monkeypatch):
    monkeypatch.setattr(user_auth, "ALLOWED_DOMAINS", {"g.harvard.edu"})
    client.get("/me", headers=bearer("outsider"))
    client.get("/me", headers=bearer("outsider"))
    assert sign_in_on == ["outsider", "outsider"]


def test_a_token_without_an_account_id_is_a_401(sign_in_on, monkeypatch):
    monkeypatch.setattr(user_auth, "_verify", lambda token: {k: v for k, v in CLAIMS.items() if k != "sub"})
    assert client.get("/me", headers=bearer("good")).status_code == 401


# -- optional (the default) ------------------------------


@pytest.fixture
def optional(sign_in_on, monkeypatch):
    monkeypatch.setattr(user_auth, "SIGN_IN_REQUIRED", False)
    return sign_in_on


def test_optional_lets_an_anonymous_angler_in(optional, monkeypatch):
    async def fake_get(self, url, **kwargs):
        return httpx.Response(
            200, json={"states": [], "federal": [], "outside": "Outside US waters"}, request=httpx.Request("GET", url)
        )

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)
    assert client.get("/jurisdictions").status_code == 200
    assert client.get("/me").json() == {"signed_in": False}
    assert optional == []  # nothing to verify without a token


def test_optional_still_refuses_a_bad_or_expired_token(optional):
    assert client.get("/me", headers=bearer("expired")).status_code == 401
    assert client.get("/me", headers={"Authorization": "Basic good"}).status_code == 401


def test_optional_still_signs_in_with_a_good_token(optional):
    assert client.get("/me", headers=bearer("good")).json()["signed_in"] is True


def test_optional_keeps_the_log_for_signed_in_anglers(optional):
    for method, path in [
        ("get", "/log"),
        ("put", "/log/a1"),
        ("patch", "/log/a1"),
        ("delete", "/log"),
        ("post", "/log/import"),
    ]:
        response = getattr(client, method)(path)
        assert response.status_code == 401 and "Sign in" in response.json()["detail"], path
