"""api/user_auth.py on its own: who is allowed, and that it calls Google's verifier correctly."""

import pytest
from api import user_auth


@pytest.fixture
def lists(monkeypatch):
    def use(emails=(), domains=()):
        monkeypatch.setattr(user_auth, "ALLOWED_EMAILS", set(emails))
        monkeypatch.setattr(user_auth, "ALLOWED_DOMAINS", set(domains))

    return use


def test_no_lists_lets_any_verified_account_in(lists):
    lists()
    assert user_auth.allowed("anyone@gmail.com")


def test_domains_and_emails(lists):
    lists(emails={"tutor@gmail.com"}, domains={"g.harvard.edu", "hsph.harvard.edu"})
    assert user_auth.allowed("a@g.harvard.edu")
    assert user_auth.allowed("A@HSPH.Harvard.edu")  # case doesn't matter
    assert user_auth.allowed("tutor@gmail.com")
    assert not user_auth.allowed("a@gmail.com")
    assert not user_auth.allowed("a@evil-g.harvard.edu")  # the whole domain must match


def test_verify_asks_google_for_our_client(monkeypatch):
    import google.oauth2.id_token

    seen = {}

    def fake(token, request, audience, clock_skew_in_seconds):
        seen.update(token=token, audience=audience, skew=clock_skew_in_seconds)
        return {"email": "x@y.z"}

    monkeypatch.setattr(user_auth, "GOOGLE_CLIENT_ID", "client-123")
    monkeypatch.setattr(google.oauth2.id_token, "verify_oauth2_token", fake)
    assert user_auth._verify("tok") == {"email": "x@y.z"}
    assert seen == {"token": "tok", "audience": "client-123", "skew": 10}


def test_enabled_follows_the_client_id(monkeypatch):
    monkeypatch.setattr(user_auth, "GOOGLE_CLIENT_ID", "")
    assert not user_auth.enabled()
    monkeypatch.setattr(user_auth, "GOOGLE_CLIENT_ID", "client-123")
    assert user_auth.enabled()
