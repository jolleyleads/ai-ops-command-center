'use strict';
const assert = require('node:assert/strict');
const test = require('node:test');
const {finderRows} = require('../static/lead-finder.js');

test('keeps independently sourced direct numbers for multiple decision-makers', () => {
  const source = 'https://example.com/team';
  const result = {discovery:{results:[{
    company:'Example Electric',website:'https://example.com',direct_phone:'',
    decision_makers:[
      {name:'Alex',role:'Owner',direct_phone:'757-555-0142',source_url:source},
      {name:'Casey',role:'Manager',direct_phone:'757-555-0143',source_url:source},
    ],
  }]}};
  const rows = finderRows(result);
  assert.deepEqual(rows.map(x=>[x.name,x.phone,x.phoneSource]), [
    ['Alex','757-555-0142',source], ['Casey','757-555-0143',source],
  ]);
  assert.ok(rows.every(x=>x.phoneType==='Direct number'));
});

test('does not label the shared business phone as personal or duplicate the same email', () => {
  const rows = finderRows({results:[{
    company:'Example Electric',contact_phone:'757-555-0144',contact_email:'office@example.com',
    decision_makers:[
      {name:'Alex',email:'alex@example.com',source_url:'https://example.com/team'},
      {name:'Duplicate',email:'ALEX@example.com',source_url:'https://example.com/team'},
      {name:'No evidence',direct_phone:'757-555-0142'},
    ],
  }]});
  assert.equal(rows.length,2);
  assert.equal(rows[0].phone,'');
  assert.equal(rows[1].phone,'757-555-0144');
  assert.equal(rows[1].phoneType,'Business or unconfirmed number');
});
