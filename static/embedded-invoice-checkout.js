'use strict';
(async () => {
  const panel = document.getElementById('embedded-pay');
  if (!panel) return;
  const status = document.getElementById('payment-status');
  const button = document.getElementById('pay-card');
  const cash = document.getElementById('cash-entry');
  const endpoint = location.pathname + '/payment';
  let busy = false, frozen = false, card = null, cardReady = false;
  function controls() {
    button.disabled = !cardReady || busy || frozen;
    cash.inert = busy || frozen;
  }
  async function submit(token) {
    if (frozen) return;
    try {
      const response = await fetch(endpoint, {method:'POST', credentials:'omit', cache:'no-store',
        headers:{'Content-Type':'application/json'}, body:JSON.stringify({source:token})});
      const data = await response.json();
      if (data.payment_status === 'paid' || data.payment_status === 'test_paid') {
        frozen = true;
        status.textContent = data.payment_status === 'paid' ? 'Payment received. Thank you.'
          : 'Test payment completed. No real funds were collected.';
      } else if (data.payment_status === 'declined') {
        status.textContent = 'Payment was declined. Check your details or try another payment method.';
      } else {
        frozen = true;
        status.textContent = 'Payment isn’t confirmed. Do not pay again; contact the invoice sender.';
      }
    } catch {
      frozen = true;
      status.textContent = 'Payment isn’t confirmed. Do not pay again; contact the invoice sender.';
    }
    if (frozen) { document.getElementById('card-entry').hidden = true; button.hidden = true; cash.hidden = true; }
  }
  if (!window.Square) { status.textContent = 'Secure checkout couldn’t load. Try refreshing the page.'; return; }
  let payments;
  try { payments = window.Square.payments(panel.dataset.app, panel.dataset.location); }
  catch { status.textContent = 'Secure checkout couldn’t start. Contact the invoice sender.'; return; }
  try {
    card = await payments.card();
    await card.attach('#card-entry');
    cardReady = true;
  } catch { button.hidden = true; }
  controls();
  button.addEventListener('click', async () => {
    if (busy || frozen || !cardReady) return;
    busy = true; controls(); status.textContent = 'Checking your card…';
    try {
      const result = await card.tokenize({
        amount:panel.dataset.amount, currencyCode:'USD', intent:'CHARGE',
        customerInitiated:true, sellerKeyedIn:false, billingContact:{countryCode:'US'}
      });
      if (result.status === 'OK' && result.token) await submit(result.token);
      else status.textContent = 'Check your card details and try again.';
    } catch { status.textContent = 'Couldn’t verify your card details. Try again.'; }
    finally { busy = false; controls(); }
  });
  try {
    const request = payments.paymentRequest({countryCode:'US',currencyCode:'USD',
      total:{amount:panel.dataset.amount,label:'Invoice total',pending:false}});
    const option = await payments.cashAppPay(request, {redirectURL:location.origin+location.pathname,
      referenceId:panel.dataset.reference});
    option.addEventListener('ontokenization', async event => {
      if (busy || frozen) return;
      const result = event.detail?.tokenResult;
      if (result?.status !== 'OK' || !result.token) {
        status.textContent = 'Cash App Pay wasn’t approved.'; return;
      }
      busy = true; controls(); status.textContent = 'Confirming your Cash App payment…';
      try { await submit(result.token); }
      finally { busy = false; controls(); }
    });
    await option.attach('#cash-entry');
    if (!busy && !frozen) status.textContent = 'Choose card or Cash App Pay.';
  } catch {
    if (!busy && !frozen) status.textContent = cardReady
      ? 'You can pay by card. Cash App Pay isn’t available here.'
      : 'Secure payment options are unavailable. Contact the invoice sender.';
  }
})();
