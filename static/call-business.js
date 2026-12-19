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

function callScript(purpose, name, company) {
  const hello = name ? 'Hi, is this ' + name + '? ' : 'Hi, ';
  const place = company ? ' at ' + company : '';
  if (purpose === 'automation') {
    return [
      'INTRODUCTION — Enthusiasm and familiarity\n' + (name ? 'Hey, ' + name + '! ' : 'Hey! ') + 'How are you doing today? Matthew Jolley here. I’m a local AI and workflow automation engineer, and I understand your company' + (company ? ', ' + company + ',' : '') + ' is looking to expand its automation capabilities. Is that right?',
      'JUSTIFICATION — Permission to ask questions\nPerfect! The reason I’m reaching out directly is that I specialize in building intelligent automation systems that eliminate repetitive tasks, reduce operational costs and improve productivity. Just so I can determine whether my experience aligns with what your team is looking for, do you mind if I ask you a couple of quick questions?',
      'DISCOVERY — Declarative questions\n• You’re looking for someone who can develop and integrate automation solutions, correct?\n• What processes are you currently looking to automate?\n• Are you primarily focused on API integrations, intelligent agents or internal business workflows?\n• Ideally, you’re looking for someone who can independently build, deploy and maintain these systems, right?',
      'PRESENT YOUR VALUE\nThat’s exactly the type of work I specialize in. I’ve developed my own automation platform, AutoMake AI, which incorporates API integrations, intelligent agents, automated research, data enrichment, conditional workflows, CRM integrations and automated task execution. My expertise isn’t limited to understanding automation. I actually build and deploy working solutions designed to save time, reduce manual workloads and improve operational efficiency.',
      'ASK FOR THE ORDER — Confident, energetic close\nI’ll tell you what' + (name ? ', ' + name : '') + '. Rather than just sending you another résumé, I’d love to demonstrate exactly what I’ve built and show you how my capabilities could benefit your organization. Let’s get 15 minutes on the calendar so I can show you what I bring to the table. Would tomorrow morning or tomorrow afternoon work better for you?'
    ].join('\n\n');
  }
  if (purpose === 'business') {
    return hello + 'this is Matthew with AutoMake AI. I help businesses respond to new inquiries, follow up on estimates, and book appointments without chasing every lead by hand. Who handles new inquiries' + place + '? If that’s you, could I show you how it works in a quick demo?';
  }
  return '';
}

// Read quoted CSV cells (including embedded commas and newlines).
function parseLeadCsv(text) {
  const rows = [], fields = [];
  let value = '', quoted = false;
  text = text.replace(/^\uFEFF/, '');
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (quoted) {
      if (c === '"' && text[i + 1] === '"') { value += '"'; i++; }
      else if (c === '"') quoted = false;
      else value += c;
    } else if (c === '"' && value === '') quoted = true;
    else if (c === ',') { fields.push(value); value = ''; }
    else if (c === '\n' || c === '\r') {
      if (c === '\r' && text[i + 1] === '\n') i++;
      fields.push(value); rows.push(fields.splice(0)); value = '';
    } else value += c;
  }
  if (quoted) throw new Error('CSV has an unclosed quoted field.');
  fields.push(value); rows.push(fields);
  const header = (rows.shift() || []).map(x => x.toLowerCase().replace(/[^a-z0-9]/g, ''));
  const aliases = {
    name: ['name','contact','contactname','fullname','decisionmaker','decisionmakername','recruiter','hiringmanager'],
    company: ['company','companyname','business','businessname','employer','organization','organisation'],
    phone: ['phone','phonenumber','telephone','mobile','mainphone','businessphone','contactphone','directphone','phoneverified'],
    email: ['email','emailaddress','businessemail','contactemail','directemail','verifiedemail']
  };
  const positions = Object.fromEntries(Object.entries(aliases).map(([key, names]) =>
    [key, header.findIndex(h => names.includes(h))]));
  if (positions.phone < 0 && positions.email < 0) throw new Error('CSV needs a Phone or Email column.');
  const contacts = rows.filter(row => row.some(cell => cell.trim())).map(row =>
    Object.fromEntries(Object.entries(positions).map(([key, pos]) => [key, (row[pos] || '').trim()])));
  if (!contacts.length || contacts.length > 100) throw new Error('Import 1–100 contacts per file.');
  return contacts;
}

