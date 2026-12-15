'use strict';
const root = '/api/operator/invoices';
const el = id => document.getElementById(id);
const form = el('editor'), inputs = form.elements, items = el('items');
const money = cents => new Intl.NumberFormat('en-US', {style:'currency',currency:'USD'}).format(cents / 100);
const keys = ['business_name','customer_name','customer_email','issue_date','due_date','discount','tax_rate','shipping','notes','payment_instructions'];
let csrf = '', current = null, busy = false, dirty = false, checkoutMode = null;
function report(message, error = false) {
  el('status').textContent = message; el('status').dataset.error = String(error);
}
async function api(path = '', method = 'GET', data) {
  const res = await fetch(root + path, {method, credentials:'same-origin', cache:'no-store',
    headers: method === 'GET' ? {} : {'X-CSRF-Token':csrf, 'Content-Type':'application/json'},
    body: data === undefined ? undefined : JSON.stringify(data)});
  const reply = await res.json();
  if (!res.ok) throw new Error(reply.error || 'Please try again.');
  return reply;
}
function node(tag, value) {
  const n = document.createElement(tag); n.textContent = value || ''; return n;
}
function addItem(item = {description:'', quantity:'1', unit_price:''}) {
  const row = node('div'); row.className = 'line-item';
  for (const [key, label, max] of [['description','Item or service',200],['quantity','Quantity',7],['unit_price','Price ($)',9]]) {
    const holder = node('label',label), input = node('input');
    input.dataset.key = key; input.value = item[key]; input.required = true; input.maxLength = max;
    if (key !== 'description') input.inputMode = 'decimal';
    holder.append(input); row.append(holder);
  }
  const del = node('button','×'); del.type = 'button'; del.className = 'secondary';
  del.setAttribute('aria-label','Remove line item');
  del.addEventListener('click', () => {
    if(items.children.length === 1) return;
    row.remove(); dirty = true; render();
  });
  row.append(del); items.append(row);
}
function payload() {
  const data = Object.fromEntries(keys.map(key => [key,inputs[key].value.trim()]));
  data.items = Array.from(items.children, row =>
    Object.fromEntries(Array.from(row.querySelectorAll('input'), input => [input.dataset.key,input.value.trim()])));
  return data;
}
function previewMath(data) {
  const fixed = (s, digits) => {
    if (!new RegExp('^[0-9]{1,' + digits + '}(?:\\.[0-9]{1,2})?$').test(s)) return 0;
    const [whole, fraction = ''] = s.split('.');
    return Number(whole) * 100 + Number(fraction.padEnd(2,'0'));
  };
  const lines = data.items.map(x => ({...x, amount_cents:Math.floor((fixed(x.quantity,4) * fixed(x.unit_price,6) + 50) / 100)}));
  const subtotal = lines.reduce((sum, x) => sum + x.amount_cents,0);
  const discount = fixed(data.discount,8), shipping = fixed(data.shipping,6);
  const tax = Math.floor(((subtotal-discount) * fixed(data.tax_rate,3) + 5000) / 10000);
  return {...data, items:lines,subtotal_cents:subtotal,discount_cents:discount,shipping_cents:shipping,
    tax_cents:tax,total_cents:subtotal-discount+shipping+tax};
}
function render() {
  const state = current?.state || 'draft', editable = state === 'draft';
  const d = current && !dirty ? current : previewMath(payload());
  const put = (id, value) => { el(id).textContent = value; };
  put('state',state); put('p-number',current?.number || 'Number assigned on save');
  put('p-business',d.business_name || 'Your business'); put('p-customer',d.customer_name || 'Customer name');
  put('p-email',d.customer_email); put('p-dates',[d.issue_date && 'Issued: '+d.issue_date,d.due_date && 'Due: '+d.due_date].filter(Boolean).join('  ·  '));
  el('p-items').replaceChildren(...d.items.map(x => {
    const row = node('tr');
    row.append(node('td',x.description || 'Item or service'),node('td',x.quantity+' × '+money(Math.round((Number(x.unit_price)||0)*100))),
      node('td',money(x.amount_cents))); return row;
  }));
  for (const key of ['subtotal','discount','tax','shipping','total']) put('p-'+key,money(d[key+'_cents']));
  put('p-note',d.notes); el('p-note-block').hidden = !d.notes;
  put('p-payment',d.payment_instructions); el('p-payment-block').hidden = !d.payment_instructions;
  el('fields').disabled = busy || !editable; el('save').hidden = !editable; el('issue').hidden = !editable;
  el('paid').hidden = state !== 'unpaid' || !!current?.checkout_started;
  el('void').hidden = state !== 'unpaid' || !!current?.checkout_started;
  const payUrl = current?.checkout_path && /^\/pay\/invoice\/[A-Za-z0-9_-]{32}$/.test(current.checkout_path)
    ? new URL(current.checkout_path, window.location.origin).href : '';
  el('checkout').hidden = state !== 'unpaid' && !(state === 'paid' && payUrl);
  el('checkout-help').textContent = payUrl
    ? (checkoutMode === 'sandbox' ? 'Test checkout only. It does not accept real payments.' : checkoutMode === 'production' ? 'Share only with your customer. Payment happens on the AutoMake invoice page.' : 'View-only until online payments are enabled. Share only with your customer.')
    : checkoutMode
      ? (current?.checkout_started ? 'Square hasn’t confirmed a link yet. Retry to check the same request.' : 'Create an AutoMake link for the exact invoice total. Nothing is sent automatically.')
      : 'Online payments are off. You can copy a view-only invoice link or use a PDF.';
  el('create-link').textContent = checkoutMode ? 'Create payment link' : 'Create invoice link';
  el('create-link').hidden = state !== 'unpaid' || !!payUrl;
  el('copy-link').textContent = checkoutMode ? 'Copy payment link' : 'Copy invoice link';
  el('copy-link').hidden = !payUrl;
  el('check-paid').hidden = state !== 'unpaid' || !payUrl || !checkoutMode || !current?.checkout_started;
  el('open-link').hidden = !payUrl;
  if (payUrl) el('open-link').href = payUrl; else el('open-link').removeAttribute('href');
  for (const id of ['create-link','copy-link','check-paid']) el(id).disabled = busy;
  for (const key of ['save','issue','paid','void','new']) el(key).disabled = busy;
  el('add').disabled = items.children.length >= 25;
  for (const row of items.children) row.querySelector('button').disabled = items.children.length === 1;
  el('print').disabled = busy || !current || dirty;
  const mail = el('mail');
  mail.hidden = busy || !current || !['unpaid','paid'].includes(state) || !d.customer_email;
  if (mail.hidden) mail.removeAttribute('href');
  else {
    const body = ['Hi '+d.customer_name+',','',d.number+' from '+d.business_name,
      ...d.items.map(x => x.description+' ('+x.quantity+' × '+money(Math.round(Number(x.unit_price)*100))+'): '+money(x.amount_cents)),
      '', 'Subtotal: '+money(d.subtotal_cents), 'Discount: '+money(d.discount_cents),
      'Tax: '+money(d.tax_cents), 'Shipping: '+money(d.shipping_cents),
      'Total (USD): '+money(d.total_cents), d.due_date && 'Due: '+d.due_date,
      'Status: '+state, state === 'unpaid' && payUrl ? (current.checkout_mode === 'production' ? 'Pay online: ' : 'View invoice: ')+payUrl : '', '',d.notes,d.payment_instructions].filter(x => x !== false).join('\r\n');
    mail.href = 'mailto:'+encodeURIComponent(d.customer_email)+'?subject='+encodeURIComponent('Invoice '+d.number+' from '+d.business_name)+'&body='+encodeURIComponent(body);
  }
}
function fill(invoice) {
  current = invoice; dirty = false; form.reset(); items.replaceChildren(); el('link-fallback').hidden = true;
  if (invoice) keys.forEach(key => { inputs[key].value = invoice[key]; });
  else {
    const now = new Date(), local = new Date(now.valueOf()-now.getTimezoneOffset()*60000);
    inputs.issue_date.value = local.toISOString().split('T')[0];
  }
  for (const item of invoice ? invoice.items : [undefined]) addItem(item);
  el('editor-title').textContent = invoice?.number || 'New invoice'; render();
}
async function loadList() {
  const data = await api(); csrf = data.csrf_token; checkoutMode = data.checkout_mode;
  const list = el('saved'); list.replaceChildren();
  for (const d of data.invoices) {
    const li = node('li'), button = node('button',d.customer_name+' · '+money(d.total_cents)+' · '+d.state+' · '+d.number);
    button.type = 'button'; button.className = 'secondary';
    button.addEventListener('click', () => {
      if (!canLeave()) return;
      run(async () => { fill((await api('/'+d.id)).invoice); el('editor-title').focus(); report('Invoice opened.'); });
    });
    li.append(button); list.append(li);
  }
  if (!list.children.length) list.append(node('li','No saved invoices yet.'));
}
function canLeave() { return !busy && (!dirty || window.confirm('Discard unsaved changes?')); }
async function run(action) {
  if (busy) return;
  busy = true; render();
  try { await action(); }
  catch (err) { report(err.message || 'Something went wrong. Please try again.',true); }
  finally { busy = false; render(); }
}
async function saveDraft(data) {
  const response = await api(current ? '/'+current.id : '',current ? 'PUT' : 'POST',data);
  fill(response.invoice);
}
async function transition(state) {
  fill((await api('/'+current.id+'/status','POST',{state})).invoice);
}
form.addEventListener('input', () => { dirty = true; render(); });
form.addEventListener('submit', event => {
  event.preventDefault(); if (current && current.state !== 'draft') return;
  const data = payload();
  run(async () => { await saveDraft(data); report('Draft saved.'); await loadList(); });
});
el('add').onclick = () => { if (items.children.length >= 25) return; addItem(); dirty=true; render(); items.lastElementChild.querySelector('input').focus(); };
el('new').onclick = () => { if (canLeave()) {fill(null); el('editor-title').focus(); report('New invoice.');} };
el('issue').onclick = () => {
  if (!form.reportValidity() || !window.confirm('Issue this invoice? This locks the details. Nothing is sent automatically.')) return;
  const data = payload();
  run(async () => { if (!current || dirty) await saveDraft(data); await transition('unpaid'); report('Invoice issued. Save a PDF or open an email draft to share it.'); await loadList(); });
};
el('print').onclick = () => window.print();
el('create-link').onclick = () => run(async () => {
  try {
    const result = await api('/'+current.id+'/checkout','POST',{});
    fill(result.invoice);
    report(checkoutMode ? 'Payment link ready. Tap Copy payment link to share it.' : 'View-only link ready. Tap Copy invoice link to share it.');
  } catch (error) {
    // A timeout may have started an idempotent Square request; reload the record before showing manual actions.
    fill((await api('/'+current.id)).invoice);
    throw error;
  }
});
el('copy-link').onclick = async () => {
  const url = el('open-link').href;
  if (!url) return;
  try {
    await navigator.clipboard.writeText(url);
    report(checkoutMode ? 'Payment link copied.' : 'Invoice link copied.');
  } catch {
    el('link-fallback').hidden = false;
    const field = el('link-text'); field.value = url; field.focus(); field.select(); field.setSelectionRange(0,url.length);
    report('Select Copy to copy the invoice link.');
  }
};
el('check-paid').onclick = () => run(async () => {
  const result = await api('/'+current.id+'/checkout/check','POST',{});
  fill(result.invoice);
  report(result.invoice.state === 'paid' ? 'Square confirmed payment.' : result.sandbox_payment
    ? 'Square confirmed a test payment. No real funds received.' : 'No completed matching payment in Square yet.');
  await loadList();
});
el('paid').onclick = () => { if (window.confirm('Confirm you already received payment for this invoice.'))
  run(async () => { await transition('paid'); report('Marked paid. No payment was collected.'); await loadList(); }); };
el('void').onclick = () => { if (window.confirm('Void this unpaid invoice? This cannot be undone.'))
  run(async () => { await transition('void'); report('Invoice voided.'); await loadList(); }); };
window.addEventListener('beforeunload', event => { if (dirty) {event.preventDefault(); event.returnValue = '';} });
(async () => {
  try { await loadList(); fill(null); el('workspace').hidden = false; report(''); }
  catch (err) { report(err.message,true); }
})();
