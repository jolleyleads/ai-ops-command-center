"""Signed, browser-bound Google login and consent for a dedicated customer app."""
import base64
import hashlib
import hmac
import os
import re
import secrets
from urllib.parse import urlencode

import requests
from flask import redirect, request, session
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import Request
from google.oauth2.id_token import verify_oauth2_token

from src.customer_google_broker import (
    callback_redirect, create_state, customer_origin, valid_broker_url, validate_state,
)


def tenant_mode():
    return os.getenv("AUTOMAKE_CUSTOMER_INSTANCE") == "true"


def pilot_origin():
    # A distinct pilot can authorize directly without changing the live broker.
    # Render assigns the actual origin; never take it from the request.
    if not tenant_mode() or os.getenv("AUTOMAKE_PILOT_LOCAL_CALLBACK") != "true":
        return None
    origin = os.getenv("RENDER_EXTERNAL_URL", "")
    return origin if re.fullmatch(r"https://automake-isolation-pilot-[a-z0-9]+\.onrender\.com", origin) else None


def route_origin(tenant):
    return pilot_origin() or customer_origin(tenant)


def pilot_callback():
    origin = pilot_origin()
    conf = settings()
    return bool(origin and conf and conf[2] == origin + "/oauth/google/callback")


def settings():
    tenant = os.getenv("AUTOMAKE_CUSTOMER_ID", "")
    key = os.getenv("AUTOMAKE_GOOGLE_TENANT_KEY", "")
    callback = os.getenv("AUTOMAKE_GOOGLE_BROKER_CALLBACK", "")
    origin = pilot_origin()
    if origin:
        callback = origin + "/oauth/google/callback"
    email = os.getenv("AUTOMAKE_CUSTOMER_EMAIL", "").strip().casefold()
    client_id = os.getenv("GOOGLE_CLIENT_ID", "").strip()
    secret = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
    if (not tenant_mode() or not re.fullmatch("[0-9a-f]{20}", tenant)
            or not re.fullmatch("[0-9a-f]{64}", key) or not valid_broker_url(callback)
            or not re.fullmatch(r"[^@\s]+@[^@\s]+", email) or not client_id or not secret):
        return None
    return tenant, key, callback, email, client_id, secret


