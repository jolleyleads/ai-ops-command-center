"""One registered Google callback; route OAuth codes to authorized isolated apps.

The controller never exchanges a routed code or reads a customer's refresh token.
Each customer app signs state with a distinct derived key and keeps the PKCE
verifier and the expected Google identity in its own browser session.
"""
import hashlib
import hmac
import re
import secrets
import time
from urllib.parse import urlencode, urlsplit

_MAX_AGE = 600
_TENANT_ID = r"[0-9a-f]{20}"
_NONCE = r"[A-Za-z0-9_-]{43}"
_SIG = r"[0-9a-f]{64}"


def tenant_key(master, tenant_id):
    if not isinstance(master, str) or len(master) < 32 or not re.fullmatch(_TENANT_ID, tenant_id):
        raise ValueError("invalid broker configuration")
    return hmac.new(master.encode(), ("automake-google-tenant-v1:" + tenant_id).encode(),
                    hashlib.sha256).hexdigest()


def create_state(tenant_id, tenant_secret, now=None):
    if not re.fullmatch(_TENANT_ID, tenant_id) or not re.fullmatch(_SIG, tenant_secret):
        raise ValueError("invalid tenant credentials")
    timestamp = int(time.time() if now is None else now)
    value = f"amg1.{tenant_id}.{timestamp}.{secrets.token_urlsafe(32)}"
    signature = hmac.new(tenant_secret.encode(), value.encode(), hashlib.sha256).hexdigest()
    return value + "." + signature


def validate_state(state, key_for_id, now=None):
    if not isinstance(state, str) or len(state) > 180:
        return None
    matched = re.fullmatch(fr"amg1\.({_TENANT_ID})\.([0-9]{{1,12}})\.({_NONCE})\.({_SIG})", state)
    if not matched:
        return None
    tenant_id, timestamp, _, signature = matched.groups()
    age = int(time.time() if now is None else now) - int(timestamp)
    if not 0 <= age <= _MAX_AGE:
        return None
    try:
        key = key_for_id(tenant_id)
        if not isinstance(key, str) or not re.fullmatch(_SIG, key):
            return None
        expected = hmac.new(key.encode(), state.rsplit(".", 1)[0].encode(), hashlib.sha256).hexdigest()
    except (TypeError, ValueError):
        return None
    return tenant_id if hmac.compare_digest(expected, signature) else None


def customer_origin(tenant_id):
    if not re.fullmatch(_TENANT_ID, tenant_id):
        raise ValueError("invalid tenant")
    return f"https://automake-customer-{tenant_id}.onrender.com"


def callback_redirect(master, state, arguments, lookup, now=None):
    """Look up only provisioner-verified service URLs. Never trust a supplied URL."""
    tenant_id = validate_state(state, lambda name: tenant_key(master, name), now)
    if not tenant_id:
        return None
    verified_url = lookup(tenant_id)
    origin = customer_origin(tenant_id)
    if verified_url != origin:
        return None
    code = arguments.get("code")
    if arguments.get("error"):
        params = {"state": state, "error": "google_denied"}
    elif isinstance(code, str) and 0 < len(code) <= 2048:
        params = {"state": state, "code": code}
    else:
        return None
    return origin + "/oauth/google/customer-return?" + urlencode(params)


def valid_broker_url(value):
    """Require one configured HTTPS callback, not request-derived redirects."""
    try:
        uri = urlsplit(value)
        return (uri.scheme == "https" and bool(uri.hostname) and uri.path == "/oauth/google/callback"
                and not (uri.username or uri.password or uri.query or uri.fragment))
    except (AttributeError, ValueError, TypeError):
        return False
