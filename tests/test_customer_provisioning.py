import pytest
from flask import Flask, request
from flask_sqlalchemy import SQLAlchemy
from src.customer_provisioning import register_invoice_provisioning

KEY = "unit-test-finance-verification-key-123"
ORIGIN = {"Origin": "https://automakeai.live"}
AUTH = {"Authorization": "Bearer " + KEY}
PAYMENT = {"settled": True, "settled_transaction_ref": "settled-ach-001",
           "amount_cents": 49999, "currency": "USD"}

@pytest.fixture()
def env(monkeypatch):
    monkeypatch.setenv("AUTOMAKE_INVOICE_QUEUE_ENABLED", "true")
    monkeypatch.setenv("AUTOMAKE_FINANCE_CONFIRMATION_TOKEN", KEY)
    app = Flask(__name__, template_folder="../templates")
    app.config.update(TESTING=True, SQLALCHEMY_DATABASE_URI="sqlite://")
    db = SQLAlchemy(app)
    invoice, job = register_invoice_provisioning(app, db,
        owner_session=lambda: request.headers.get("X-Test-Owner") == "yes",
        csrf_token=lambda: "test-csrf", csrf_ok=lambda: request.form.get("csrf_token") == "test-csrf")
    with app.app_context():
        db.create_all()
        yield app.test_client(), db, invoice, job


def make_invoice(client):
    r = client.post("/api/customer-invoices", headers=ORIGIN,
                    json={"company": "Example Electric", "email": "Owner@example.com",
                          "settled": True, "amount_cents": 1})
    assert r.status_code == 201
    assert r.json["state"] == "awaiting_verification" and r.json["activation_cents"] == 49999
    assert r.json["monthly_cents"] == 9999
    return r.json


def verify(client, invoice, headers=AUTH, **overrides):
    return client.post(f"/api/internal/customer-invoices/{invoice['invoice_id']}/verify-payment",
                       json={**PAYMENT, **overrides}, headers=headers)


def test_disabled_by_default_and_customer_cannot_mark_paid(env, monkeypatch):
    c, db, inv, job = env
    r = make_invoice(c)
    assert verify(c, r, headers={}).status_code == 404
    assert job.query.count() == 0
    monkeypatch.delenv("AUTOMAKE_INVOICE_QUEUE_ENABLED")
    assert c.post("/api/customer-invoices", headers=ORIGIN, json={}).status_code == 404
    assert verify(c, r).status_code == 404


def test_paid_requires_exact_settled_amount_and_idempotently_queues(env):
    c, db, inv, job = env
    r = make_invoice(c)
    assert verify(c, r, settled=False).status_code == 422
    assert verify(c, r, amount_cents=1).status_code == 422
    assert verify(c, r, currency="CAD").status_code == 422
    assert job.query.count() == 0
    assert verify(c, r).status_code == 202
    assert verify(c, r, settled_transaction_ref=" SETTLED-ACH-001 ").status_code == 202
    assert job.query.count() == 1
    assert verify(c, r, settled_transaction_ref="different-payment").status_code == 409
    assert verify(c, make_invoice(c)).status_code == 409
    assert job.query.count() == 1


def test_status_is_private_and_render_plans_do_not_share_resources(env):
    c, db, inv, job = env
    a, b = make_invoice(c), make_invoice(c)
    assert verify(c, a).status_code == 202
    assert verify(c, b, settled_transaction_ref="settled-ach-002").status_code == 202
    for key in ("database", "web", "reply_job", "followup_job"):
        assert db.session.get(job, a["invoice_id"]).render_resources[key] != db.session.get(job, b["invoice_id"]).render_resources[key]
    assert db.session.get(job, a["invoice_id"]).render_resources["outreach_enabled"] is False
    status = f"/api/customer-invoices/{a['invoice_id']}/status"
    assert c.get(status).status_code == 404
    assert c.get(status, headers={"X-Invoice-Status-Token": b["status_token"]}).status_code == 404
    out = c.get(status, headers={"X-Invoice-Status-Token": a["status_token"]})
    assert out.json == {"ok": True, "state": "queued"}

def test_owner_mark_paid_screen_requires_session_origin_csrf_and_settlement(env):
    c, _, _, jobs = env
    r = make_invoice(c)
    path = "/operator/billing/" + r["invoice_id"] + "/mark-paid"
    owner = {**ORIGIN, "X-Test-Owner": "yes"}
    form = {"settled_transaction_ref":"bank-ach-123", "settled":"yes",
            "amount_cents":"49999", "csrf_token":"test-csrf"}
    assert c.get("/operator/billing").status_code == 404
    page = c.get("/operator/billing", headers=owner)
    assert page.status_code == 200 and b"Mark Paid" in page.data
    assert b"owner@example.com" in page.data
    assert c.post(path, headers=ORIGIN, data=form).status_code == 404
    assert c.post(path, headers={**owner,"Origin":"https://other.test"}, data=form).status_code == 403
    assert c.post(path, headers=owner, data={**form,"csrf_token":"wrong"}).status_code == 403
    assert c.post(path, headers=owner, data={**form,"settled":""}).status_code == 422
    assert jobs.query.count() == 0
    assert c.post(path, headers=owner, data=form).status_code == 303
    assert c.post(path, headers=owner, data=form).status_code == 303
    assert jobs.query.count() == 1
    assert b"Payment confirmed" in c.get("/operator/billing", headers=owner).data
