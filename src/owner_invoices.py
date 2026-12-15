"""Owner-only USD invoices, independent of customer payment and provisioning."""
from datetime import date, datetime, timezone
import re
from uuid import uuid4
from secrets import token_urlsafe

from flask import jsonify, request, render_template, url_for

from src import square_invoice_checkout as square

ROOT = "/api/operator/invoices"


def normalize_invoice(data):
    if not isinstance(data, dict):
        raise ValueError("Enter invoice details.")

    def field(key, size, required=False, container=data):
        value = container.get(key, "")
        if not isinstance(value, str) or len(value.strip()) > size or (required and not value.strip()):
            raise ValueError(f"Check {key.replace('_', ' ')} (up to {size} characters).")
        return value.strip()

    def number(key, digits, container=data):
        value = field(key, digits + 3, True, container)
        if not re.fullmatch(rf"[0-9]{{1,{digits}}}(?:\.[0-9]{{1,2}})?", value):
            raise ValueError(f"Enter a valid {key.replace('_', ' ')} with at most two decimal places.")
        whole, _, frac = value.partition(".")
        return int(whole) * 100 + int(frac.ljust(2, "0"))

    out = {key: field(key, limit, required) for key, limit, required in (
        ("business_name", 120, True), ("customer_name", 120, True),
        ("customer_email", 254, False), ("issue_date", 10, True), ("due_date", 10, False),
        ("notes", 2000, False), ("payment_instructions", 2000, False))}
    if out["customer_email"] and not re.fullmatch(r"[a-zA-Z0-9.!#$%&'*+/=?^_`{|}~+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,63}", out["customer_email"]):
        raise ValueError("Enter a valid customer email address.")
    for key in ("issue_date", "due_date"):
        if out[key]:
            try:
                if date.fromisoformat(out[key]).isoformat() != out[key]:
                    raise ValueError()
            except ValueError:
                raise ValueError(f"Enter a valid {key.replace('_', ' ')}.") from None
    if out["due_date"] and out["due_date"] < out["issue_date"]:
        raise ValueError("Due date cannot be before the invoice date.")
    items = data.get("items")
    if not isinstance(items, list) or not 1 <= len(items) <= 25:
        raise ValueError("Add 1 to 25 line items.")
    out["items"] = []
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Check line item details.")
        quantity = number("quantity", 4, item)
        price = number("unit_price", 6, item)
        if not quantity:
            raise ValueError("Quantity must be greater than zero.")
        out["items"].append(dict(description=field("description", 200, True, item),
                                 quantity=item["quantity"].strip(), unit_price=item["unit_price"].strip(),
                                 amount_cents=(quantity * price + 50) // 100))
    subtotal = sum(item["amount_cents"] for item in out["items"])
    discount = number("discount", 8)
    shipping = number("shipping", 6)
    rate = number("tax_rate", 3)
    if discount > subtotal or rate > 10000:
        raise ValueError("Discount cannot exceed the subtotal, and tax cannot exceed 100%.")
    tax = ((subtotal - discount) * rate + 5000) // 10000
    out.update(discount=field("discount", 11), shipping=field("shipping", 9), tax_rate=field("tax_rate", 6),
               subtotal_cents=subtotal, discount_cents=discount, tax_cents=tax,
               shipping_cents=shipping, total_cents=subtotal - discount + tax + shipping)
    return out


def register_owner_invoices(app, db, *, owner_session, csrf_token, csrf_ok):
    class OwnerInvoice(db.Model):
        __tablename__ = "owner_service_invoice"
        id = db.Column(db.String(32), primary_key=True)
        number = db.Column(db.String(24), nullable=False, unique=True)
        state = db.Column(db.String(12), nullable=False)
        details = db.Column(db.JSON, nullable=False)
        created = db.Column(db.DateTime(timezone=True), nullable=False)

    class InvoiceCheckout(db.Model):
        __tablename__ = "owner_service_invoice_checkout"
        invoice_id = db.Column(db.String(32), db.ForeignKey(OwnerInvoice.id), primary_key=True)
        public_token = db.Column(db.String(40), nullable=False, unique=True)
        square_url = db.Column(db.String(2048))
        order_id = db.Column(db.String(192), unique=True)
        mode = db.Column(db.String(12), nullable=False)
        location = db.Column(db.String(100), nullable=False)
        created = db.Column(db.DateTime, nullable=False)

    def error(message, status):
        return jsonify(error=message), status

    @app.before_request
    def private_invoice_gate():
        if request.path != ROOT and not request.path.startswith(ROOT + "/"):
            return None
        if not owner_session():
            return error("Sign in to your AutoMake owner workspace.", 401)
        if request.method in {"POST", "PUT"}:
            if not csrf_ok():
                return error("Refresh Create Invoice and try again.", 403)
            if not request.content_length or request.content_length > 65536:
                return error("Invoice details are missing or too large.", 413)
        return None

    @app.after_request
    def private_invoice_cache(response):
        if request.path == ROOT or request.path.startswith(ROOT + "/") or request.path.startswith("/pay/invoice/"):
            response.headers["Cache-Control"] = "private, no-store"
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["Referrer-Policy"] = "no-referrer"
        if request.path.startswith("/pay/invoice/"):
            response.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
            response.headers["Content-Security-Policy"] = "default-src 'none'; style-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
        return response

    def serialize(row):
        checkout = db.session.get(InvoiceCheckout, row.id)
        path = (url_for("public_service_invoice", token=checkout.public_token)
                if checkout and checkout.square_url else None)
        return dict(id=row.id, number=row.number, state=row.state, checkout_path=path,
                    checkout_started=checkout is not None, checkout_mode=checkout.mode if checkout else None,
                    **row.details)

    def save(row, data, create=False):
        try:
            row.details = normalize_invoice(data)
        except ValueError as exc:
            return error(str(exc), 400)
        if create:
            db.session.add(row)
        db.session.commit()
        return jsonify(invoice=serialize(row)), 201 if create else 200

    @app.route(ROOT, methods=["GET", "POST"])
    def owner_invoice_index():
        if request.method == "GET":
            rows = OwnerInvoice.query.order_by(OwnerInvoice.created.desc(), OwnerInvoice.id.desc()).limit(250).all()
            cfg = square.config()
            return jsonify(csrf_token=csrf_token(), checkout_mode=cfg.mode if cfg else None, invoices=[
                dict(id=r.id, number=r.number, state=r.state, customer_name=r.details["customer_name"],
                     total_cents=r.details["total_cents"]) for r in rows])
        now, key = datetime.now(timezone.utc), uuid4().hex
        return save(OwnerInvoice(id=key, number=f"AM-{now:%y%m%d}-{key[:10].upper()}",
                                 state="draft", created=now), request.get_json(silent=True), True)

    @app.route(ROOT + "/<invoice_id>", methods=["GET", "PUT"])
    def owner_invoice_detail(invoice_id):
        if request.method == "GET":
            row = db.session.get(OwnerInvoice, invoice_id)
        else:
            row = OwnerInvoice.query.filter_by(id=invoice_id).with_for_update().first()
        if not row:
            return error("Invoice not found.", 404)
        if request.method == "GET":
            return jsonify(invoice=serialize(row))
        if row.state != "draft":
            return error("Issued invoices cannot be edited.", 409)
        return save(row, request.get_json(silent=True))

    @app.post(ROOT + "/<invoice_id>/status")
    def owner_invoice_set_status(invoice_id):
        row = OwnerInvoice.query.filter_by(id=invoice_id).with_for_update().first()
        if not row:
            return error("Invoice not found.", 404)
        data = request.get_json(silent=True)
        target = data.get("state") if isinstance(data, dict) else None
        allowed = {"draft": ("unpaid",), "unpaid": ("paid", "void"), "paid": (), "void": ()}
        if target not in allowed[row.state]:
            return error("That status change is unavailable.", 409)
        if target == "unpaid" and row.details["total_cents"] <= 0:
            return error("Enter a positive total before issuing.", 400)
        if target in {"paid", "void"} and db.session.get(InvoiceCheckout, row.id):
            return error("This invoice has a Square checkout. Check Square before changing its payment status.", 409)
        row.state = target
        db.session.commit()
        return jsonify(invoice=serialize(row))

    def checkout_for(invoice_id, action):
        row = OwnerInvoice.query.filter_by(id=invoice_id).with_for_update().first()
        if not row:
            return error("Invoice not found.", 404)
        if row.state != "unpaid":
            return error("Only an issued, unpaid invoice can use checkout.", 409)
        cfg = square.config()
        if not cfg:
            return error("Connect a Square seller account before creating or checking a payment link.", 503)

        checkout = db.session.get(InvoiceCheckout, row.id)
        if checkout and (checkout.mode != cfg.mode or checkout.location != cfg.location):
            return error("The linked Square location or environment has changed.", 409)
        if action == "create":
            if checkout and checkout.square_url:
                return jsonify(invoice=serialize(row))
            if not checkout:
                # Persist the attempt first so a timeout cannot permit manual pay/void or a replacement link.
                checkout = InvoiceCheckout(invoice_id=row.id, public_token=token_urlsafe(24),
                                           mode=cfg.mode, location=cfg.location,
                                           created=datetime.now(timezone.utc).replace(tzinfo=None))
                db.session.add(checkout)
                db.session.commit()
                row = OwnerInvoice.query.filter_by(id=invoice_id).with_for_update().one()
                checkout = db.session.get(InvoiceCheckout, invoice_id)
                if checkout.square_url:
                    return jsonify(invoice=serialize(row))
            elapsed = datetime.now(timezone.utc).replace(tzinfo=None) - checkout.created
            if elapsed.total_seconds() > 1800:
                return error("This checkout attempt was not confirmed. Check Square before trying again.", 409)
            try:
                url, order_id = square.create(cfg, row.id, row.number, row.details["total_cents"])
            except square.SquareUnavailable:
                return error("Square did not confirm a checkout link. No new link is available yet.", 502)
            checkout.square_url, checkout.order_id = url, order_id
            db.session.commit()
            return jsonify(invoice=serialize(row))
        if not checkout or not checkout.order_id:
            return error("Create and confirm a payment link first.", 409)
        try:
            confirmed = square.paid(cfg, checkout.order_id, row.details["total_cents"])
        except square.SquareUnavailable:
            return error("Square did not confirm the payment status. Try checking again.", 502)
        if confirmed and cfg.mode == "production":
            row.state = "paid"
            db.session.commit()
        return jsonify(invoice=serialize(row), sandbox_payment=confirmed and cfg.mode == "sandbox")

    @app.post(ROOT + "/<invoice_id>/checkout")
    def owner_invoice_checkout(invoice_id):
        return checkout_for(invoice_id, "create")

    @app.post(ROOT + "/<invoice_id>/checkout/check")
    def owner_invoice_check_checkout(invoice_id):
        return checkout_for(invoice_id, "check")

    @app.get("/pay/invoice/<token>")
    def public_service_invoice(token):
        if not re.fullmatch(r"[A-Za-z0-9_-]{32}", token):
            return error("Invoice link not found.", 404)
        checkout = InvoiceCheckout.query.filter_by(public_token=token).first()
        if not checkout or not checkout.square_url:
            return error("Invoice link not found.", 404)
        row = db.session.get(OwnerInvoice, checkout.invoice_id)
        if not row or row.state not in {"unpaid", "paid"}:
            return error("Invoice link not found.", 404)
        d = row.details
        return render_template("service_invoice_checkout.html", number=row.number, status=row.state,
                               business=d["business_name"], due=d["due_date"], items=d["items"],
                               totals=[("Subtotal", d["subtotal_cents"]), ("Discount", -d["discount_cents"]),
                                       ("Tax", d["tax_cents"]), ("Shipping", d["shipping_cents"])],
                               total=d["total_cents"], sandbox=checkout.mode == "sandbox",
                               url=checkout.square_url if row.state == "unpaid" and
                               square.valid_checkout_url(checkout.square_url, checkout.mode) else None)
