// Renderer rules of web/core.js. Run: node --test tests/
import test from 'node:test';
import assert from 'node:assert/strict';
import * as core from '../web/core.js';

const state = () => ({ form: { name: 'nas01', port: 443, active: true, tags: [] }, devices: [{ id: 1 }, { id: 2 }], n: 0 });

test('get follows dots and list indexes, missing is undefined', () => {
  assert.equal(core.get(state(), 'form.name'), 'nas01');
  assert.equal(core.get(state(), 'devices.1.id'), 2);
  assert.equal(core.get(state(), 'form.nope.deeper'), undefined);
  assert.equal(core.get(state(), 'form.name.length'), undefined); // no reaching into strings
});

test('applyPatch sets, creates parents, removes keys and list items', () => {
  const s = state();
  const changed = core.applyPatch(s, [
    { path: 'form.port', value: 22 },
    { path: 'ui.dialog.open', value: true },
    { path: 'form.name', remove: true },
    { path: 'devices.0', remove: true },
  ]);
  assert.deepEqual(changed, ['form.port', 'ui.dialog.open', 'form.name', 'devices.0']);
  assert.equal(s.form.port, 22);
  assert.equal(s.ui.dialog.open, true);
  assert.equal('name' in s.form, false);
  assert.deepEqual(s.devices, [{ id: 2 }]);
});

test('text: @key, placeholders in both, missing key shows the key', () => {
  const i18n = { title: '{form.name} on port {form.port}' };
  assert.equal(core.text('@title', i18n, state()), 'nas01 on port 443');
  assert.equal(core.text('Host: {form.name}{form.nope}', i18n, state()), 'Host: nas01');
  assert.equal(core.text('@nope', i18n, state()), 'nope');
  assert.deepEqual(core.textDeps('@title', i18n), ['form.name', 'form.port']);
  assert.deepEqual(core.textDeps('plain', i18n), []);
});

test('conditions follow the protocol rules', () => {
  const s = state();
  assert.equal(core.cond(undefined, s), true);
  assert.equal(core.cond(false, s), false);
  assert.equal(core.cond('{form.active}', s), true);
  assert.equal(core.cond('{!form.active}', s), false);
  for (const falsy of ['{n}', '{form.tags}', '{form.nope}']) assert.equal(core.cond(falsy, s), false, falsy);
  assert.equal(core.cond({ path: 'form.port', eq: 443 }, s), true);
  assert.equal(core.cond({ path: 'form.port', eq: '443' }, s), false);
  assert.equal(core.cond({ path: 'form.name', ne: 'nas01' }, s), false);
  assert.equal(core.cond({ path: 'form.nope', eq: null }, s), true);
  assert.deepEqual(core.condDeps('{!form.active}'), ['form.active']);
  assert.deepEqual(core.condDeps({ path: 'form.port', eq: 1 }), ['form.port']);
  assert.deepEqual(core.condDeps(true), []);
});

test('affects: same path, parent or child, but not a sibling with the same prefix', () => {
  assert.equal(core.affects('form.name', 'form.name'), true);
  assert.equal(core.affects('form', 'form.name'), true);
  assert.equal(core.affects('devices.3.ms', 'devices'), true);
  assert.equal(core.affects('form.name', 'form.name2'), false);
  assert.equal(core.affects('form.port', 'form.name'), false);
});

test('expand: {.x}, {!.x}, {.} and path .x become absolute, nested elements get _index', () => {
  const el = { type: 'row', visible: { path: '.paid', eq: true }, children: [
    { type: 'input', value: '{.name}', label: 'Name {q}' },
    { type: 'checkbox', value: '{.}', disabled: '{!.paid}' }] };
  const out = core.expand(el, 'rows', 2);
  assert.deepEqual(out.visible, { path: 'rows.2.paid', eq: true });
  assert.equal(out.children[0].value, '{rows.2.name}');
  assert.equal(out.children[0].label, 'Name {q}');
  assert.equal(out.children[1].value, '{rows.2}');
  assert.equal(out.children[1].disabled, '{!rows.2.paid}');
  assert.equal(out._index, 2);
  assert.equal(out.children[1]._index, 2);
  assert.equal(el.children[0].value, '{.name}');
});

