# AutoMake embedded invoice payments

The AutoMake owner issues a USD invoice and copies a private-by-link itemized
invoice. No customer name, email, private note, or payment instructions appear
on that page. Without a configured merchant, the link is view-only. With a
configured merchant, Square handles card fields and Cash App Pay on the AutoMake
page; Cash App can require app approval. AutoMake receives a one-time token,
never the card number. The seller account controls card and Cash App Pay eligibility.

Use PostgreSQL for checkout, including staging. On SQLite or any unsupported database, invoices remain view-only even if processor credentials are configured.

Connect staging to a Square Sandbox account first and verify using Square's test
payment data. Use an isolated staging database: test payment results do not mark
invoices paid or become eligible for a production charge. Set these on the relevant
Render service (not in chat, logs, or Git):

- `AUTOMAKE_SQUARE_MODE=sandbox` for staging.
- `AUTOMAKE_SQUARE_APP_ID` and `AUTOMAKE_SQUARE_LOCATION_ID` for that environment.
- `AUTOMAKE_SQUARE_ACCESS_TOKEN` with Payments Read/Write for that merchant.
- After explicit owner go-live, verify the USD seller/location, map the production
  values, set `AUTOMAKE_SQUARE_MODE=production` and
  `AUTOMAKE_SQUARE_LIVE_ENABLED=true`. Without this last gate, live charges are off.

The app supports online payment for invoice totals $1–$50,000, subject to Square
and payment-method limits. It never charges on page view or link generation.
The server uses the saved amount, USD, the configured location and the unique
invoice reference. A durable, atomic claim allows at most one processor submission for a given attempt. An uncertain submission is not retried; it locks other attempts rather than risking a duplicate charge. For a
pending result with a recorded payment ID, **Check payment** verifies the result
with Square. For an attempt with no confirmed payment ID, look up the invoice
reference in Square before taking further action. Refunds/cancellations are
handled in Square; this release has no refund or automated reconciliation job.
