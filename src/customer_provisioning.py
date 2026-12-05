"""Invoice-to-workspace handoff. Never charge or provision on a public request.

This control-plane slice persists verified payment and a unique Render plan.
It does not create Render resources or accept customer-reported payment.
"""
import hashlib
import hmac
import os
import re
import secrets
from datetime import datetime, timezone
from urllib.parse import urlsplit

from flask import jsonify, request, render_template, redirect
from sqlalchemy.exc import IntegrityError

ACTIVATION_CENTS = 49_999
MONTHLY_CENTS = 9_999


def register_invoice_provisioning(app, db, *, owner_session=None, csrf_token=None, csrf_ok=None):
    class Invoice(db.Model):
        __tablename__ = "automake_customer_invoice"
        id = db.Column(db.String(32), primary_key=True)
        status_token_hash = db.Column(db.String(64), nullable=False)
        company = db.Column(db.String(120), nullable=False)
        customer_email = db.Column(db.String(254), nullable=False)
        amount_cents = db.Column(db.Integer, nullable=False)
        currency = db.Column(db.String(3), nullable=False)
        created_at = db.Column(db.DateTime(timezone=True), nullable=False)

    class Provisioning(db.Model):
        __tablename__ = "automake_customer_provisioning"
        invoice_id = db.Column(db.String(32), db.ForeignKey(Invoice.id), primary_key=True)
        payment_ref_hash = db.Column(db.String(64), nullable=False, unique=True)
        verified_at = db.Column(db.DateTime(timezone=True), nullable=False)
        state = db.Column(db.String(32), nullable=False, default="queued")
        render_resources = db.Column(db.JSON, nullable=False)

    def enabled():
        return (os.getenv("AUTOMAKE_INVOICE_QUEUE_ENABLED") == "true"
                and os.getenv("AUTOMAKE_CUSTOMER_INSTANCE") != "true")

    def hashed(value):
        return hashlib.sha256(value.encode()).hexdigest()

    def response(payload, status=200):
        res = jsonify(payload)
        res.status_code = status
        res.headers.update({"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
        return res

    def finance_authorized():
        key = os.getenv("AUTOMAKE_FINANCE_CONFIRMATION_TOKEN", "").strip()
        auth = request.headers.get("Authorization", "")
        return len(key) >= 32 and hmac.compare_digest(auth.encode(), ("Bearer " + key).encode())

    def canonical_origin():
        parsed = urlsplit(os.getenv("AUTOMAKE_INVOICE_ORIGIN", "https://automakeai.live"))
        return f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme == "https" and parsed.netloc else None

    def owner_authorized():
        return owner_session is not None and owner_session()

    @app.get("/operator/billing")
    def customer_invoice_admin():
        if not enabled() or not owner_authorized():
            return response({"ok": False}, 404)
        rows = (db.session.query(Invoice, Provisioning)
                .outerjoin(Provisioning, Provisioning.invoice_id == Invoice.id)
                .order_by(Invoice.created_at.desc()).limit(100).all())
        return render_template("customer_invoice_admin.html", rows=rows, csrf=csrf_token())

    @app.post("/operator/billing/<invoice_id>/mark-paid")
    def customer_invoice_mark_paid(invoice_id):
        if not enabled() or not owner_authorized():
            return response({"ok": False}, 404)
        if (not csrf_ok() or not canonical_origin()
                or request.headers.get("Origin") != canonical_origin()
                or not request.content_length or request.content_length > 4096):
            return response({"ok": False}, 403)
        cents = request.form.get("amount_cents", "")
        result, status = record_payment(invoice_id, {
            "settled": request.form.get("settled") == "yes",
            "settled_transaction_ref": request.form.get("settled_transaction_ref", ""),
            "amount_cents": int(cents) if re.fullmatch(r"[0-9]{1,9}", cents) else None,
            "currency": "USD",
        })
        if status != 202:
            return render_template("customer_invoice_admin.html", rows=[], csrf=csrf_token(),
                                   error=result.get("error", "invoice_not_found")), status
        return redirect("/operator/billing", 303)

    @app.post("/api/customer-invoices")
    def create_customer_invoice():
        if not enabled():
            return response({"ok": False, "error": "invoice_registration_unavailable"}, 404)
        if not canonical_origin() or request.headers.get("Origin") != canonical_origin():
            return response({"ok": False}, 403)
        if request.content_length is None or request.content_length > 4096:
            return response({"ok": False}, 400)
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return response({"ok": False}, 400)
        company = " ".join(str(data.get("company", "")).split())
        email = str(data.get("email", "")).strip().casefold()
        if not 2 <= len(company) <= 120 or len(email) > 254 or not re.fullmatch(r"[^@\s<>]+@[^@\s<>.]+(?:\.[^@\s<>.]+)+", email):
            return response({"ok": False, "error": "invalid_customer_details"}, 400)
        token = secrets.token_urlsafe(32)
        inv = Invoice(id="AM-" + secrets.token_hex(10), status_token_hash=hashed(token), company=company,
                      customer_email=email, amount_cents=ACTIVATION_CENTS, currency="USD",
                      created_at=datetime.now(timezone.utc))
        db.session.add(inv)
        db.session.commit()
        return response({"ok": True, "invoice_id": inv.id, "status_token": token,
                         "activation_cents": inv.amount_cents, "monthly_cents": MONTHLY_CENTS,
                         "currency": inv.currency, "state": "awaiting_verification"}, 201)

    @app.get("/api/customer-invoices/<invoice_id>/status")
    def customer_invoice_status(invoice_id):
        if not enabled():
            return response({"ok": False}, 404)
        inv = db.session.get(Invoice, invoice_id)
        token = request.headers.get("X-Invoice-Status-Token", "")
        if not inv or not token or not hmac.compare_digest(inv.status_token_hash, hashed(token)):
            return response({"ok": False}, 404)
        job = db.session.get(Provisioning, inv.id)
        result = {"ok": True, "state": job.state if job else "awaiting_verification"}
        if job and job.state in {"google_ready", "ready"}:
            from src.customer_google_broker import customer_origin
            url = job.render_resources.get("verified_customer_web_url")
            if url == customer_origin(inv.id[3:]):
                result["setup_url"] = url + "/auth/google"
        return response(result)

    @app.post("/api/internal/customer-invoices/<invoice_id>/verify-payment")
    def verify_customer_payment(invoice_id):
        if not enabled() or not finance_authorized():
            return response({"ok": False}, 404)
        if request.content_length is None or request.content_length > 4096:
            return response({"ok": False}, 400)
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return response({"ok": False}, 400)
        result, status = record_payment(invoice_id, data)
        return response(result, status)

    def record_payment(invoice_id, data):
        inv = db.session.get(Invoice, invoice_id)
        if not inv:
            return {"ok": False}, 404
        ref = str(data.get("settled_transaction_ref", "")).strip().casefold()
        if (data.get("settled") is not True or type(data.get("amount_cents")) is not int
                or data["amount_cents"] != inv.amount_cents or data.get("currency") != inv.currency
                or not re.fullmatch(r"[a-z0-9][a-z0-9._:/-]{5,127}", ref)):
            return {"ok": False, "error": "payment_not_verified"}, 422
        ref_hash = hashed(ref)
        job = db.session.get(Provisioning, inv.id)
        if job and not hmac.compare_digest(job.payment_ref_hash, ref_hash):
            return {"ok": False, "error": "invoice_already_verified"}, 409
        if not job:
            db.session.add(Provisioning(invoice_id=inv.id, payment_ref_hash=ref_hash,
                verified_at=datetime.now(timezone.utc), state="queued", render_resources=render_plan(inv.id)))
            try:
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                job = db.session.get(Provisioning, inv.id)
                if not job or not hmac.compare_digest(job.payment_ref_hash, ref_hash):
                    return {"ok": False, "error": "payment_reference_already_used"}, 409
        return {"ok": True, "invoice_id": inv.id,
                "state": job.state if job else "queued"}, 202

    def verified_google_route(tenant_id):
        job = db.session.get(Provisioning, "AM-" + tenant_id)
        if not job or job.state not in {"google_ready", "ready"}:
            return None
        return job.render_resources.get("verified_customer_web_url")

    app.extensions["automake_customer_google_route"] = verified_google_route
    app.extensions["automake_invoice_models"] = Invoice, Provisioning
    return Invoice, Provisioning


def render_plan(invoice_id):
    """Names only; the controller must provision fresh resources and secrets."""
    if not re.fullmatch(r"AM-[0-9a-f]{20}", invoice_id):
        raise ValueError("invalid invoice identifier")
    name = "automake-customer-" + invoice_id[3:]
    return {"database": name + "-db", "web": name,
            "reply_job": name + "-inbound", "followup_job": name + "-followups",
            "workspace_google_connection": "customer_authorization_required",
            "outreach_enabled": False}
