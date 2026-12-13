"""Sign-in: every request from the app carries the angler's Google ID token, checked here.

The frontend signs the angler in with Google (Google Identity Services, "Sign in with Google") and
sends the ID token Google gives it as `Authorization: Bearer <token>` on every call. This module
checks that token: signed by Google, issued for our OAuth client (GOOGLE_CLIENT_ID), not expired,
a verified email, and allowed by ALLOWED_EMAILS / ALLOWED_DOMAINS. Nothing is stored server-side:
the token itself is the session, so the API stays stateless and any instance can check it.

Optional by default (SIGN_IN_REQUIRED unset or false): a request without a token is let through, as an
anonymous angler, and only the catch log (/log) needs one; a token that's present must still be valid
(401 otherwise, so the app drops an expired session). SIGN_IN_REQUIRED=true: every request needs one.

GOOGLE_CLIENT_ID empty (the default: docker compose, CI, the tests) turns sign-in off: every
request is let through, as before. The frontend gets the same client ID from its config.js
(deploy.sh sets both from one GOOGLE_CLIENT_ID).

The private services behind the API are unaffected: api-service still calls them with its own
service account's ID token (service_auth.py), never the angler's.
"""

import hashlib
import logging
import os
import threading
import time

from fastapi import HTTPException, Request

from api import monitoring

log = logging.getLogger("api-service")

# The OAuth 2.0 web client ID from the Google Cloud console (APIs & Services > Credentials).
# Empty: sign-in is off
GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "").strip()
# true: every request needs a signed-in angler; false (the default): signing in is optional, for the log
SIGN_IN_REQUIRED = os.environ.get("SIGN_IN_REQUIRED", "false").strip().lower() in ("1", "true", "yes")
# Who may sign in, comma-separated; both empty: any Google account with a verified email
ALLOWED_EMAILS = {e.strip().lower() for e in os.environ.get("ALLOWED_EMAILS", "").split(",") if e.strip()}
ALLOWED_DOMAINS = {d.strip().lower().lstrip("@") for d in os.environ.get("ALLOWED_DOMAINS", "").split(",") if d.strip()}

ISSUERS = {"accounts.google.com", "https://accounts.google.com"}

# Checked tokens, so the signature isn't verified on every request: sha256(token) -> (user, expiry)
_checked = {}
_lock = threading.Lock()


def enabled():
    return bool(GOOGLE_CLIENT_ID)


def _verify(token):
    """The token's claims if Google signed it for our client, else ValueError. Fetches (and caches)
    Google's public keys; imported here so the API needs no Google libraries while sign-in is off."""
    import google.auth.transport.requests
    import google.oauth2.id_token

    return google.oauth2.id_token.verify_oauth2_token(
        token, google.auth.transport.requests.Request(), GOOGLE_CLIENT_ID, clock_skew_in_seconds=10
    )


def allowed(email):
    """May this (verified) email use the app?"""
    if not ALLOWED_EMAILS and not ALLOWED_DOMAINS:
        return True
    email = email.lower()
    return email in ALLOWED_EMAILS or email.rsplit("@", 1)[-1] in ALLOWED_DOMAINS


def user_from_token(token):
    """{id, email, name, picture} for a valid, allowed token; raises HTTPException 401 or 403 otherwise."""
    key = hashlib.sha256(token.encode()).hexdigest()
    now = time.time()
    with _lock:
        cached = _checked.get(key)
        if cached and cached[1] > now:
            return cached[0]
    try:
        claims = _verify(token)
    except Exception as error:  # bad signature, wrong audience, expired, malformed
        # Why, in the log (never the token): the difference between "expired" and "wrong client"
        log.warning("Sign-in refused: %s: %s", type(error).__name__, error)
        monitoring.note(auth_error=type(error).__name__)
        raise HTTPException(status_code=401, detail="Please sign in again") from error
    if claims.get("iss") not in ISSUERS:
        log.warning("Sign-in refused: issuer %r", claims.get("iss"))
        raise HTTPException(status_code=401, detail="Please sign in again")
    if not claims.get("sub"):
        log.warning("Sign-in refused: no account ID in the token")
        raise HTTPException(status_code=401, detail="Please sign in again")
    email = claims.get("email") or ""
    if not email or not claims.get("email_verified"):
        raise HTTPException(status_code=403, detail="This Google account has no verified email")
    if not allowed(email):
        raise HTTPException(status_code=403, detail="This account isn't allowed to use Poisson")
    # id: Google's stable account ID (`sub`), which never changes, unlike the email; keys the catch log
    user = {"id": claims["sub"], "email": email, "name": claims.get("name"), "picture": claims.get("picture")}
    with _lock:
        if len(_checked) > 10_000:  # forget expired tokens, so memory stays small
            for k in [k for k, (_, exp) in _checked.items() if exp <= now]:
                del _checked[k]
        _checked[key] = (user, float(claims.get("exp", now)))
    return user


def require_user(request: Request):
    """FastAPI dependency: the signed-in user, or None when sign-in is off or (optional) no token was
    sent. 401 without a token when sign-in is required, and for a token that isn't valid."""
    request.state.user = None
    if not enabled():
        return None
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if not header.strip() and not SIGN_IN_REQUIRED:
        return None  # an anonymous angler: fine, except for the catch log
    if scheme.lower() != "bearer" or not token.strip():
        monitoring.note(auth_error="no token")
        raise HTTPException(status_code=401, detail="Please sign in", headers={"WWW-Authenticate": "Bearer"})
    user = user_from_token(token.strip())
    request.state.user = user
    # The log entry gets the account's domain, not the address: enough to see who uses the app
    monitoring.note(user_domain=user["email"].rsplit("@", 1)[-1])
    return user
