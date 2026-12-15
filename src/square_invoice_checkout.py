"""Tokenized Square payments on AutoMake invoices. No raw card data enters the app."""
from dataclasses import dataclass
import os
import re
from urllib.parse import quote

import requests


class SquareUnavailable(Exception):
    """Payment outcome is unknown. Never treat this as a decline."""


class SquareDeclined(Exception):
    """Square explicitly reported a terminal decline for this request."""


@dataclass(frozen=True, repr=False)
class SquareConfig:
    token: str
    application: str
    location: str
    mode: str

    @property
    def cdn(self):
        return ("https://web.squarecdn.com" if self.mode == "production"
                else "https://sandbox.web.squarecdn.com")

    @property
    def pci(self):
        return ("https://pci-connect.squareup.com" if self.mode == "production"
                else "https://pci-connect.squareupsandbox.com")

    @property
    def origin(self):
        return ("https://connect.squareup.com" if self.mode == "production"
                else "https://connect.squareupsandbox.com")


def config():
    token = os.environ.get("AUTOMAKE_SQUARE_ACCESS_TOKEN", "").strip()
    location = os.environ.get("AUTOMAKE_SQUARE_LOCATION_ID", "").strip()
    application = os.environ.get("AUTOMAKE_SQUARE_APP_ID", "").strip()
    mode = os.environ.get("AUTOMAKE_SQUARE_MODE", "")
    if mode not in {"production", "sandbox"}:
        return None
    if mode == "production" and os.environ.get("AUTOMAKE_SQUARE_LIVE_ENABLED") != "true":
        return None
    prefix = "sq0idp-" if mode == "production" else "sandbox-sq0idb-"
    if (not token or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", location)
            or not re.fullmatch(re.escape(prefix) + r"[A-Za-z0-9_-]{1,100}", application)):
        return None
    return SquareConfig(token, application, location, mode)


DECLINES = {"CARD_DECLINED", "GENERIC_DECLINE", "CVV_FAILURE", "ADDRESS_VERIFICATION_FAILURE",
            "INSUFFICIENT_FUNDS", "CARD_EXPIRED", "INVALID_EXPIRATION", "CARD_DECLINED_VERIFICATION_REQUIRED"}


def _payment(cfg, method, path, payload=None):
    try:
        response = requests.request(method, cfg.origin + path, json=payload, allow_redirects=False,
                                    headers={"Authorization": "Bearer " + cfg.token,
                                             "Square-Version": "2026-11-18"}, timeout=(3, 8))
        data = response.json()
        if not isinstance(data, dict):
            raise SquareUnavailable()
        errors = data.get("errors") or []
        if (method == "POST" and response.status_code in {400, 402} and errors
                and isinstance(errors, list)
                and all(isinstance(e, dict) and e.get("code") in DECLINES for e in errors)):
            raise SquareDeclined()
        payment = data.get("payment")
        if not (200 <= response.status_code < 300 and not errors and isinstance(payment, dict)):
            raise SquareUnavailable()
        return payment
    except (requests.RequestException, ValueError):
        raise SquareUnavailable() from None


def create(cfg, *, key, source, invoice_id, invoice_number, cents):
    return _payment(cfg, "POST", "/v2/payments",
                    {"idempotency_key": key, "source_id": source, "autocomplete": True,
                     "amount_money": {"amount": cents, "currency": "USD"},
                     "location_id": cfg.location, "reference_id": invoice_id,
                     "note": "AutoMake invoice " + invoice_number})


def retrieve(cfg, payment_id):
    return _payment(cfg, "GET", "/v2/payments/" + quote(payment_id, safe=""))


def matches(payment, cfg, invoice_id, cents):
    pid = payment.get("id")
    return (isinstance(pid, str) and bool(re.fullmatch(r"[A-Za-z0-9_-]{1,192}", pid))
            and payment.get("location_id") == cfg.location and payment.get("reference_id") == invoice_id
            and payment.get("amount_money") == {"amount": cents, "currency": "USD"}
            and (payment.get("refunded_money") or {}).get("amount", 0) == 0)
