from pathlib import Path

from flask import Flask, request
from flask_sqlalchemy import SQLAlchemy

from src.owner_invoices import ROOT, normalize_invoice, register_owner_invoices


def make_app():
    app = Flask(__name__, static_folder=str(Path(__file__).resolve().parents[1] / "static"))
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite://", TESTING=True)
    db = SQLAlchemy(app)
    register_owner_invoices(app, db, owner_session=lambda: request.headers.get("X-Owner") == "test",
                            csrf_token=lambda: "test-token",
                            csrf_ok=lambda: request.headers.get("X-CSRF-Token") == "test-token")
    with app.app_context():
        db.create_all()
    return app


def details():
    return {"business_name": "AutoMake AI", "customer_name": "Sample Electric",
            "customer_email": "billing@example.com", "issue_date": "2026-12-15",
            "due_date": "2026-12-29", "discount": "10", "tax_rate": "5", "shipping": "2",
            "items": [{"description": "Workflow setup", "quantity": "1.5", "unit_price": "125.35"}],
            "payment_instructions": "Please include the invoice number.", "notes": "<b>Literal text</b>"}


def test_rounding_and_private_lifecycle():
    app = make_app()
    client = app.test_client()
    owner = {"X-Owner": "test"}
    write = {**owner, "X-CSRF-Token": "test-token"}
    assert client.get(ROOT).status_code == 401
    assert client.post(ROOT, json=details(), headers=owner).status_code == 403
    assert client.post(ROOT, json={**details(), "total_cents": 1, "state": "paid"}, headers={}).status_code == 401
    response = client.post(ROOT, json={**details(), "total_cents": 1, "state": "paid"}, headers=write)
    assert response.status_code == 201
    invoice = response.json["invoice"]
    assert invoice["subtotal_cents"] == 18803
    assert invoice["tax_cents"] == 890
    assert invoice["total_cents"] == 18893
    assert invoice["state"] == "draft"
    endpoint = ROOT + "/" + invoice["id"]
    assert client.get(endpoint).status_code == 401
    read = client.get(endpoint, headers=owner)
    assert "no-store" in read.headers["Cache-Control"]
    assert read.json["invoice"]["notes"] == "<b>Literal text</b>"
    assert client.get(ROOT, headers=owner).json["invoices"][0]["id"] == invoice["id"]
    assert client.put(endpoint, json={**details(), "notes": "Edited"}, headers=write).status_code == 200
    assert client.post(endpoint + "/status", json={"state": "paid"}, headers=write).status_code == 409
    issued = client.post(endpoint + "/status", json={"state": "unpaid"}, headers=write)
    assert issued.json["invoice"]["number"] == invoice["number"]
    assert client.put(endpoint, json=details(), headers=write).status_code == 409
    assert client.post(endpoint + "/status", json={"state": "paid"}, headers=owner).status_code == 403
    assert client.post(endpoint + "/status", json={"state": "paid"}, headers=write).json["invoice"]["state"] == "paid"


def test_bad_amounts_and_menu():
    app = make_app()
    client = app.test_client()
    write = {"X-Owner":"test", "X-CSRF-Token":"test-token"}
    for change in ({"discount": "1000"}, {"due_date": "2026-01-01"}, {"tax_rate": "NaN"},
                   {"shipping": "-0.01"}, {"customer_email": "a@b.com\r\nBcc:evil@example.com"},
                   {"items": [{"description": "x", "quantity": "1.011", "unit_price": "1"}]}):
        assert client.post(ROOT, json={**details(), **change}, headers=write).status_code == 400
    assert normalize_invoice(details())["total_cents"] == 18893
    page = (Path(__file__).resolve().parents[1] / "demo/index.html").read_text()
    assert 'href="/static/create-invoice.html"' in page.split('>Workflows</summary>',1)[0]
    assert client.get("/static/create-invoice.html").status_code == 200
