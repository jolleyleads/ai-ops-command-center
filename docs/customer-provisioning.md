# Invoice-to-workspace control plane

This is a gated first stage, not a live checkout or a Render provisioning worker. The public invoice page cannot mark itself paid, access a workspace, or create hosting. No provider credentials, account data, example bank details, or customer secrets belong in the repository.

## Implemented

- The server registers an activation invoice for USD 499.99; the separately advertised monthly price remains USD 99.99. A customer's browser cannot set either price or report a valid payment.
- Enable the public registration path only on the canonical billing origin. The customer receives an opaque reference; access to invoice status also requires a separate token.
- A trusted finance operation may verify an exact, actually settled payment already confirmed by the owner or by an authenticated payment-provider integration. An exact retry returns the same job. The same reference cannot activate multiple invoices.
- Each verified invoice yields one queued plan with distinct names for a fresh Render Postgres instance, web service, and inbound/follow-up jobs. All of this is a database operation, not a paid Render API action.
- Leave AUTOMAKE_INVOICE_QUEUE_ENABLED unset for the existing email-only invoice page. The finance API additionally requires a dedicated random token of at least 32 characters; it is not a public proof of payment or a bank connector.

## Before turning on provisioning

1. Decide what constitutes settled ACH: owner records confirmed bank deposits, or a specific payment provider supplies authenticated settlement events that are matched to the generated reference, USD, and exact amount. A buyer's success redirect, screenshot or uploaded receipt is insufficient. The enqueue code does not process recurring renewals.
2. Implement and dry-run a worker with Render workspace-scoped access. Reserve and reconcile unique resource names before retrying an uncertain provider result. Save only resource IDs, stage, and safe failure codes in the controller; never save or log Render/database/OAuth secrets in invoices. Reconcile partial setups rather than creating duplicate paid services. Use a runtime budget/allowlist before enabling real resource creation.
3. Provision a fresh Render Postgres database in the same region as the client's new instance. Give the app and that client's own scheduled jobs only that database's internal URL and fresh service secrets. Do not clone production data, environment groups, account grants, or operator tokens.
4. Before any customer sees the connect page: restrict Google consent initiation and callback to the authorized customer login and browser session, verify that the connected mailbox matches the permitted customer, register a supported OAuth callback, and test two distinct clients. A copy of the current shared Google connection cannot safely be used as a multi-client connection. Configure the customer's sender identity and prevent the owner instance's address from appearing in the client's personalized sender signature.
5. Verify readiness, send controls, Google connect permissions, and that each client can only see their own data and calendar. Enable any automated outreach separately only after setup and the existing user authorization checks.
6. Only expose a workspace link when ready. Add a notification only with the authorized destination and verified successful setup. Keep billing approval, connection approval and outreach approval independent.

## Manual Chime confirmation pilot

On the canonical site, an owner-signed-in browser can open `/operator/billing` once invoice registration is enabled. It lists the last 100 invoice requests. Enter the actual cleared USD amount in cents and the unique Chime transaction reference, then check the settlement confirmation and choose **Mark Paid**. The form is restricted to an owner browser session and protected by same-origin and CSRF checks. Only the reference hash is persisted, and confirming the same payment again does not create a second queue entry.

The customer may still need to send the created invoice reference to request payment instructions. Do not market this stage as automatic onboarding: a queued record does not provision hosting, start outreach, collect recurring fees, or provide a Google connection link.

## Isolated Google sign-in draft

The controller can reuse a single authorized Google callback; it verifies signed,
short-lived customer routing state and redirects only to the canonical address
of a verified provisioned service. It does not exchange a customer authorization
code or store that customer's Google grant. The isolated app keeps its own
session, verifies PKCE, nonce, verified invoice email, and Google subject, and
saves the Gmail/Calendar grant to its own database. The connection never falls
back to the owner's Google token. Each customer instance receives a distinct
derived routing key; only the controller holds the broker master key.

This code does not provision or designate any real service as ready. A provisioner
must prove that a fresh service and database belong to the invoice, then set
`verified_customer_web_url` and the ready state. Confirm the Google client is
approved for the needed Gmail/Calendar permissions and that its existing
registered callback is used. Test with separate dummy Google accounts before
enabling onboarding. Do not clone the primary instance's database URL, operator
or cron token, OAuth grants, provider keys, or environment groups.

## Render setup worker draft

`python -m scripts.provision_customer` is intended for a separate Render job with
the control-plane Postgres connection and a workspace-scoped Render credential
saved as `AUTOMAKE_PROVISIONER_RENDER_KEY`. It is disabled unless explicitly
enabled and given the permitted workspace, isolated Render environment, tested
release SHA, Google callback/key, externally approved Google client, and a
maximum number of workspaces. It stages the database and web service one at a
time, never retries an uncertain paid request, and releases the setup link only
after checking the app deployment and verifying that its database has the
expected isolated name. Uncertain creates stop for manual Render reconciliation.

The rollout intentionally does not create customer outreach cron jobs or send
customer email. New customer instances block sending and Calendar writes until
separately enabled. Validate the worker against a dedicated test environment and
a Google test customer before enabling the live job; no secrets or paid service
IDs should be committed to the repository.
