from pathlib import Path

from flask import Flask, request
from flask_sqlalchemy import SQLAlchemy

from src.owner_invoices import ROOT, normalize_invoice, register_owner_invoices


def make_app():
    app = Flask(__name__, static_folder=str(Path(__file__).resolve().parents[1] / "static"),
                template_folder=str(Path(__file__).resolve().parents[1] / "templates"))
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



def test_native_share_without_processor(monkeypatch):
    from src import square_invoice_checkout as square
    monkeypatch.setattr(square,"config",lambda:None)
    client=make_app().test_client()
    write={"X-Owner":"test","X-CSRF-Token":"test-token"}
    draft=client.post(ROOT,json=details(),headers=write).json["invoice"]
    endpoint=ROOT+"/"+draft["id"]
    assert client.post(endpoint+"/checkout",json={},headers=write).status_code==409
    assert client.post(endpoint+"/status",json={"state":"unpaid"},headers=write).status_code==200
    assert client.post(endpoint+"/checkout",json={},headers={}).status_code==401
    result=client.post(endpoint+"/checkout",json={},headers=write).json["invoice"]
    link=result["checkout_path"]
    assert client.post(endpoint+"/checkout",json={},headers=write).json["invoice"]["checkout_path"]==link
    page=client.get(link)
    assert page.status_code==200 and b"Workflow setup" in page.data and b"188.93" in page.data
    assert b"billing@example.com" not in page.data and b"Sample Electric" not in page.data
    assert b"online payments" in page.data.lower() and b"square.js" not in page.data
    assert "no-store" in page.headers["Cache-Control"] and page.headers["Referrer-Policy"]=="no-referrer"
    assert client.get("/pay/invoice/"+"X"*32).status_code==404
    assert client.post(endpoint+"/status",json={"state":"void"},headers=write).status_code==200
    assert client.get(link).status_code==404


def test_embedded_payments_match_total_and_do_not_duplicate(monkeypatch):
    from src import square_invoice_checkout as square
    cfg=square.SquareConfig("fake-secret","sq0idp-test","LOCATION","production")
    monkeypatch.setattr(square,"config",lambda:cfg)
    client=make_app().test_client()
    write={"X-Owner":"test","X-CSRF-Token":"test-token"}
    headers={"Origin":"https://localhost"}
    invoice=client.post(ROOT,json=details(),headers=write).json["invoice"]
    endpoint=ROOT+"/"+invoice["id"]
    client.post(endpoint+"/status",json={"state":"unpaid"},headers=write)
    link=client.post(endpoint+"/checkout",json={},headers=write).json["invoice"]["checkout_path"]
    page=client.get(link)
    assert b"https://web.squarecdn.com/v1/square.js" in page.data
    assert b"fake-secret" not in page.data and b"card-entry" in page.data and b"cash-entry" in page.data
    assert "frame-src https://web.squarecdn.com" in page.headers["Content-Security-Policy"]
    status={"value":"unknown"}; calls=[]

    def payment(**args):
        return {"id":"payment-1","status":status["value"],"location_id":cfg.location,
                "reference_id":invoice["id"],"amount_money":{"amount":18893,"currency":"USD"}}

    def processor(config, **args):
        assert config==cfg and args["cents"]==18893 and args["invoice_id"]==invoice["id"]
        calls.append(args["key"])
        if status["value"]=="unknown":
            raise square.SquareUnavailable()
        return payment()

    monkeypatch.setattr(square,"create",processor)
    monkeypatch.setattr(square,"retrieve",lambda config,payment_id:payment())
    endpoint_payment=link+"/payment"
    body={"source":"cnon:synthetic"}
    assert client.post(endpoint_payment,json=body).status_code==403
    assert client.post(endpoint_payment,json={**body,"amount":1},headers=headers).status_code==400
    assert client.post(endpoint_payment,json=body,headers=headers).status_code==502
    assert client.post(endpoint_payment,json={"source":"different-token"},headers=headers).status_code==409
    assert client.post(endpoint+"/status",json={"state":"paid"},headers=write).status_code==409
    status["value"]="PENDING"
    assert client.post(endpoint_payment,json=body,headers=headers).status_code==202
    assert len(calls)==2 and calls[0]==calls[1]
    assert client.post(endpoint_payment,json=body,headers=headers).status_code==409
    status["value"]="COMPLETED"
    assert client.post(endpoint+"/checkout/check",json={},headers=write).json["invoice"]["state"]=="paid"
    assert client.post(endpoint_payment,json={"source":"different-token"},headers=headers).json["payment_status"]=="paid"
    assert b"Payment received" in client.get(link).data
    assert len(calls)==2


def test_live_credentials_require_explicit_enable(monkeypatch):
    from src import square_invoice_checkout as square
    monkeypatch.setenv("AUTOMAKE_SQUARE_ACCESS_TOKEN","fake-secret")
    monkeypatch.setenv("AUTOMAKE_SQUARE_APP_ID","sq0idp-example")
    monkeypatch.setenv("AUTOMAKE_SQUARE_LOCATION_ID","LOC123")
    monkeypatch.setenv("AUTOMAKE_SQUARE_MODE","production")
    monkeypatch.delenv("AUTOMAKE_SQUARE_LIVE_ENABLED",raising=False)
    assert square.config() is None
    monkeypatch.setenv("AUTOMAKE_SQUARE_LIVE_ENABLED","true")
    assert square.config().mode=="production"
