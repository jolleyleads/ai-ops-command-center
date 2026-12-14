'use strict';

function normalizeCallNumber(value) {
  const input = String(value || '').trim();
  if (!/^\+?[0-9(). \-]+$/.test(input)) return null;
  const digits = input.replace(/\D/g, '');
  if (input.startsWith('+')) return /^[1-9]\d{7,14}$/.test(digits) ? '+' + digits : null;
  if (/^[2-9]\d{2}[2-9]\d{6}$/.test(digits)) return '+1' + digits;
  if (/^1[2-9]\d{2}[2-9]\d{6}$/.test(digits)) return '+' + digits;
  return null;
}

if (typeof module === 'object') module.exports = { normalizeCallNumber };
if (typeof document !== 'undefined') {
  const get = id => document.getElementById(id);
  const form = get('call-form');
  const phone = get('phone');
  const business = get('business');
  const question = get('question');
  const review = get('review');
  const error = get('error');
  const dial = get('dial');
  const params = new URLSearchParams(window.location.hash.slice(1));
  phone.value = (params.get('phone') || '').slice(0, 40);
  business.value = (params.get('business') || '').slice(0, 120);
  if (window.location.hash) window.history.replaceState(null, '', window.location.pathname);

  function resetReview() {
    review.hidden = true;
    dial.removeAttribute('href');
    error.hidden = true;
  }
  form.addEventListener('input', resetReview);
  form.addEventListener('submit', event => {
    event.preventDefault();
    resetReview();
    const number = normalizeCallNumber(phone.value);
    const prompt = question.value.trim();
    if (!number || !prompt) {
      error.textContent = number ? 'Enter what you want to ask.' : 'Enter a full US number or an international number beginning with +. Do not include an extension.';
      error.hidden = false;
      (number ? question : phone).focus();
      return;
    }
    get('recipient').textContent = (business.value.trim() ? business.value.trim() + ': ' : '') + number;
    get('script').value = 'Hi, I’m calling with a quick question. ' + prompt;
    dial.setAttribute('href', 'tel:' + number);
    review.hidden = false;
    get('review-title').focus();
  });
}
