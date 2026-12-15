"""Owner-only USD invoices, independent of customer payment and provisioning."""
from datetime import date, datetime, timezone
import re
from uuid import uuid4

from flask import jsonify, request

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
        if request.path == ROOT or request.path.startswith(ROOT + "/"):
            response.headers["Cache-Control"] = "private, no-store"
            response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    def serialize(row):
        return dict(id=row.id, number=row.number, state=row.state, **row.details)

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
            return jsonify(csrf_token=csrf_token(), invoices=[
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
        row.state = target
        db.session.commit()
        return jsonify(invoice=serialize(row))