test('expand: a nested repeat gets its items absolute, keeps its children, and carries the outer indexes', () => {
  const inner = { type: 'repeat', items: '{.phones}', children: [{ type: 'input', value: '{.number}' }] };
  const out = core.expand({ type: 'column', children: [inner] }, 'contacts', 1);
  assert.equal(out.children[0].items, '{contacts.1.phones}');
  assert.equal(out.children[0].children[0].value, '{.number}');  // expanded later, per inner entry
  assert.deepEqual(out.children[0]._indexes, [1]);
  const entry = core.expand(out.children[0].children[0], 'contacts.1.phones', 0, out.children[0]._indexes);
  assert.equal(entry.value, '{contacts.1.phones.0.number}');
  assert.deepEqual(entry._indexes, [1, 0]);
  assert.equal(entry._index, 0);
});

test('expand: tabs and a table in an entry (R3.56) get absolute bindings and the entry index', () => {
  const el = { type: 'tabs', value: '{.tab}', children: [{ type: 'tab', title: 'T', children: [
    { type: 'table', rows: '{.invoices}', selected: '{.inv}', columns: [{ key: 'no', title: 'No' }] }] }] };
  const out = core.expand(el, 'contacts', 1);
  assert.equal(out.value, '{contacts.1.tab}');
  const table = out.children[0].children[0];
  assert.equal(table.rows, '{contacts.1.invoices}');
  assert.equal(table.selected, '{contacts.1.inv}');
  assert.deepEqual(table.columns, [{ key: 'no', title: 'No' }]);
  assert.deepEqual(table._indexes, [1]);
});

test('valid: required, number range, length, pattern', () => {
  assert.equal(core.valid({ required: true }, ''), false);
  assert.equal(core.valid({ required: true }, null), false);
  assert.equal(core.valid({ min_length: 2 }, ''), true); // empty and not required passes
  assert.equal(core.valid({ min_length: 2, max_length: 4 }, 'a'), false);
  assert.equal(core.valid({ min_length: 2, max_length: 4 }, 'abcde'), false);
  assert.equal(core.valid({ min_length: 2, max_length: 4 }, 'abc'), true);
  const port = { kind: 'number', min: 1, max: 65535 };
  assert.equal(core.valid(port, 443), true);
  assert.equal(core.valid(port, 0), false);
  assert.equal(core.valid(port, 70000), false);
  assert.equal(core.valid(port, NaN), false);
  assert.equal(core.valid(port, '443'), false);
  assert.equal(core.valid({ pattern: '^[^@ ]+@[^@ ]+$' }, 'a@b'), true);
  assert.equal(core.valid({ pattern: '^[^@ ]+@[^@ ]+$' }, 'a b'), false);
  assert.equal(core.valid({ pattern: '(' }, 'x'), false); // broken pattern never lets a value pass
});

test('suggest: contains what was typed, no exact match, at most 8, no list no hits', () => {
  const vendors = ['Cisco', 'Dell', 'HP', 'MikroTik'];
  assert.deepEqual(core.suggest(vendors, 'c'), ['Cisco']);
  assert.deepEqual(core.suggest(vendors, 'TIK'), ['MikroTik']);
  assert.deepEqual(core.suggest(vendors, 'dell'), []); // nothing left to offer
  assert.deepEqual(core.suggest(vendors, ''), vendors);
  assert.equal(core.suggest(Array.from({ length: 20 }, (_, i) => `v${i}`), 'v').length, 8);
  assert.deepEqual(core.suggest(undefined, 'x'), []);
  assert.deepEqual(core.suggest([1, 12], '1'), ['12']); // numbers in the list are offered as text
});