def protected(result, status):
    from flask import make_response
    res = make_response(result, status)
    res.headers.update({"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
    return res


def broker(lookup):
    if tenant_mode():
        return protected("Google setup is unavailable.", 400)
    master = os.getenv("AUTOMAKE_GOOGLE_BROKER_KEY", "")
    target = callback_redirect(master, request.args.get("state"), request.args, lookup) if master else None
    return protected(redirect(target, 303), 303) if target else protected("Google setup could not be routed.", 400)


def start(phase):
    from customer_auth import google_session_authorized
    conf = settings()
    if not conf or phase not in {"identity", "consent"}:
        return protected("Google setup is unavailable.", 503)
    tenant, key, callback, email, client_id, _ = conf
    if request.host_url.rstrip("/") != route_origin(tenant):
        return protected("Start from your private AutoMake link.", 400)
    if phase == "consent" and (not google_session_authorized()
            or session.get("google_identity", {}).get("email") != email):
        return protected("Sign in before connecting Google.", 403)
    state = create_state(tenant, key)
    nonce, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    session["tenant_google_pending"] = {"state": state, "nonce": nonce, "verifier": verifier, "phase": phase}
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    scope = ["openid", "email"]
    fields = {"prompt": "select_account"}
    if phase == "consent":
        from gmail_connect import GMAIL_SCOPES
        scope.extend(GMAIL_SCOPES)
        fields = {"prompt": "consent select_account", "access_type": "offline"}
    params = {"client_id": client_id, "redirect_uri": callback, "response_type": "code",
              "scope": " ".join(scope), "state": state, "nonce": nonce,
              "code_challenge": challenge, "code_challenge_method": "S256", "login_hint": email, **fields}
    return protected(redirect("https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(params), 303), 303)


def finish():
    import time
    from customer_auth import SESSION_TTL, _proof, google_session_authorized
    conf = settings()
    if not conf:
        return protected("Google setup is unavailable.", 503)
    tenant, key, callback, email, client_id, secret = conf
    if request.host_url.rstrip("/") != route_origin(tenant):
        return protected("Google setup must finish in your private workspace.", 400)
    pending = session.pop("tenant_google_pending", None)
    state = request.args.get("state", "")
    if (not isinstance(pending, dict) or not hmac.compare_digest(pending.get("state", ""), state)
            or validate_state(state, lambda name: key if name == tenant else None) != tenant):
        return protected("Google setup expired. Please start again.", 400)
    phase, code = pending.get("phase"), request.args.get("code", "")
    if request.args.get("error") or not code or len(code) > 2048:
        return protected("Google setup was cancelled. Please start again.", 400)
    if phase == "consent" and (not google_session_authorized()
            or session.get("google_identity", {}).get("email") != email):
        return protected("Sign in before connecting Google.", 403)
    try:
        res = requests.post("https://oauth2.googleapis.com/token", data={
            "client_id": client_id, "client_secret": secret, "redirect_uri": callback,
            "grant_type": "authorization_code", "code": code, "code_verifier": pending["verifier"],
        }, timeout=12)
        res.raise_for_status()
        data = res.json()
        claims = verify_oauth2_token(data["id_token"], Request(), client_id)
        if not hmac.compare_digest(str(claims.get("nonce", "")), pending["nonce"]):
            return protected("Google setup could not be verified.", 400)
        if (claims.get("email_verified") is not True or not claims.get("sub")
                or str(claims.get("email", "")).casefold() != email):
            return protected("Use the Google account on your AutoMake invoice.", 403)
    except (GoogleAuthError, requests.RequestException, ValueError, TypeError, KeyError):
        return protected("Google authorization could not be completed.", 502)
    if phase == "identity":
        identity = {"email": email, "sub": str(claims["sub"]), "expires": int(time.time()) + SESSION_TTL}
        identity["proof"] = _proof(identity)
        if not identity["proof"]:
            return protected("Workspace sign-in is not configured.", 503)
        session.clear()
        session["google_identity"] = identity
        session["csrf_token"] = secrets.token_urlsafe(32)
        session.permanent = True
        return protected(redirect("/gmail", 303), 303)
    if phase != "consent":
        return protected("Invalid Google setup action.", 400)
    if str(claims["sub"]) != session["google_identity"].get("sub"):
        return protected("Connect the same Google account you signed in with.", 403)
    token = data.get("refresh_token")
    from gmail_connect import GmailOAuthConnection, GMAIL_SCOPES
    if not isinstance(token, str) or not token or not set(GMAIL_SCOPES).issubset(str(data.get("scope", "")).split()):
        return protected("Google did not return all required permissions.", 403)
    from app import db
    from sqlalchemy.exc import SQLAlchemyError
    try:
        row = db.session.get(GmailOAuthConnection, 1)
        if row is not None and (row.email or "").casefold() != email:
            return protected("Workspace mailbox does not match the customer account.", 409)
        if row is None:
            db.session.add(GmailOAuthConnection(id=1, refresh_token=token, email=email))
        else:
            row.refresh_token = token
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        return protected("Google was authorized but the workspace could not save it.", 500)
    return protected(redirect("/gmail?connected=1", 303), 303)

def readiness():
    """Prove this is the newly provisioned app and it can read its own database."""
    from app import db
    conf = settings()
    challenge = request.args.get("challenge", "")
    if not conf or not re.fullmatch(r"[A-Za-z0-9_-]{43}", challenge):
        return protected({"ok":False}, 404)
    tenant, key, *_ = conf
    if request.host_url.rstrip("/") != route_origin(tenant) or db.engine.dialect.name != "postgresql":
        return protected({"ok":False}, 404)
    expected_db = "automake_" + tenant
    try:
        if db.session.execute(text("SELECT current_database()")).scalar() != expected_db:
            return protected({"ok":False}, 503)
    except SQLAlchemyError:
        db.session.rollback()
        return protected({"ok":False}, 503)
    proof = hmac.new(key.encode(), challenge.encode(), hashlib.sha256).hexdigest()
    return protected({"ok":True,"proof":proof}, 200)
