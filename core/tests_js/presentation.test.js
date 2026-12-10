'use strict';
const assert = require('node:assert/strict');
global.document = {documentElement: {dataset: {}, style: {}}};
global.window = {};
require('../static/miniapp/utils.js');
const {displayName, formatMoney} = window.MiniAppUtils;
assert.equal(displayName("  Jane   Ndun'gu "), "JANE NDUN'GU");
assert.equal(displayName("Mary O'NEILL-Smith"), "MARY O'NEILL-SMITH");
for (const [value, expected] of [
  ['1000.00', '1,000'], ['1000.50', '1,000.5'], ['12.01', '12.01'],
  ['9007199254740993.01', '9,007,199,254,740,993.01'], ['-1000.20', '-1,000.2'],
  [1000, '1,000'], [0, '0'], ['-0.00', '0'], ['', ''], [null, ''],
  ['NaN', ''], ['not recorded', 'not recorded'],
]) assert.equal(formatMoney(value), expected);
console.log('Shared name and exact money presentation checks passed.');

global.document.addEventListener = () => {};
require('../static/miniapp/portal_helpers.js');
for (const [amount, expected] of [['0.00', 'KES 0'], ['1000.50', 'KES 1,000.5']]) {
  const html = window.PortalMiniAppHelpers.batchClientRows([{id:'synthetic-client', customer_name:'SYNTHETIC <CLIENT>',
    national_id:'70000001', invoice_number:'INV<&', invoice_amount:amount}], {}, 'synthetic-order');
  assert.ok(html.includes(expected));
  assert.ok(html.includes('SYNTHETIC &lt;CLIENT&gt;'));
  assert.ok(html.includes('title="Invoice INV&lt;&amp;"'));
  assert.ok(html.includes('/portal/cases/synthetic-client/'));
}
const noInvoice = window.PortalMiniAppHelpers.batchClientRows([{id:'synthetic-client', customer_name:'SYNTHETIC CLIENT',
  invoice_number:'', invoice_amount:null}], {}, 'synthetic-order');
assert.ok(noInvoice.includes('No invoice'));
assert.ok(!noInvoice.includes('KES 0'));
console.log('Compact order client identity, invoice-zero and exact money checks passed.');