if (typeof module === 'object') module.exports = { normalizeCallNumber, callScript, parseLeadCsv };
if (typeof document !== 'undefined') {
  const get = id => document.getElementById(id);
  const form = get('call-form');
  const phone = get('phone');
  const business = get('business');
  const question = get('question');
  const purpose = get('purpose');
  const review = get('review');
  const error = get('error');
  const dial = get('dial');
  const results = get('lead-results');
  const filter = get('lead-filter');
  const prospect = get('prospect');
  const notes = get('prospect-notes');
  const save = get('save-notes');
  const notesStatus = get('notes-status');
  let csrfToken = '';
  let savedText = '';
  let selectionVersion = 0;
  const status = get('directory-status');
  const params = new URLSearchParams(window.location.hash.slice(1));
  let contacts = [], leadLists = [];
  const listPicker = get('call-list');
  const importFile = get('import-file');
  const importPreview = get('import-preview');
  const importStatus = get('import-status');
  const importSave = get('save-import');
  let importing = false, previewRows = [];
  function activeList() { return leadLists.find(list => list.id === listPicker.value); }
  function listedContacts() {
    const list = activeList();
    if (!list) return contacts;
    const ids = new Set(list.contact_ids);
    return contacts.filter(item => ids.has(item.id));
  }
  let selected = null;
  phone.value = (params.get('phone') || '').slice(0, 40);
  business.value = (params.get('business') || '').slice(0, 120);
  if (window.location.hash) window.history.replaceState(null, '', window.location.pathname);

  function resetReview() {
    review.hidden = true;
    dial.removeAttribute('href');
    error.hidden = true;
  }
  function fillScript() {
    question.value = callScript(purpose.value, selected?.name || '', business.value.trim());
    resetReview();
  }
  const leadCount = get('lead-count');
  const resultLimit = 100;
  function leadLabel(item) {
    return item.name || item.company || item.phone || item.email || 'Unnamed lead';
  }
  function renderResults() {
    const query = filter.value.trim().toLowerCase().replace(/\s+/g, ' ');
    const digits = query.replace(/\D/g, '');
    const phoneQuery = digits.length > 0 && /^[\d+(). -]+$/.test(query);
    const matches = listedContacts().filter(item => {
      const label = [item.name, item.company, item.phone, item.email].filter(Boolean).join(' ').toLowerCase();
      return !query || query.split(' ').every(part => label.includes(part)) ||
        (phoneQuery && String(item.phone || '').replace(/\D/g, '').includes(digits));
    });
    const rows = matches.slice(0, resultLimit).map(item => {
      const row = document.createElement('li');
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'lead-result';
      button.disabled = filter.disabled;
      const title = document.createElement('strong');
      title.textContent = leadLabel(item);
      const summary = document.createElement('span');
      summary.textContent = [...new Set([item.company, item.phone, item.email])]
        .filter(value => value && value !== title.textContent).join(' · ');
      button.append(title, summary);
      button.addEventListener('click', () => chooseLead(item));
      row.append(button);
      return row;
    });
    results.replaceChildren(...rows);
    results.hidden = !rows.length;
    leadCount.textContent = !rows.length ? 'No leads match your search.' :
      matches.length > resultLimit ? 'Showing ' + resultLimit + ' of ' + matches.length + ' leads. Keep typing to narrow results.' :
      matches.length + (matches.length === 1 ? ' lead found.' : ' leads found.');
  }
  function showSelection(item) {
    filter.value = leadLabel(item);
    results.hidden = true;
    leadCount.textContent = 'Selected: ' + leadLabel(item);
    get('prospect-title').focus();
  }
  listPicker.addEventListener('change', () => {
    if (selected && !notes.disabled && notes.value !== savedText &&
        !window.confirm('Switch lists without saving these notes?')) {
      listPicker.value = listPicker.dataset.previous || '';
      return;
    }
    listPicker.dataset.previous = listPicker.value;
    selectionVersion++;
    selected = null;
    prospect.hidden = true;
    phone.value = business.value = filter.value = '';
    if (activeList()) purpose.value = activeList().purpose;
    fillScript();
    renderResults();
  });
  filter.addEventListener('input', renderResults);
  filter.addEventListener('focus', renderResults);
  filter.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !results.hidden) {
      results.hidden = true;
    } else if (event.key === 'ArrowDown' || event.key === 'Enter') {
      if (results.hidden) renderResults();
      const first = results.querySelector('button:not([disabled])');
      if (first) {
        event.preventDefault();
        if (event.key === 'Enter') first.click();
        else first.focus();
      }
    }
  });
  results.addEventListener('keydown', event => {
    const buttons = [...results.querySelectorAll('button:not([disabled])')];
    const index = buttons.indexOf(event.target);
    if (index < 0) return;
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      buttons[Math.min(index + 1, buttons.length - 1)].focus();
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      (buttons[index - 1] || filter).focus();
    } else if (event.key === 'Escape') {
      filter.focus();
      results.hidden = true;
    }
  });

  function notesPath(item) {
    return '/api/operator/call-contacts/' + encodeURIComponent(item.id) + '/notes';
  }
  notes.addEventListener('input', () => { save.disabled = notes.value === savedText; });
  save.addEventListener('click', async () => {
    if (!selected || notes.disabled || save.disabled) return;
    const version = selectionVersion;
    const value = notes.value;
    notes.disabled = save.disabled = filter.disabled = true;
    results.querySelectorAll('button').forEach(button => { button.disabled = true; });
    notesStatus.textContent = 'Saving…';
    try {
      const res = await fetch(notesPath(selected), {method: 'PUT', credentials: 'same-origin',
        headers: {'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken}, body: JSON.stringify({notes: value})});
      if (!res.ok) throw new Error('Save failed');
      if (version !== selectionVersion) return;
      savedText = value;
      notesStatus.textContent = 'Notes saved.';
    } catch {
      if (version === selectionVersion) notesStatus.textContent = 'Couldn’t save. Your text is still here; try again.';
    } finally {
      if (version === selectionVersion) {
        notes.disabled = filter.disabled = false;
        results.querySelectorAll('button').forEach(button => { button.disabled = false; });
        save.disabled = notes.value === savedText;
      }
    }
  });
  async function chooseLead(item) {
    if (filter.disabled || importing) return;
    if (selected === item && !notes.disabled) {
      showSelection(item);
      return;
    }
    if (selected && !notes.disabled && notes.value !== savedText &&
        !window.confirm('Switch contacts without saving these notes?')) return;
    const version = ++selectionVersion;
    selected = item;
    prospect.hidden = !selected;
    phone.value = selected?.phone || '';
    business.value = selected?.company || '';
    savedText = notes.value = '';
    notes.disabled = save.disabled = true;
    if (activeList()?.purpose || selected?.purpose) purpose.value = activeList()?.purpose || selected.purpose;
    fillScript();
    if (!selected) return;
    ['name', 'company', 'phone', 'email'].forEach(field => {
      get('prospect-' + field).textContent = selected[field] || 'Not on file';
    });
    showSelection(selected);
    notesStatus.textContent = 'Loading notes…';
    try {
      const res = await fetch(notesPath(selected), {method: 'GET', credentials: 'same-origin', cache: 'no-store'});
      if (!res.ok) throw new Error('Notes unavailable');
      const data = await res.json();
      if (version !== selectionVersion) return;
      savedText = notes.value = data.notes;
      notes.disabled = false;
      notesStatus.textContent = '';
    } catch {
      if (version === selectionVersion) notesStatus.textContent = 'Couldn’t load notes. Reopen this prospect to retry.';
    }
  }
  purpose.addEventListener('change', fillScript);
  business.addEventListener('change', () => {
    // Preserve a script the caller already customized.
    if (purpose.value !== 'custom' && !question.value.trim()) fillScript();
  });
  form.addEventListener('input', resetReview);
  fillScript();

  async function loadDirectory(preferredList) {
    try {
      const response = await fetch('/api/operator/call-contacts', {method: 'GET', credentials: 'same-origin', cache: 'no-store'});
      if ([401, 403].includes(response.status)) {
        status.textContent = 'Sign in to your AutoMake owner workspace to see your leads. You can still enter a number below.';
        return;
      }
      if (!response.ok) throw new Error('Directory unavailable');
      const data = await response.json();
      csrfToken = data.csrf_token;
      contacts = data.contacts;
      leadLists = data.lists || [];
      const previous = preferredList ?? listPicker.value;
      listPicker.replaceChildren(new Option('All imported leads (' + contacts.length + ')', ''));
      leadLists.forEach(list => listPicker.add(new Option(list.name + ' (' + list.contact_ids.length + ')', list.id)));
      listPicker.value = preferredList !== undefined || previous ? previous : (leadLists[0]?.id || '');
      if (activeList() && !selected && !phone.value) { purpose.value = activeList().purpose; fillScript(); }
      listPicker.dataset.previous = listPicker.value;
      status.hidden = true;
      get('directory').hidden = false;
      renderResults();
      return true;
    } catch {
      status.hidden = false;
      status.textContent = 'Couldn’t load your leads. Refresh to retry, or enter a number below.';
    }
  }
  async function importRequest(path, body, json = false) {
    const headers = {'X-CSRF-Token': csrfToken};
    if (json) headers['Content-Type'] = 'application/json';
    const response = await fetch(path, {method: 'POST', credentials: 'same-origin', headers, body});
    const data = await response.json();
    if (!response.ok || !data.ok) throw new Error(data.error || 'Import failed. Try again.');
    return data;
  }
  function setImportBusy(busy) {
    importing = busy;
    importFile.disabled = busy;
    get('import-name').disabled = get('import-purpose').disabled = busy;
    importPreview.querySelectorAll('input').forEach(input => { input.disabled = busy; });
    importSave.disabled = busy || !previewRows.length;
    listPicker.disabled = busy;
  }
  function showPreview(rows) {
    previewRows = rows.map(row => ({...row, include: true}));
    importPreview.replaceChildren();
    previewRows.forEach((row, index) => {
      const card = document.createElement('div');
      card.className = 'import-row';
      const include = document.createElement('label');
      const checkbox = document.createElement('input');
      checkbox.type = 'checkbox'; checkbox.checked = true;
      checkbox.addEventListener('change', () => { row.include = checkbox.checked; });
      include.append(checkbox, 'Include lead ' + (index + 1));
      card.append(include);
      for (const [field, label, max] of [['name','Name',300],['company','Company',300],['phone','Phone',80],['email','Email',254]]) {
        const wrapper = document.createElement('label');
        wrapper.textContent = label;
        const input = document.createElement('input');
        input.type = field === 'phone' ? 'tel' : field === 'email' ? 'email' : 'text';
        input.maxLength = max; input.value = row[field] || '';
        input.addEventListener('input', () => { row[field] = input.value; });
        wrapper.append(input); card.append(wrapper);
      }
      importPreview.append(card);
    });
    importPreview.hidden = !previewRows.length;
  }
  importFile.addEventListener('change', async () => {
    const file = importFile.files[0];
    if (!file || importing) return;
    if (previewRows.length && !window.confirm('Replace the current unsaved import preview?')) { importFile.value = ''; return; }
    if (file.size > 5 * 1024 * 1024) { importStatus.textContent = 'Choose a file up to 5 MB.'; importFile.value = ''; return; }
    setImportBusy(true); importStatus.textContent = 'Reading your lead file…';
    try {
      let rows;
      if (/\.csv$/i.test(file.name)) rows = parseLeadCsv(await file.text());
      else if (/\.pdf$/i.test(file.name)) {
        const form = new FormData(); form.append('pdf', file);
        rows = (await importRequest('/api/chat/email-workflows/pdf-preview', form)).contacts;
      } else throw new Error('Choose a PDF or CSV file.');
      showPreview(rows);
      get('import-name').value = file.name.replace(/\.[^.]+$/, '').slice(0,120);
      importStatus.textContent = rows.length + ' contacts extracted. Check the details and select the leads you want.';
    } catch (e) { importStatus.textContent = e.message; }
    finally { importFile.value = ''; setImportBusy(false); }
  });
  importSave.addEventListener('click', async () => {
    if (importing || filter.disabled) return;
    const name = get('import-name').value.trim();
    const rows = previewRows.filter(row => row.include).map(({include, ...row}) => row);
    if (!name || !rows.length) { importStatus.textContent = 'Enter a list name and select at least one contact.'; return; }
    if (rows.some(row => !row.phone?.trim() && !row.email?.trim())) { importStatus.textContent = 'Each selected contact needs a phone or email. Edit or uncheck incomplete rows.'; return; }
    if (selected && !notes.disabled && notes.value !== savedText && !window.confirm('Switch lists without saving these notes?')) return;
    setImportBusy(true); importStatus.textContent = 'Saving contacts…';
    const wasNotesDisabled = notes.disabled;
    notes.disabled = save.disabled = true;
    try {
      const data = await importRequest('/api/chat/email-workflows', JSON.stringify({
        contacts: rows, call_list: {name, purpose: get('import-purpose').value}
      }), true);
      if (!data.list_id) throw new Error('List could not be saved. Retry.');
      selectionVersion++; selected = null; prospect.hidden = true;
      notes.disabled = save.disabled = true;
      phone.value = business.value = filter.value = '';
      showPreview([]);
      if (await loadDirectory(data.list_id)) {
        importStatus.textContent = 'Saved and opened ' + name + '. Select a lead below to call.';
      } else { importStatus.textContent = 'List saved. Refresh the page to reopen it.'; }
    } catch (e) { importStatus.textContent = e.message; }
    finally {
      if (selected) { notes.disabled = wasNotesDisabled; save.disabled = notes.disabled || notes.value === savedText; }
      setImportBusy(false);
    }
  });
  const linkedList = new URLSearchParams(window.location.search).get("list");
  loadDirectory(linkedList || undefined);

  form.addEventListener('submit', event => {
    event.preventDefault();
    resetReview();
    const number = normalizeCallNumber(phone.value);
    const prompt = question.value.trim();
    if (!number || !prompt) {
      error.textContent = number ? 'Enter what you want to say.' : 'Enter a full US number or an international number beginning with +. Do not include an extension.';
      error.hidden = false;
      (number ? question : phone).focus();
      return;
    }
    get('recipient').textContent = ([selected?.name, business.value.trim()].filter(Boolean).join(' · ') || 'Phone') + ': ' + number;
    get('script').value = prompt;
    dial.setAttribute('href', 'tel:' + number);
    review.hidden = false;
    get('review-title').focus();
    window.location.assign('tel:' + number);
  });
}
