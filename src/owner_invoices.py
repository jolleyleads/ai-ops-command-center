"""Owner-only USD invoices, independent of customer payment and provisioning."""
from datetime import date, datetime, timezone
import re
from uuid import uuid4
from secrets import token_urlsafe

from flask import jsonify, request, render_template, url_for
from sqlalchemy import update
from sqlalchemy.exc import SQLAlchemyError

from src import square_invoice_checkout as square

ROOT = "/api/operator/invoices"


def payment_database_supported(db):
    # Owner state transitions and reconciliation lock the invoice row. SQLite
    # silently ignores FOR UPDATE; never expose a payment form on that backend.
    return db.session.get_bind().dialect.name == "postgresql"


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
        payment_id = db.Column(db.String(192), unique=True)
        mode = db.Column(db.String(12))
        location = db.Column(db.String(100))
        attempt_id = db.Column(db.String(32))
        token_digest = db.Column(db.String(64))
        attempts = db.Column(db.Integer, nullable=False, default=0)
        attempted_at = db.Column(db.DateTime)
        test_paid = db.Column(db.Boolean, nullable=False, default=False)

    def payment_config():
        cfg = square.config()
        return cfg if cfg and payment_database_supported(db) else None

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
            base = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none';"
            cfg = payment_config()
            response.headers["Content-Security-Policy"] = (
                f"{base} script-src 'self' {cfg.cdn}; frame-src {cfg.cdn}; "
                f"connect-src 'self' {cfg.cdn} {cfg.pci} https://o160250.ingest.sentry.io; "
                f"style-src 'self' 'unsafe-inline' {cfg.cdn}; img-src 'self' data: {cfg.cdn}; "
                "font-src https://square-fonts-production-f.squarecdn.com https://d1g145x70srn7h.cloudfront.net;"
                if cfg else base + " style-src 'self';")
        return response

    def serialize(row):
        checkout = db.session.get(InvoiceCheckout, row.id)
        cfg = payment_config()
        path = (url_for("public_service_invoice", token=checkout.public_token)
                if checkout else None)
        return dict(id=row.id, number=row.number, state=row.state, checkout_path=path,
                    checkout_started=bool(checkout and checkout.attempt_id),
                    checkout_mode=cfg.mode if cfg else None,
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
            cfg = payment_config()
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
        checkout = db.session.get(InvoiceCheckout, row.id)
        if target in {"paid", "void"} and checkout and checkout.attempt_id:
            return error("This invoice has a Square checkout. Check Square before changing its payment status.", 409)
        row.state = target
        db.session.commit()
        return jsonify(invoice=serialize(row))


    @app.post(ROOT + "/<invoice_id>/checkout")
    def owner_invoice_checkout(invoice_id):
        row = OwnerInvoice.query.filter_by(id=invoice_id).with_for_update().first()
        if not row:
            return error("Invoice not found.", 404)
        if row.state != "unpaid":
            return error("Issue the invoice before sharing it.", 409)
        if not db.session.get(InvoiceCheckout, row.id):
            db.session.add(InvoiceCheckout(invoice_id=row.id, public_token=token_urlsafe(24)))
            db.session.commit()
        return jsonify(invoice=serialize(row))

    def get_shared(token, lock=False):
        if not re.fullmatch(r"[A-Za-z0-9_-]{32}", token):
            return None, None
        share = InvoiceCheckout.query.filter_by(public_token=token).first()
        if not share:
            return None, None
        q = OwnerInvoice.query.filter_by(id=share.invoice_id)
        row = (q.with_for_update() if lock else q).first()
        if lock:
            db.session.refresh(share)
        return (row, share) if row and row.state in {"unpaid", "paid"} else (None, None)

    def merchant_matches(cfg, share):
        return cfg and (not share.mode or (cfg.mode == share.mode and cfg.location == share.location))

    def store_result(row, share, cfg, payment):
        status = payment.get("status")
        if (not square.matches(payment, cfg, row.id, row.details["total_cents"])
                or (share.payment_id and share.payment_id != payment["id"])):
            return error("Payment is not confirmed. Do not pay again; contact the invoice sender.", 409)
        if status in {"FAILED", "CANCELED"}:
            share.attempt_id = share.token_digest = share.payment_id = None
            db.session.commit()
            return jsonify(payment_status="declined"), 200
        share.payment_id = payment["id"]
        if status == "COMPLETED":
            if cfg.mode == "production":
                row.state = "paid"
            else:
                share.test_paid = True
            db.session.commit()
            return jsonify(payment_status="paid" if cfg.mode == "production" else "test_paid"), 200
        db.session.commit()
        return jsonify(payment_status="pending"), 202

    @app.post(ROOT + "/<invoice_id>/checkout/check")
    def owner_invoice_check_checkout(invoice_id):
        row = OwnerInvoice.query.filter_by(id=invoice_id).with_for_update().first()
        share = db.session.get(InvoiceCheckout, invoice_id)
        if not row or not share:
            return error("Invoice link not found.", 404)
        cfg = payment_config()
        if row.state == "unpaid" and share.attempt_id:
            if not merchant_matches(cfg, share) or not share.payment_id:
                return error("An attempt needs review in the Square dashboard. Do not ask the customer to pay again.", 409)
            try:
                result, code = store_result(row, share, cfg, square.retrieve(cfg, share.payment_id))
            except square.SquareUnavailable:
                return error("Square did not confirm payment. Try checking again.", 502)
            if code >= 400:
                return result, code
        return jsonify(invoice=serialize(row), sandbox_payment=share.test_paid)

    @app.get("/pay/invoice/<token>")
    def public_service_invoice(token):
        row, share = get_shared(token)
        if not row:
            return error("Invoice link not found.", 404)
        d, cfg = row.details, payment_config()
        eligible = row.state == "unpaid" and merchant_matches(cfg, share) and 100 <= d["total_cents"] <= 5000000
        return render_template("service_invoice_checkout.html", number=row.number, status=row.state,
                               business=d["business_name"], due=d["due_date"], items=d["items"],
                               totals=[("Subtotal", d["subtotal_cents"]), ("Discount", -d["discount_cents"]),
                                       ("Tax", d["tax_cents"]), ("Shipping", d["shipping_cents"])],
                               total=d["total_cents"], sandbox=bool(cfg and cfg.mode == "sandbox"),
                               test_paid=share.test_paid, pending=bool(share.attempt_id),
                               cfg=cfg if eligible and not share.test_paid and not share.attempt_id else None)

    @app.post("/pay/invoice/<token>/payment")
    def public_service_invoice_payment(token):
        origin = request.headers.get("Origin", "")
        if origin != "https://" + request.host:
            return error("Open the original invoice link to pay.", 403)
        if not request.is_json or not request.content_length or request.content_length > 4096:
            return error("Invalid payment request.", 400)
        data = request.get_json(silent=True)
        source = data.get("source") if isinstance(data, dict) and set(data) == {"source"} else None
        if not isinstance(source, str) or not re.fullmatch(r"[A-Za-z0-9._=+:/-]{8,1500}", source):
            return error("Enter your payment details using the secure payment form.", 400)
        row, share = get_shared(token, lock=True)
        if not row:
            return error("Invoice link not found.", 404)
        if row.state == "paid":
            return jsonify(payment_status="paid")
        if share.test_paid:
            return jsonify(payment_status="test_paid")
        cfg, cents = payment_config(), row.details["total_cents"]
        if not merchant_matches(cfg, share) or not 100 <= cents <= 5000000:
            return error("Online payment is unavailable. Contact the invoice sender.", 503)

        # No replay after a submission, including after a crash or timeout. An
        # actor must reconcile an unknown result rather than risk a second charge.
        if share.attempt_id:
            return error("A payment is already being checked. Do not pay again; contact the invoice sender.", 409)
        if share.attempts >= 8:
            return error("Too many attempts. Contact the invoice sender.", 429)
        key, invoice_id, invoice_number = uuid4().hex, row.id, row.number
        try:
            claim = db.session.execute(
                update(InvoiceCheckout)
                .where(InvoiceCheckout.invoice_id == invoice_id,
                       InvoiceCheckout.attempt_id.is_(None), InvoiceCheckout.payment_id.is_(None),
                       InvoiceCheckout.test_paid.is_(False), InvoiceCheckout.attempts < 8)
                .values(attempt_id=key, attempts=InvoiceCheckout.attempts + 1,
                        attempted_at=datetime.now(timezone.utc).replace(tzinfo=None),
                        mode=cfg.mode, location=cfg.location)
                .execution_options(synchronize_session=False)
            )
            if claim.rowcount != 1:
                db.session.rollback()
                return error("Payment state changed. Do not pay again; contact the invoice sender.", 409)
            db.session.commit()  # No processor request unless this claim is durable.
        except SQLAlchemyError:
            db.session.rollback()
            return error("Payment could not be started. Contact the invoice sender.", 503)

        row, share = get_shared(token, lock=True)
        if not row or not share or share.attempt_id != key or row.state != "unpaid":
            return error("Payment state changed. Contact the invoice sender.", 409)
        try:
            return store_result(row, share, cfg, square.create(cfg, key=key, source=source,
                                                                 invoice_id=invoice_id, invoice_number=invoice_number,
                                                                 cents=cents))
        except square.SquareDeclined:
            share.attempt_id = share.token_digest = None
            db.session.commit()
            return jsonify(payment_status="declined"), 200
        except square.SquareUnavailable:
            return error("Payment result isn’t confirmed. Do not pay again; contact the invoice sender.", 502)
