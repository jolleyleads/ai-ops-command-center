'use strict';

function finderRows(result) {
  const raw = result?.discovery?.results ?? result?.results ?? [];
  if (!Array.isArray(raw)) return [];
  const safe = value => typeof value === 'string' ? value.trim().slice(0, 250) : '';
  const seen = new Set();
  return raw.flatMap(item => {
    if (!item || typeof item !== 'object') return [];
    const row = {
      company: safe(item.company || item.title || item.name),
      name: safe(item.contact_name),
      email: safe(item.contact_email),
      phone: safe(item.direct_phone_verified ? item.direct_phone || item.contact_phone : item.contact_phone),
      role: safe(item.contact_role),
      phoneType: item.direct_phone_verified ? 'Direct number' : 'Business or unconfirmed number',
      url: safe(item.website || item.source_url || item.url),
      emailSource: safe(item.email_source_url),
      phoneSource: safe(item.phone_source_url),
      personSource: safe(item.decision_maker_source_url),
      emailStatus: item.contact_check?.mailbox_verified ? 'Mailbox verified by provider' : 'Mailbox not verified',
    };
    const people = Array.isArray(item.decision_makers) ? item.decision_makers : [];
    const named = people.flatMap(person => {
      if (!person || !safe(person.name) || !safe(person.source_url)) return [];
      const email = safe(person.email), phone = safe(person.direct_phone);
      if (!email && !phone) return [];
      const evidence = safe(person.source_url);
      return [{
        company: row.company, name: safe(person.name), role: safe(person.role),
        email, phone, phoneType: 'Direct number', url: row.url,
        personSource: evidence, emailSource: email ? evidence : '',
        phoneSource: phone ? evidence : '',
        emailStatus: email && email.toLowerCase() === row.email.toLowerCase()
          ? row.emailStatus : 'Mailbox not verified',
      }];
    });
    // Prefer individual evidence over a shared line for the same named contact.
    const covered = named.some(person =>
      (row.email && person.email.toLowerCase() === row.email.toLowerCase()) ||
      (!row.email && person.phone && person.phone.replace(/\D/g, '') === row.phone.replace(/\D/g, '')));
    return [...named, ...(!covered && (row.email || row.phone || !named.length) ? [row] : [])];
  }).filter(row => {
    const number = row.phone.replace(/\D/g, '');
    const key = row.email.toLowerCase() || (number && number+'|'+row.company.toLowerCase()+'|'+row.name.toLowerCase()) || row.company.toLowerCase();
    if (!key || seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

if (typeof module === 'object') module.exports = {finderRows};
if (typeof document !== 'undefined') {
  const get = id => document.getElementById(id);
  const node = (tag, text) => Object.assign(document.createElement(tag), {textContent: text});
  const getForm = get('search-form');
  const status = get('run-status');
  let active = '', csrf = '', timer, saving = false, starting = false;
  let runs = [], rows = [], selected = new Set(), pending = null;
  async function api(path, data, key) {
    const options = {credentials: 'same-origin', cache: 'no-store'};
    if (data !== undefined) {
      options.method = 'POST';
      options.headers = {'Content-Type': 'application/json', 'X-CSRF-Token': csrf};
      if (key) options.headers['Idempotency-Key'] = key;
      options.body = JSON.stringify(data);
    }
    const response = await fetch(path, options);
    const result = await response.json();
    if (!response.ok || result.ok === false) throw new Error(result.error || 'Request failed. Try again.');
    return result;
  }
  const jobPath = id => '/api/research/jobs/' + encodeURIComponent(id);
  function renderHistory() {
    get('runs').replaceChildren(...runs.map(run => {
      const li = node('li', '');
      const title = run.query.replace(/^Find /, '').split(' with decision makers,')[0];
      const button = node('button','');
      button.type = 'button'; button.className = 'lead-result';
      button.append(node('strong',title),node('span',new Date(run.created_at).toLocaleString() + ' · ' + run.status));
      button.setAttribute('aria-pressed', String(run.id === active));
      button.addEventListener('click', () => openRun(run.id));
      li.append(button); return li;
    }));
    get('empty-history').hidden = runs.length > 0;
  }
  async function refreshHistory() {
    const data = await api('/api/operator/lead-finder');
    csrf = data.csrf_token;
    runs = data.runs;
    renderHistory();
  }
  function source(li, label, value) {
    if (!value) return;
    try {
      const url = new URL(value);
      if (!['https:','http:'].includes(url.protocol) || url.username || url.password) return;
      const link = node('a', label);
      link.href = url.href;
      link.target = '_blank'; link.rel = 'noopener noreferrer';
      li.append(node('span', ' '), link);
    } catch {}
  }
  function renderResults(result) {
    rows = finderRows(result); selected = new Set();
    get('results').replaceChildren(...rows.map((row, index) => {
      const li = node('li','');
      const label = node('label','');
      const box = document.createElement('input');
      box.type = 'checkbox'; box.disabled = !row.phone && !row.email;
      box.addEventListener('change', () => {
        if (box.checked) selected.add(index); else selected.delete(index);
        get('save').disabled = !selected.size;
      });
      label.append(box, node('strong',[row.company, row.name].filter(Boolean).join(' · ') || 'Business contact'));
      li.append(label);
      if (row.name) li.append(node('p', [row.name, row.role].filter(Boolean).join(' · ')));
      if (row.phone) li.append(node('p', row.phoneType+': '+row.phone));
      if (row.email) li.append(node('p', row.email+' · '+row.emailStatus));
      if (!row.email && !row.phone) li.append(node('p','No phone or email available to import.'));
      source(li, 'Website', row.url);
      source(li, 'Name source', row.personSource);
      source(li, 'Email source', row.emailSource);
      source(li, 'Phone source', row.phoneSource);
      return li;
    }));
    status.textContent = rows.length ? rows.length + ' results. Select the contacts you want. Nothing is sent.' : 'No contacts found. Try a nearby city or a broader business type.';
    get('save-form').hidden = !rows.some(row => row.phone || row.email);
    const meta = runs.find(run => run.id === active);
    get('list-name').value = meta ? ('Lead Finder · ' + meta.location + ' · ' + new Date(meta.created_at).toLocaleDateString()).slice(0,120) : 'Lead Finder';
    get('save').disabled = true;
  }
  function openRun(id) {
    if (saving) return;
    clearTimeout(timer);
    active = id;
    renderHistory();
    get('rerun').hidden = !runs.some(run => run.id === id);
    get('save-form').hidden = get('open-list').hidden = true;
    get('save-status').textContent = '';
    get('results').replaceChildren();
    status.textContent = 'Opening search…';
    poll(id);
  }
  async function poll(id) {
    try {
      const data = await api(jobPath(id));
      if (active !== id) return;
      const run = runs.find(run => run.id === id);
      if (run && run.status !== data.status) {run.status = data.status;renderHistory();}
      if (data.status === 'queued' || data.status === 'running') {
        status.textContent = data.status === 'queued' ? 'Queued. You can come back to this run.' : 'Looking for public business contacts. You can come back to this run.';
        timer = setTimeout(() => poll(id), 4000);
      } else if (data.status === 'completed') renderResults(data.result);
      else status.textContent = data.status === 'cancelled' ? 'Search cancelled.' : 'Search couldn’t finish. Use these settings to try again.';
    } catch (e) { if (active === id) status.textContent = e.message+' Reopen the run to check again.'; }
  }
  get('rerun').addEventListener('click', () => {
    const run = runs.find(r => r.id === active);
    if (!run) return;
    const suffix = ' businesses in '+run.location+' with decision makers, public business email addresses and phone numbers.';
    get('category').value = run.query.endsWith(suffix) ? run.query.slice(5,-suffix.length) : '';
    get('location').value = run.location;
    get('count').value = String(run.count);
    get('category').focus();
  });
  getForm.addEventListener('submit', async e => {
    e.preventDefault();
    if (starting || saving) return;
    const data = {category:get('category').value.trim(),location:get('location').value.trim(),
      target_count:Number(get('count').value)};
    const fingerprint = JSON.stringify(data);
    if (!pending || pending.fingerprint !== fingerprint) pending = {fingerprint,key:crypto.randomUUID()};
    starting = get('start').disabled = true;
    get('start-status').textContent = 'Starting search…';
    try {
      const response = await api('/api/operator/lead-finder',data,pending.key);
      pending = null;
      get('start-status').textContent = 'Search started.';
      try {await refreshHistory();} catch {}
      openRun(response.job_id);
    } catch (e) {get('start-status').textContent = e.message;}
    finally {starting = get('start').disabled = false;}
  });
  get('save-form').addEventListener('submit', async e => {
    e.preventDefault();
    if (saving || !selected.size) return;
    const name = get('list-name').value.trim();
    if (!name) return;
    const contacts = Array.from(selected, index => {
      const {company,name,email,phone} = rows[index];
      return {company,name,email,phone};
    });
    saving = get('save').disabled = true;
    get('save-status').textContent = 'Saving selected contacts…';
    try {
      const saved = await api('/api/chat/email-workflows',{contacts,call_list:{name,purpose:'business'}});
      if (!saved.list_id) throw new Error('Could not confirm the saved list.');
      get('open-list').href = '/static/call-business.html?list='+encodeURIComponent(saved.list_id);
      get('open-list').hidden = false;
      get('save-status').textContent = 'Call list saved. No calls or emails sent.';
    } catch (e) {get('save-status').textContent = e.message;}
    finally {saving = false;get('save').disabled = !selected.size;}
  });
  refreshHistory().then(() => {
    get('finder').hidden = false;
    get('access-message').hidden = true;
  }).catch(e => {get('access-message').textContent = e.message;});
}
