"""Calls to private Cloud Run services carry a Google ID token for that service.

On Cloud Run the services api-service calls (rag-service, zero-shot-deploy, ...) are private: they
accept a request only with an ID token, signed by Google, for an account allowed to invoke them
(deploy.sh gives api-service's service account roles/run.invoker on each). Their URLs are https://;
in docker compose they're plain http:// names on the Docker network and need no token.

On Cloud Run the token comes from the metadata server, as api-service's service account. Tokens last
an hour; each one is reused for 50 minutes.
"""

import logging
import threading
import time
from urllib.parse import urlsplit

import httpx

log = logging.getLogger("api-service")

TOKEN_LIFETIME = 50 * 60  # seconds a token is reused (Google issues them for 60 minutes)

_tokens = {}  # audience -> (token, time fetched)
_lock = threading.Lock()


class ServiceAuthError(httpx.HTTPError):
    """No ID token could be fetched. A kind of httpx.HTTPError, so the callers' existing handling
    applies: the service counts as not available right now (503)."""


def _fetch_id_token(audience):
    # Imported here so docker compose (http:// only) never needs Google credentials
    import google.auth.transport.requests
    import google.oauth2.id_token

    return google.oauth2.id_token.fetch_id_token(google.auth.transport.requests.Request(), audience)


def auth_headers(url):
    """The Authorization header for a request to url: an ID token for https:// services, none otherwise."""
    parts = urlsplit(url)
    if parts.scheme != "https":
        return {}
    audience = f"{parts.scheme}://{parts.netloc}"  # Cloud Run accepts the service's base URL
    with _lock:
        cached = _tokens.get(audience)
        if cached is None or time.time() - cached[1] > TOKEN_LIFETIME:
            try:
                cached = (_fetch_id_token(audience), time.time())
            except Exception as error:
                log.error("Could not get an ID token for %s: %s", audience, error)
                raise ServiceAuthError(f"no ID token for {audience}") from error
            _tokens[audience] = cached
    return {"Authorization": f"Bearer {cached[0]}"}
