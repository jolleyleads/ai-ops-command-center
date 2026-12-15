"""Square-hosted single-use checkout; card details never transit AutoMake."""
from dataclasses import dataclass
import os
import re
from urllib.parse import quote, urlsplit

import requests


class SquareUnavailable(Exception):
    """The processor could not confirm the requested operation."""


@dataclass(frozen=True, repr=False)
class SquareConfig:
    token: str
    location: str
    mode: str

    @property
    def origin(self):
        return ("https://connect.squareup.com" if self.mode == "production"
                else "https://connect.squareupsandbox.com")


def config():
    token = os.environ.get("AUTOMAKE_SQUARE_ACCESS_TOKEN", "").strip()
    location = os.environ.get("AUTOMAKE_SQUARE_LOCATION_ID", "").strip()
    mode = os.environ.get("AUTOMAKE_SQUARE_MODE", "")
    if (not token or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", location)
            or mode not in {"sandbox", "production"}):
        return None
    return SquareConfig(token, location, mode)


def _json(cfg, method, path, payload=None):
    try:
        response = requests.request(method, cfg.origin + path, json=payload, allow_redirects=False,
                                    headers={"Authorization": "Bearer " + cfg.token,
                                             "Square-Version": "2026-11-18"},
                                    timeout=(3, 8))
        if not 200 <= response.status_code < 300:
            raise SquareUnavailable()
        data = response.json()
        if not isinstance(data, dict) or data.get("errors"):
            raise SquareUnavailable()
        return data
    except (requests.RequestException, ValueError):
        raise SquareUnavailable() from None


def valid_checkout_url(url, mode):
    try:
        parsed = urlsplit(url)
        allowed = ({"square.link", "checkout.square.site"} if mode == "production" else
                   {"sandbox.square.link", "sandbox.checkout.square.site"})
        return (parsed.scheme == "https" and parsed.netloc in allowed and
                bool(parsed.path.strip("/")) and not parsed.fragment)
    except (TypeError, ValueError):
        return False


def create(cfg, invoice_id, invoice_number, cents):
    # Keep all input constant across retries. No customer email or card information is sent.
    payload = {
        "idempotency_key": "automake-invoice-" + invoice_id,
        "quick_pay": {"name": "Invoice " + invoice_number,
                      "price_money": {"amount": cents, "currency": "USD"},
                      "location_id": cfg.location},
        "checkout_options": {"allow_tipping": False, "accepted_payment_methods": {"cash_app_pay": True}},
        "payment_note": "AutoMake invoice " + invoice_number,
    }
    link = _json(cfg, "POST", "/v2/online-checkout/payment-links", payload).get("payment_link")
    if not isinstance(link, dict) or not valid_checkout_url(link.get("url", ""), cfg.mode):
        raise SquareUnavailable()
    if not isinstance(link.get("order_id"), str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,192}", link["order_id"]):
        raise SquareUnavailable()
    return link["url"], link["order_id"]


def paid(cfg, order_id, cents):
    order = _json(cfg, "GET", "/v2/orders/" + quote(order_id, safe="")).get("order")
    if (not isinstance(order, dict) or order.get("id") != order_id
            or order.get("location_id") != cfg.location):
        raise SquareUnavailable()
    tenders = order.get("tenders") or []
    if not isinstance(tenders, list) or len(tenders) > 5:
        raise SquareUnavailable()
    for tender in tenders:
        payment_id = tender.get("payment_id") if isinstance(tender, dict) else None
        if not isinstance(payment_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,192}", payment_id):
            continue
        info = _json(cfg, "GET", "/v2/payments/" + quote(payment_id, safe="")).get("payment")
        if not isinstance(info, dict):
            raise SquareUnavailable()
        amount, refund = info.get("amount_money") or {}, info.get("refunded_money") or {}
        if (info.get("id") == payment_id and info.get("order_id") == order_id
                and info.get("location_id") == cfg.location and info.get("status") == "COMPLETED"
                and amount == {"amount": cents, "currency": "USD"} and refund.get("amount", 0) == 0):
            return True
    return False
