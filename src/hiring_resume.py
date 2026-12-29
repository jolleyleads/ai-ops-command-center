"""Server-only hiring introduction and resume configuration."""
import base64
import binascii
import hashlib
import hmac
import os
from src.outreach_copy import SHOWCASE_URL, SHOWCASE_LINE, WEBSITE

FILENAME = "Matthew_Jolley_Executive_Resume.pdf"
PORTFOLIO_URL = "https://github.com/jolleyleads"


def resume():
    expected = os.getenv("HIRING_RESUME_SHA256", "")
    encoded = "".join(os.getenv(f"HIRING_RESUME_B64_{i}", "") for i in range(1, 9))
    if not expected or not encoded or len(encoded) > 200000:
        return None
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error):
        return None
    sha = hashlib.sha256(raw).hexdigest()
    if not raw.startswith(b"%PDF-") or not hmac.compare_digest(sha, expected):
        return None
    return raw, sha


def with_required_links(body):
    body = body.strip()
    if body and WEBSITE not in body:
        body += "\n\nPortfolio: " + WEBSITE
    if body and SHOWCASE_URL not in body:
        body += "\n\n" + SHOWCASE_LINE
    return body


def introduction():
    subject = os.getenv("HIRING_INTRO_SUBJECT", "").strip()
    body = with_required_links(os.getenv("HIRING_INTRO_BODY", ""))
    if 0 < len(subject) <= 200 and 0 < len(body) <= 10000 and not any(ch in subject for ch in "\r\n"):
        return {"subject": subject, "body": body}
    return None
