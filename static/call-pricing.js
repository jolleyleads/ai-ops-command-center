'use strict';

// This file contains only generic deliverables, never an owner's actual prices.
// The optional fragment is reviewed in the owner workspace and saved privately.
(() => {
  const PROJECT = 'Click to Call - Pricing & Deliverables';
  const ROOT = '/api/operator/projects';
  const MAX = 11000;
  const ITEMS = [
    ['F1. Quote follow-up', 'Follow up on unaccepted quotes on approved schedule; stop on replies, closure, booking or opt-out.'],
    ['F2. Past-customer campaigns (setup + first campaign)', 'Approve list, message and send date; deduplicate, suppress opt-outs, send in batches and route interested replies.'],
    ['F2. Each additional campaign', 'One additional approved campaign.'],
    ['F3. Appointment reminders', 'Confirmation at booking, day-before and morning-of reminders; handle rescheduling and cancellation.'],
    ['F4. Maintenance reminders', 'Service-specific intervals; invite to book, one follow-up, then wait until next cycle.'],
    ['F5. Reply handling + weekly summary', 'Customer message log, human escalation, weekly counts for sends, replies, recovered quotes, visits, opt-outs, failures and open items.'],
    ['All five, email only', 'All five workflows with shared infrastructure, email delivery, development, configuration, testing and deployment.'],
    ['All five, email + text', 'Email plus SMS implementation; launch email first while client texting registration is pending.'],
    ['Jobber connection', 'Authorized supported API and agreed fields.'],
    ['Housecall Pro connection', 'Authorized supported API, eligible plan and agreed fields.'],
    ['ServiceTitan connection', 'Authorized developer and tenant access, supported API and agreed fields.'],
    ['CSV import instead of live connection', 'Import supported customer/quote/job data.'],
    ['Same system for next client - email', 'Repeat setup reusing the completed system and existing connector.'],
    ['Same system for next client - email + text', 'Repeat setup reusing the completed system and existing connector.'],
    ['Small wording or timing change', 'Included within monthly support; otherwise standard change fee.'],
    ['Outside costs - email', 'Estimated usage, hosting, AI and tools. Actual costs billed separately.'],
    ['Outside costs - email + SMS', 'Estimated usage, hosting, AI and tools. Actual costs billed separately.']
  ];
  const TERMS = 'CRM integrations and outside costs are separate. One location per quote. Additional locations, custom migrations and material scope changes require a separate quote. SMS requires client registration and documented consent. No automatic invoicing or outreach.';
  function parseSheet(text) {
    if (typeof text !== 'string' || !text.trim() || text.length > MAX) throw new Error('Enter a price sheet of up to 11,000 characters.');
    const rows = text.trim().split(/\r?\n/).filter(s => s.trim()).map((line, i) => {
      const cells = line.split('|').map(x => x.trim());
      if (cells.length !== 4 || cells.some(x => !x || x.length > 650)) throw new Error('Line ' + (i + 1) + ': use name | setup | monthly | scope.');
      return cells;
    });
    if (!rows.length || rows.length > 60) throw new Error('Enter 1–60 deliverables.');
    return rows;
  }
  function presetSheet(value) {
    if (!value || value.length > 1800) return '';
    // Accept only a complete array of two price strings per fixed template item.
    const data = JSON.parse(value);
    if (!Array.isArray(data) || data.length !== ITEMS.length || data.some(pair =>
      !Array.isArray(pair) || pair.length !== 2 || pair.some(v =>
        typeof v !== 'string' || !/^[\d$,.–+ /-]{1,50}$/.test(v)))) throw new Error('This pricing setup link is incomplete or invalid.');
    return ITEMS.map(([title, scope], i) => [title, ...data[i], scope].join(' | ')).join('\n');
  }
  if (typeof module === 'object') module.exports = {parseSheet, presetSheet};
  if (typeof document === 'undefined') return;
  const get = id => document.getElementById(id);
  const status = get('pricing-status'), workspace = get('pricing-workspace'), editor = get('pricing-editor'), input = get('pricing-text'), save = get('pricing-save'), preview = get('pricing-preview');
  if (!workspace) return;
  let csrf = '', projectId = '', saved = '', busy = false;
  let preset = '', presetError = '';
  try { preset = presetSheet(new URLSearchParams(window.location.hash.slice(1)).get('pricing')); }
  catch (e) { presetError = e.message; }
  async function request(path, method = 'GET', payload) {
    const headers = method === 'GET' ? {} : {'X-CSRF-Token': csrf, 'Content-Type': 'application/json'};
    const res = await fetch(path, {method, headers, credentials: 'same-origin', cache: 'no-store',
      body: payload === undefined ? undefined : JSON.stringify(payload)});
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || 'Could not access the price sheet.');
    return data;
  }
  function render(text) {
    const rows = parseSheet(text);
    const elements = rows.map(([name, setup, monthly, scope]) => {
      const row = document.createElement('tr');
      if (name.startsWith('All five')) row.className = 'bundle';
      const label = document.createElement('td'), title = document.createElement('strong'), desc = document.createElement('small');
      title.textContent = name; desc.textContent = scope; label.append(title, desc);
      row.append(label);
      for (const value of [setup, monthly]) {
        const cell = document.createElement('td'); cell.textContent = value; row.append(cell);
      }
      return row;
    });
    get('pricing-rows').replaceChildren(...elements);
    get('pricing-terms').textContent = TERMS;
  }
  async function load() {
    try {
      const data = await request(ROOT);
      csrf = data.csrf_token;
      const matches = data.projects.filter(p => p.title === PROJECT);
      if (matches.length > 1) throw new Error('Multiple price-sheet projects found. Rename duplicates in Projects before editing.');
      if (matches.length === 1) {
        projectId = matches[0].id;
        saved = (await request(ROOT + '/' + encodeURIComponent(projectId))).notes;
      }
      workspace.hidden = false;
      if (saved.trim()) { input.value = saved; render(saved); }
      if (preset) {
        input.value = preset; render(preset); editor.open = true;
        status.textContent = 'Imported quote preview. Save to keep these prices in your private workspace.';
      } else if (presetError) status.textContent = presetError;
      else if (saved.trim()) status.textContent = 'Your saved quote reference.';
      else { status.textContent = 'No pricing saved yet. Open your setup link or enter your price sheet.'; editor.open = true; }
    } catch(e) { status.textContent = e.message; }
  }
  preview.addEventListener('click', () => {
    try { render(input.value); status.textContent = 'Preview only. Save when ready.'; }
    catch (e) {status.textContent = e.message;}
  });
  save.addEventListener('click', async () => {
    if (busy || workspace.hidden) return;
    const text = input.value.trim();
    try { render(text); }
    catch (e) { status.textContent = e.message; return; }
    busy = true; input.disabled = preview.disabled = save.disabled = true;
    try {
      if (!projectId) {
        const list = await request(ROOT);
        csrf = list.csrf_token;
        const matches = list.projects.filter(p => p.title === PROJECT);
        if (matches.length) throw new Error('A price sheet was created elsewhere. Refresh before saving.');
        const created = await request(ROOT, 'POST', {title: PROJECT});
        projectId = created.id;
      } else {
        const current = await request(ROOT + '/' + encodeURIComponent(projectId));
        if (current.notes !== saved) throw new Error('The saved sheet changed elsewhere. Refresh and review before replacing it.');
      }
      await request(ROOT + '/' + encodeURIComponent(projectId), 'PUT', {notes: text});
      const verified = await request(ROOT + '/' + encodeURIComponent(projectId));
      if (verified.notes !== text) throw new Error('Could not verify the saved price sheet. Refresh before retrying.');
      saved = text;
      editor.open = false;
      status.textContent = 'Saved privately. This price sheet will appear whenever you open Click to Call.';
    } catch (e) { status.textContent = e.message; }
    finally { busy = false; input.disabled = preview.disabled = save.disabled = false; }
  });
  load();
})();
