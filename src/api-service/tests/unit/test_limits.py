"""limits.client_ip: which address the per-client rate limit counts."""

import pytest
from api import limits, main
from fastapi import HTTPException


def test_client_ip_is_the_entry_cloud_run_adds():
    # A client can send its own X-Forwarded-For; Cloud Run appends the real address after it
    request = main.Request(
        {"type": "http", "headers": [(b"x-forwarded-for", b"1.2.3.4, 203.0.113.5")], "client": ("10.0.0.1", 1234)}
    )
    assert limits.client_ip(request) == "203.0.113.5"
    request = main.Request({"type": "http", "headers": [], "client": ("172.18.0.4", 1234)})
    assert limits.client_ip(request) == "172.18.0.4"  # docker compose: no proxy in front


def test_client_ip_behind_googles_load_balancer(monkeypatch):
    # GKE's Gateway: the load balancer appends the client's address, then its own
    monkeypatch.setattr(limits, "TRUSTED_PROXY_HOPS", 2)
    request = main.Request(
        {
            "type": "http",
            "headers": [(b"x-forwarded-for", b"1.2.3.4, 203.0.113.5, 34.149.0.10")],
            "client": ("10.0.0.1", 1234),
        }
    )
    assert limits.client_ip(request) == "203.0.113.5"  # not the load balancer, not what the client sent
    # Fewer entries than hops (a request that skipped the load balancer): the first one
    short = main.Request({"type": "http", "headers": [(b"x-forwarded-for", b"203.0.113.5")], "client": None})
    assert limits.client_ip(short) == "203.0.113.5"


def test_client_ip_ignores_an_empty_forwarded_header():
    request = main.Request({"type": "http", "headers": [(b"x-forwarded-for", b" , ")], "client": ("10.0.0.7", 1)})
    assert limits.client_ip(request) == "10.0.0.7"


def request_from(ip):
    return main.Request({"type": "http", "headers": [], "client": (ip, 1234)})


def test_check_chat_rate_counts_each_client_separately(monkeypatch):
    monkeypatch.setattr(limits, "CHAT_RATE_LIMIT", 2)
    limits.check_chat_rate(request_from("10.0.0.1"))
    limits.check_chat_rate(request_from("10.0.0.1"))
    with pytest.raises(HTTPException) as refused:
        limits.check_chat_rate(request_from("10.0.0.1"))
    assert refused.value.status_code == 429
    assert refused.value.headers["Retry-After"] == "60"
    limits.check_chat_rate(request_from("10.0.0.2"))  # another client still has its questions


def test_check_chat_rate_is_off_at_zero(monkeypatch):
    monkeypatch.setattr(limits, "CHAT_RATE_LIMIT", 0)
    for _ in range(50):
        limits.check_chat_rate(request_from("10.0.0.1"))
    assert not limits._recent  # nothing is even counted


def test_check_chat_rate_forgets_idle_clients(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(limits.time, "monotonic", lambda: now[0])
    for i in range(10_001):
        limits._recent[f"idle-{i}"].append(now[0])
    now[0] += limits.WINDOW + 1
    limits.check_chat_rate(request_from("10.0.0.1"))
    assert list(limits._recent) == ["10.0.0.1"]
