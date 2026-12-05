import hashlib
import hmac
import os
import time
import threading
from urllib.parse import urlencode

import requests
from flask import jsonify, redirect, request, session

import app as app_module
from app import app, db
from src import customer_google_flow as customer_google

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GMAIL_SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/calendar.freebusy",
    "https://www.googleapis.com/auth/calendar.events",
]
DEFAULT_REDIRECT_URI = "https://ai-ops-command-center.onrender.com/oauth/google/callback"


class GmailOAuthConnection(db.Model):
    __tablename__ = "gmail_oauth_connection"
    id = db.Column(db.Integer, primary_key=True)
    refresh_token = db.Column(db.Text, nullable=False)
    email = db.Column(db.String(500), default="")
    updated_at = db.Column(db.DateTime, server_default=db.func.now(), onupdate=db.func.now())


with app.app_context():
    db.create_all()


def _secret():
    return (os.getenv("SECRET_KEY") or app.secret_key or "dev-secret-key").encode("utf-8")


def _state_value():
    stamp = str(int(time.time()))
    digest = hmac.new(_secret(), stamp.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{stamp}.{digest}"


def _valid_state(value):
    try:
        stamp, digest = str(value or "").split(".", 1)
        age = int(time.time()) - int(stamp)
        if age < 0 or age > 900:
            return False
        expected = hmac.new(_secret(), stamp.encode("utf-8"), hashlib.sha256).hexdigest()
        return hmac.compare_digest(digest, expected)
    except Exception:
        return False


def _redirect_uri():
    return os.getenv("GOOGLE_OAUTH_REDIRECT_URI", DEFAULT_REDIRECT_URI).strip()


def _client_credentials():
    return (os.getenv("GOOGLE_CLIENT_ID", "").strip(), os.getenv("GOOGLE_CLIENT_SECRET", "").strip())


def _client_hint(client_id):
    if not client_id:
        return "missing"
    return client_id if len(client_id) <= 28 else f"{client_id[:10]}...{client_id[-18:]}"


def _stored_connection():
    try:
        return GmailOAuthConnection.query.order_by(GmailOAuthConnection.id.desc()).first()
    except Exception:
        app.logger.exception("GMAIL_OAUTH_DB_READ_FAILED")
        return None


def _stored_refresh_token():
    row = _stored_connection()
    return (row.refresh_token or "").strip() if row else ""


_token_cache = {}
_token_lock = threading.Lock()


def _refresh_access_token(refresh_token):
    client_id, client_secret = _client_credentials()
    if not all([client_id, client_secret, refresh_token]):
        raise RuntimeError("Google OAuth is not configured.")
    identity = hashlib.sha256((client_id + "\0" + client_secret + "\0" + refresh_token).encode()).hexdigest()
    # Share one unexpired grant across Gmail, inbound processing, and Calendar.
    # Credential changes invalidate the cache; secrets never appear in receipts.
    with _token_lock:
        cached = _token_cache.get(identity)
        if cached and time.monotonic() < cached[1]:
            return cached[0]
        for attempt in range(3):
            try:
                response = requests.post(GOOGLE_TOKEN_URL, data={"client_id": client_id, "client_secret": client_secret, "refresh_token": refresh_token, "grant_type": "refresh_token"}, timeout=8)
            except (requests.Timeout, requests.ConnectionError):
                if attempt < 2:
                    time.sleep(0.25 * (2 ** attempt)); continue
                raise RuntimeError("Google token refresh temporarily unavailable") from None
            if not response.ok:
                try:
                    payload = response.json(); code = str(payload.get("error") or f"http_{response.status_code}"); description = str(payload.get("error_description") or "")[:200]
                except Exception:
                    code = f"http_{response.status_code}"; description = ""
                transient = response.status_code in (429,500,502,503,504) or code in ("internal_failure","server_error","temporarily_unavailable")
                if transient and attempt < 2:
                    time.sleep(0.25 * (2 ** attempt)); continue
                raise RuntimeError(f"Google token error {code}: {description}")
            data = response.json()
            token = (data.get("access_token") or "").strip()
            if not token:
                raise RuntimeError("Google returned no access token.")
            try: lifetime = min(3600,max(0,int(data.get("expires_in",0))-60))
            except (TypeError,ValueError): lifetime = 0
            _token_cache.clear()
            if lifetime: _token_cache[identity] = (token,time.monotonic()+lifetime)
            return token


def gmail_access_token():
    if customer_google.tenant_mode():
        conf = customer_google.settings()
        row = db.session.get(GmailOAuthConnection, 1)
        if not conf or not row or (row.email or "").casefold() != conf[3]:
            raise RuntimeError("Connect your own Google account first.")
        return _refresh_access_token(row.refresh_token)
    direct = os.getenv("GMAIL_ACCESS_TOKEN", "").strip()
    if direct:
        return direct
    stored = _stored_refresh_token()
    if stored:
        try:
            return _refresh_access_token(stored)
        except RuntimeError as exc:
            # Only a revoked grant may try an already configured alternative.
            # Transient errors and client configuration failures keep their identity.
            if 'invalid_grant' not in str(exc):raise
            legacy = os.getenv("GOOGLE_REFRESH_TOKEN", "").strip()
            sender = os.getenv("GMAIL_FROM_EMAIL", "").strip().lower()
            row = _stored_connection()
            if not legacy or legacy==stored or not sender or not row or (row.email or '').strip().lower()!=sender:
                raise
            token = _refresh_access_token(legacy)
            # Google's read-only profile verifies the replacement belongs to the
            # exact existing sender, before it may power Gmail or Calendar.
            profile = requests.get('https://gmail.googleapis.com/gmail/v1/users/me/profile',
                headers={'Authorization':'Bearer '+token},timeout=8)
            if not profile.ok or str(profile.json().get('emailAddress') or '').strip().lower()!=sender:
                raise RuntimeError('Google recovery grant does not match the configured sender') from None
            # Compare-and-swap: a concurrent fresh OAuth consent always wins.
            changed = GmailOAuthConnection.query.filter_by(id=row.id,refresh_token=stored).update(
                {'refresh_token':legacy},synchronize_session=False)
            db.session.commit()
            if not changed:
                _token_cache.clear()
                return _refresh_access_token(_stored_refresh_token())
            app.logger.warning('GMAIL_OAUTH_RECOVERED same_sender=True persisted=True')
            return token
    legacy = os.getenv("GOOGLE_REFRESH_TOKEN", "").strip()
    if legacy:
        return _refresh_access_token(legacy)
    raise RuntimeError("Google is not connected. Open /gmail and click Connect Google.")


app_module.gmail_access_token = gmail_access_token
client_id_for_log, _ = _client_credentials()
app.logger.warning("GMAIL_OAUTH_CONFIG client=%s redirect=%s", _client_hint(client_id_for_log), _redirect_uri())


@app.route("/gmail", methods=["GET"])
def gmail_connect_page():
    status = "Not connected"; email = ""
    try:
        token = gmail_access_token()
        profile = requests.get("https://gmail.googleapis.com/gmail/v1/users/me/profile", headers={"Authorization": f"Bearer {token}"}, timeout=20)
        if profile.ok:
            email = (profile.json().get("emailAddress") or "").strip(); status = f"Connected to {email}" if email else "Connected"
    except Exception:
        pass
    client_id, _ = _client_credentials()
    return f"""<!doctype html><html><head><meta name='viewport' content='width=device-width,initial-scale=1'><title>Connect Google</title><style>body{{font-family:Arial,sans-serif;background:#0d1321;color:#fff;margin:0;padding:30px}}.card{{max-width:650px;margin:40px auto;background:#18233a;padding:28px;border-radius:16px}}a.btn{{display:inline-block;background:#fff;color:#111;padding:14px 20px;border-radius:10px;text-decoration:none;font-weight:700}}.status{{padding:12px 0 20px;color:#d7e3ff}}small{{color:#9fb2d0;word-break:break-all}}</style></head><body><div class='card'><h1>Google Connection</h1><div class='status'>{status}</div><p>Connect once to authorize Gmail sending and Google Calendar availability/booking.</p><a class='btn' href='/connect/gmail'>Connect Google</a><p><small>OAuth client in use: {_client_hint(client_id)}</small></p><p><small>Redirect URI: {_redirect_uri()}</small></p><p><a href='/' style='color:#d7e3ff'>Back to AI Ops</a></p></div></body></html>"""


@app.route("/connect/gmail", methods=["GET"])
def connect_gmail():
    if customer_google.tenant_mode():
        return customer_google.start("consent")
    client_id, client_secret = _client_credentials()
    if not client_id or not client_secret:
        return "Google OAuth client ID/secret are not configured on Render.", 503
    params = {"client_id": client_id, "redirect_uri": _redirect_uri(), "response_type": "code", "scope": " ".join(GMAIL_SCOPES), "access_type": "offline", "prompt": "consent", "include_granted_scopes": "true", "state": _state_value()}
    return redirect(f"{GOOGLE_AUTH_URL}?{urlencode(params)}")


@app.route("/oauth/google/callback", methods=["GET"])
def gmail_oauth_callback():
    if customer_google.tenant_mode():
        if customer_google.pilot_callback():
            return customer_google.finish()
        return customer_google.protected("Use your private Google setup link.", 400)
    if request.args.get("state", "").startswith("amg1."):
        lookup = app.extensions.get("automake_customer_google_route", lambda _: None)
        return customer_google.broker(lookup)
    # Identity sign-in may reuse this already-registered callback. Dispatch only
    # a matching browser-bound identity state; never change the mailbox grant.
    pending = session.get('google_login')
    if isinstance(pending, dict) and pending.get('state') and hmac.compare_digest(
            str(pending['state']), request.args.get('state', '')):
        from customer_auth import google_callback
        return google_callback()
    if request.args.get("error"):
        app.logger.warning("GMAIL_OAUTH_CALLBACK error=%s", request.args.get("error")); return redirect("/gmail?error=google_denied")
    if not _valid_state(request.args.get("state")):
        return "Invalid or expired OAuth state. Start again from /gmail.", 400
    code = (request.args.get("code") or "").strip()
    if not code:
        return "Google did not return an authorization code.", 400
    client_id, client_secret = _client_credentials()
    response = requests.post(GOOGLE_TOKEN_URL, data={"client_id": client_id, "client_secret": client_secret, "code": code, "grant_type": "authorization_code", "redirect_uri": _redirect_uri()}, timeout=20)
    if not response.ok:
        return "Google authorization could not be completed. Start again from /gmail.", 502
    data = response.json(); refresh_token = (data.get("refresh_token") or "").strip(); access_token = (data.get("access_token") or "").strip()
    if not refresh_token:
        return "Google did not issue a refresh token. Start again and approve access.", 502
    email = ""
    if access_token:
        profile = requests.get("https://gmail.googleapis.com/gmail/v1/users/me/profile", headers={"Authorization": f"Bearer {access_token}"}, timeout=20)
        if profile.ok: email = (profile.json().get("emailAddress") or "").strip()
    try:
        GmailOAuthConnection.query.delete(); db.session.add(GmailOAuthConnection(refresh_token=refresh_token, email=email)); db.session.commit()
        saved = _stored_connection()
        if not saved or not (saved.refresh_token or "").strip(): raise RuntimeError("Committed Google OAuth row could not be read back.")
    except Exception:
        db.session.rollback(); app.logger.exception("GMAIL_OAUTH_SAVE_FAILED"); return "Google authorized, but AI Ops could not save the connection.", 500
    app.logger.warning("GMAIL_OAUTH_CONNECTED email=%s persisted=True token_length=%s", email or "unknown", len(refresh_token))
    return redirect("/gmail?connected=1")


@app.route("/api/gmail/status", methods=["GET"])
def gmail_status():
    client_id, _ = _client_credentials(); row = _stored_connection(); stored = bool(row and (row.refresh_token or "").strip())
    base = {"client_id": client_id, "client_hint": _client_hint(client_id), "redirect_uri": _redirect_uri(), "stored_refresh_token": stored, "stored_email": (row.email or "") if row else ""}
    try:
        token = gmail_access_token(); profile = requests.get("https://gmail.googleapis.com/gmail/v1/users/me/profile", headers={"Authorization": f"Bearer {token}"}, timeout=20)
        if not profile.ok: return jsonify({**base, "connected": False, "reason": f"gmail_profile_{profile.status_code}"}), 200
        email = (profile.json().get("emailAddress") or "").strip(); return jsonify({**base, "connected": True, "email": email}), 200
    except Exception as exc:
        text = str(exc).lower(); reason = "authorization_expired" if ("invalid_grant" in text or "expired or revoked" in text) else "not_connected"
        return jsonify({**base, "connected": False, "reason": reason, "detail": str(exc)[:250]}), 200
