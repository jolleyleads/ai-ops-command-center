'use strict';
const assert = require('node:assert/strict');
const test = require('node:test');
const fs = require('node:fs');
const vm = require('node:vm');
const {parseSheet, presetSheet} = require('../static/call-pricing.js');

test('validates a complete sheet and generic preset without shipping owner prices', () => {
  const prices = Array.from({length:17}, (_, i) => ['$' + (100+i), '$10']);
  const sheet = presetSheet(JSON.stringify(prices));
  const rows = parseSheet(sheet);
  assert.equal(rows.length, 17);
  assert.equal(rows[6][0], 'All five, email only');
  assert.equal(rows[6][1], '$106');
  assert.equal(rows[16][2], '$10');
  for (const bad of ['a | b', '', 'a | b | c | d | e']) assert.throws(() => parseSheet(bad));
  assert.throws(() => presetSheet(JSON.stringify([['$1','$2']])));
  prices[0][0] = '<script>';
  assert.throws(() => presetSheet(JSON.stringify(prices)));
});

function createHarness(authorized, savedNotes = '') {
  const elements = new Map();
  class Element {
    constructor() { this.hidden = false; this.textContent = ''; this.value = ''; this.children = []; this.handlers = {}; }
    append(...children) { this.children.push(...children); }
    replaceChildren(...children) { this.children = children; }
    addEventListener(type, handler) { this.handlers[type] = handler; }
  }
  const el = id => {if (!elements.has(id)) elements.set(id,new Element());return elements.get(id);};
  el('pricing-workspace').hidden = true;
  const calls = [];
  let project = savedNotes ? {id:'abc', title:'Click to Call - Pricing & Deliverables', notes:savedNotes} : null;
  const mockFetch = async (path, options) => {
    calls.push({path, options});
    let data, ok = authorized;
    if (!ok) data = {error:'Sign in'};
    else if (options.method === 'POST') {
      assert.equal(options.headers['X-CSRF-Token'], 'token');
      project = {...JSON.parse(options.body), id:'abc', notes:''}; data = {id:'abc'};
    } else if (options.method === 'PUT') {
      assert.equal(options.headers['X-CSRF-Token'], 'token');
      project.notes = JSON.parse(options.body).notes; data = {ok:true};
    } else if (path.endsWith('/abc')) data = {...project};
    else data = {projects:project ? [{id:project.id,title:project.title}] : [], csrf_token:'token'};
    return {ok, json:async () => data};
  };
  const prices = Array.from({length:17}, () => ['$500','$25']);
  const window = {location:{hash:'#pricing=' + encodeURIComponent(JSON.stringify(prices))}};
  vm.runInNewContext(fs.readFileSync(require.resolve('../static/call-pricing.js'),'utf8'), {
    document:{getElementById:el, createElement:() => new Element()},window,fetch:mockFetch, URLSearchParams, JSON, Error
  });
  return {el,calls, getProject:()=>project};
}
const tick = () => new Promise(resolve => setImmediate(resolve));
test('owner-only loading and verified save, with no writes until explicitly saved', async () => {
  const h = createHarness(true);
  await tick();
  assert.equal(h.el('pricing-workspace').hidden, false);
  assert.equal(h.el('pricing-rows').children.length, 17);
  assert.equal(h.calls.length, 1);
  await h.el('pricing-save').handlers.click();
  assert.equal(h.getProject().notes, h.el('pricing-text').value);
  assert.match(h.el('pricing-status').textContent,/Saved privately/);
  assert.equal(h.calls.filter(c=>c.options.method==='PUT').length,1);
});
test('unauthorized client sees no quote, no project creation, no write', async () => {
  const h = createHarness(false);
  await tick();
  assert.equal(h.el('pricing-workspace').hidden, true);
  assert.equal(h.el('pricing-rows').children.length, 0);
  await h.el('pricing-save').handlers.click();
  assert.equal(h.calls.length,1);
});
