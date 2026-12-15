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
    return hello + 'this is Matthew Jolley. I build software that automates workflows and connects tools through APIs. I’m calling to ask about workflow automation roles' + place + '. Are you hiring for that kind of work right now? Who’s the best person to send my résumé and a short AutoMake AI demo to?';
  }
  if (purpose === 'business') {
    return hello + 'this is Matthew with AutoMake AI. I help businesses respond to new inquiries, follow up on estimates, and book appointments without chasing every lead by hand. Who handles new inquiries' + place + '? If that’s you, could I show you how it works in a quick demo?';
  }
  return '';
}

if (typeof module === 'object') module.exports = { normalizeCallNumber, callScript };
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
  const picker = get('lead-picker');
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
  let contacts = [];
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
  function renderPicker() {
    const query = filter.value.trim().toLowerCase();
    const digits = query.replace(/\D/g, '');
    const current = picker.value;
    picker.replaceChildren(new Option('Choose an imported lead', ''));
    let matches = 0;
    contacts.forEach((item, i) => {
      const label = [item.name, item.company, item.phone, item.email].filter(Boolean).join(' · ');
      if (query && !label.toLowerCase().includes(query) &&
          !(digits.length >= 3 && /^[\d+(). -]+$/.test(query) && item.phone.replace(/\D/g, '').includes(digits))) return;
      picker.add(new Option(label, String(i)));
      matches++;
    });
    const chosen = selected ? String(contacts.indexOf(selected)) : current;
    if ([...picker.options].some(option => option.value === chosen)) picker.value = chosen;
    get('lead-count').textContent = matches + ' of ' + contacts.length + ' contacts';
  }
  filter.addEventListener('input', renderPicker);
  const fileInput = get('recording-file');
  const player = get('recording-player');
  const audio = get('recording-audio');
  const recordingStatus = get('recording-status');
  let recordingUrl = '';

  function recordingStorage(id, operation, file) {
    return new Promise((resolve, reject) => {
      const open = window.indexedDB.open('automake-prospect-recordings', 1);
      open.onupgradeneeded = () => open.result.createObjectStore('recordings');
      open.onerror = () => reject(open.error);
      open.onsuccess = () => {
        const db = open.result;
        const tx = db.transaction('recordings', operation === 'get' ? 'readonly' : 'readwrite');
        const store = tx.objectStore('recordings');
        const request = operation === 'get' ? store.get(id) :
          operation === 'put' ? store.put(file, id) : store.delete(id);
        tx.oncomplete = () => { db.close(); resolve(request.result); };
        tx.onabort = tx.onerror = () => { db.close(); reject(tx.error); };
      };
    });
  }
  function showRecording(file) {
    audio.pause();
    audio.removeAttribute('src');
    audio.load();
    if (recordingUrl) URL.revokeObjectURL(recordingUrl);
    recordingUrl = file ? URL.createObjectURL(file) : '';
    if (file) audio.src = recordingUrl;
    get('recording-name').textContent = file?.name || '';
    player.hidden = !file;
  }
  async function loadRecording(item, version) {
    showRecording(null);
    fileInput.value = '';
    recordingStatus.textContent = '';
    if (!item) return;
    try {
      const file = await recordingStorage(item.id, 'get');
      if (version === selectionVersion) showRecording(file);
    } catch {
      if (version === selectionVersion) recordingStatus.textContent = 'This browser couldn’t open local recording storage.';
    }
  }
  fileInput.addEventListener('change', async () => {
    const file = fileInput.files[0];
    fileInput.value = '';
    if (!selected || !file) return;
    if (!/\.(m4a|mp3|wav|ogg|webm|aac)$/i.test(file.name) || !file.size || file.size > 25 * 1024 * 1024) {
      recordingStatus.textContent = 'Choose a supported audio file up to 25 MB.';
      return;
    }
    if (recordingUrl && !window.confirm('Replace the recording saved in this browser for this prospect?')) return;
    const version = selectionVersion;
    try {
      await recordingStorage(selected.id, 'put', file);
      if (version !== selectionVersion) return;
      showRecording(file);
      recordingStatus.textContent = 'Recording saved in this browser.';
    } catch {
      if (version === selectionVersion) recordingStatus.textContent = 'Couldn’t save here. Your original audio file is unchanged.';
    }
  });
  get('remove-recording').addEventListener('click', async () => {
    if (!selected || !window.confirm('Remove this browser’s copy? Your original file will stay in Files.')) return;
    const version = selectionVersion;
    try {
      await recordingStorage(selected.id, 'delete');
      if (version !== selectionVersion) return;
      showRecording(null);
      recordingStatus.textContent = 'Recording removed from this browser.';
    } catch {
      if (version === selectionVersion) recordingStatus.textContent = 'Couldn’t remove this copy. Try again.';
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
    notes.disabled = save.disabled = picker.disabled = filter.disabled = true;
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
        notes.disabled = picker.disabled = filter.disabled = false;
        save.disabled = notes.value === savedText;
      }
    }
  });
  picker.addEventListener('change', async () => {
    if (selected && !notes.disabled && notes.value !== savedText &&
        !window.confirm('Switch contacts without saving these notes?')) {
      filter.value = '';
      renderPicker();
      return;
    }
    const version = ++selectionVersion;
    selected = picker.value === '' ? null : contacts[Number(picker.value)];
    prospect.hidden = !selected;
    loadRecording(selected, version);
    phone.value = selected?.phone || '';
    business.value = selected?.company || '';
    savedText = notes.value = '';
    notes.disabled = save.disabled = true;
    if (selected?.purpose) purpose.value = selected.purpose;
    fillScript();
    if (!selected) return;
    ['name', 'company', 'phone', 'email'].forEach(field => {
      get('prospect-' + field).textContent = selected[field] || 'Not on file';
    });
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
  });
  purpose.addEventListener('change', fillScript);
  business.addEventListener('change', () => {
    // Preserve a script the caller already customized.
    if (purpose.value !== 'custom' && !question.value.trim()) fillScript();
  });
  form.addEventListener('input', resetReview);
  fillScript();

  async function loadDirectory() {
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
      if (!contacts.length) {
        status.textContent = 'No imported leads yet. Use Import Leads in AutoMake to add contacts.';
        return;
      }
      status.hidden = true;
      get('directory').hidden = false;
      renderPicker();
    } catch {
      status.textContent = 'Couldn’t load your leads. Refresh to retry, or enter a number below.';
    }
  }
  loadDirectory();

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
