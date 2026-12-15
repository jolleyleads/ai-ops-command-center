# AutoMake invoice checkout setup

This is separate from AutoMake's customer workspace provisioning. The owner issues
an invoice and explicitly creates a link. AutoMake shows an itemized amount on
a private-by-link page (no bill-to name, email, notes or payment instructions);
the payer continues to Square. AutoMake never receives card details or sends an invoice.
Square may restrict which payment methods are shown to a given buyer.

Set these in the corresponding Render service's Environment settings, never in
Git, frontend code, chat, or logs:
 
- `AUTOMAKE_SQUARE_MODE`: explicitly `sandbox` in staging,
  `production` only after testing and confirming the real seller/location.
- `AUTOMAKE_SQUARE_ACCESS_TOKEN`: Square access token for that environment, from
  the authorized seller. This integration uses Orders Read/Write, Payments Write
  (link creation) and Payments Read (confirmation).
- `AUTOMAKE_SQUARE_LOCATION_ID`: the seller's matching USD location ID.

Connect staging first, issue a disposable sandbox invoice and create one link
twice to check that it is reused. Confirm card checkout and the public amount;
Cash App Pay live availability must be verified independently. Sandbox funds do
not mark an invoice paid. In production, check the merchant and location first
and do not share sample charges with customers.

Use **Check payment** in AutoMake to confirm a completed matching Square
payment; a browser redirect, unpaid order, partial payment, or refunded payment
is not sufficient. The current release does not sync automatically, process refunds,
or cancel Square checkout links. To cancel or refund one, use Square support or
the seller's approved operational process. After a link attempt begins, the local
manual Paid/Void options are disabled. If Square times out, retry the same
request within 30 minutes; do not create a replacement invoice until the seller
confirms the original checkout/payment status.