test('badges: one per list entry, unknown values neutral, empty cell none', () => {
  const map = { online: 'success', offline: 'danger' };
  assert.deepEqual(core.badges('online', map), [{ text: 'online', color: 'success' }]);
  assert.deepEqual(core.badges(['offline', 'lab'], map), [{ text: 'offline', color: 'danger' }, { text: 'lab', color: 'neutral' }]);
  assert.deepEqual(core.badges(null, map), []);
  assert.deepEqual(core.badges('', map), []);
  assert.deepEqual(core.badges(0, { 0: 'warning' }), [{ text: '0', color: 'warning' }]);
  assert.deepEqual(core.badges('constructor', map), [{ text: 'constructor', color: 'neutral' }]); // no inherited keys
});

test('keyMatch: modifiers exact, Ctrl is Cmd on macOS, layout letters, Option fallback', () => {
  const ev = (key, mods = {}, code = '') => ({ key, code, ctrlKey: false, metaKey: false, altKey: false, shiftKey: false, ...mods });
  assert.equal(core.keyMatch('Ctrl+S', ev('s', { ctrlKey: true }), false), true);
  assert.equal(core.keyMatch('Ctrl+S', ev('s', { ctrlKey: true, shiftKey: true }), false), false);
  assert.equal(core.keyMatch('Ctrl+S', ev('s', { metaKey: true }), true), true);
  assert.equal(core.keyMatch('Ctrl+S', ev('s', { ctrlKey: true }), true), false);
  assert.equal(core.keyMatch('Ctrl+Shift+S', ev('S', { ctrlKey: true, shiftKey: true }, 'KeyS'), false), true);
  assert.equal(core.keyMatch('Ctrl+Z', ev('z', { ctrlKey: true }, 'KeyY'), false), true); // QWERTZ: the letter counts
  assert.equal(core.keyMatch('Alt+S', ev('ß', { altKey: true }, 'KeyS'), true), true);
  assert.equal(core.keyMatch('Ctrl+Shift+1', ev('!', { ctrlKey: true, shiftKey: true }, 'Digit1'), false), true);
  assert.equal(core.keyMatch('F5', ev('F5'), false), true);
  assert.equal(core.keyMatch('Delete', ev('Delete', { ctrlKey: true }), false), false);
  assert.equal(core.keyMatch('Ctrl+Enter', ev('Enter', { ctrlKey: true }), false), true);
  // window and dialog "keys"
  assert.equal(core.keyMatch('Escape', ev('Escape'), false), true);
  assert.equal(core.keyMatch('PageDown', ev('PageDown', { shiftKey: true }), false), false);
  assert.equal(core.keyMatch('Alt+Shift+ArrowUp', ev('ArrowUp', { altKey: true, shiftKey: true }), false), true);
  assert.equal(core.keyMatch('Alt+1', ev('¡', { altKey: true }, 'Digit1'), true), true);
  assert.equal(core.keyMatch('Ctrl+Tab', ev('Tab', { ctrlKey: true }), false), true);
});

test('markdown: blocks, inline marks, and only http(s) links', () => {
  const blocks = core.markdown('# Title\n\nSome **bold** and *it* and `code`.\nsame paragraph\n\n- one\n- [two](https://example.org)\n');
  assert.deepEqual(blocks.map((b) => b.kind), ['h1', 'p', 'ul']);
  assert.deepEqual(blocks[1].parts, [
    { t: 'Some ' }, { t: 'bold', b: true }, { t: ' and ' }, { t: 'it', i: true }, { t: ' and ' }, { t: 'code', code: true }, { t: '. same paragraph' },
  ]);
  assert.deepEqual(blocks[2].items, [[{ t: 'one' }], [{ t: 'two', href: 'https://example.org' }]]);
  const evil = core.markdown('[x](javascript:alert(1)) <img src=x onerror=alert(1)>');
  assert.equal(JSON.stringify(evil).includes('href'), false); // stays plain text
});
