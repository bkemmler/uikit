// Renderer rules of web/core.js. Run: node --test tests/
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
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

test('badges: free colours, and a map from the state may hold anything', () => {
  const colors = (map) => core.badges(['a'], map)[0].color;
  assert.equal(colors({ a: '#33AAcc' }), '#33AAcc');
  for (const bad of ['red', '#36c', '#3366cc80', '#3366cc;x', 'Primary', '', 5, null, {}, []]) assert.equal(colors({ a: bad }), 'neutral');
  for (const map of [undefined, null, 'a', 5, [], {}]) assert.equal(colors(map), 'neutral');
});

test('filterRows: every word in some column, shown text, no checkbox columns, tree keeps the rows above', () => {
  const cols = [{ key: 'name' }, { key: 'tags', badges: { lab: 'primary' } }, { key: 'on', edit: 'checkbox' }];
  const rows = [{ id: 1, name: 'Größe A', tags: ['lab', 'old'], on: true }, { id: 2, name: 'b 12', tags: null, on: true, note: 'lab' }];
  const ids = (query) => core.filterRows(rows, cols, query).map((r) => r.id);
  assert.deepEqual(ids('LAB  GRÖß'), [1]);
  assert.deepEqual(ids('lab'), [1]); // id 2 has it only in a field without a column
  assert.deepEqual(ids('12'), [2]);
  assert.deepEqual(ids('true'), []);
  assert.deepEqual(ids('a b'), [1]); // both words, any column
  for (const none of ['', '  ', null, undefined]) assert.equal(core.filterRows(rows, cols, none), rows);
  const tree = [{ id: 1, name: 'x', children: [{ id: 2, name: 'hit' }, { id: 3, name: 'y' }] }, { id: 4, name: 'hit', children: [{ id: 5, name: 'y' }] }];
  assert.deepEqual(core.filterRows(tree, cols, 'hit', true), [{ id: 1, name: 'x', children: [{ id: 2, name: 'hit' }] }, { id: 4, name: 'hit' }]);
  assert.equal(tree[0].children.length, 2); // the state is untouched
});

test('csv: BOM, semicolon, quotes, formulas as text, numbers as numbers, tree without indentation', () => {
  const cols = [{ key: 'a' }, { key: 'on', edit: 'checkbox' }, { key: 'tags', badges: {} }];
  const rows = [
    { a: 'x;"y"', on: true, tags: ['p', 'q'], children: [{ a: '=1+1', on: false }] },
    { a: -5, tags: '@me' }, { a: '-5,2' }, { a: '-5+cmd' }, { a: '+49 1' }, { a: 'l1\nl2' }, { a: null },
  ];
  assert.equal(core.csv(rows, cols, ['A', '-B', 'C;D'], true), [
    "\ufeffA;'-B;\"C;D\"", '"x;""y""";1;p, q', "'=1+1;0;", "-5;0;'@me", '-5,2;0;', "'-5+cmd;0;", "'+49 1;0;", '"l1\nl2";0;', ';0;', '',
  ].join('\r\n'));
});

test('format: dates, times and numbers as the region writes them, the same in the native program', () => {
  process.env.TZ = 'Europe/Berlin';
  for (const [value, as, code, expected] of JSON.parse(readFileSync(new URL('./regions.json', import.meta.url)))) {
    assert.equal(core.format(value, as, core.region(code)), expected, `${value} ${as} ${code}`);
  }
  assert.equal(core.format(1234.5, undefined, core.region('de-DE')), '1234.5');
});

test('fields take what the region writes and ISO, the value stays neutral', () => { // also read by native/src/rules.rs
  for (const [text, kind, code, expected] of JSON.parse(readFileSync(new URL('./fields.json', import.meta.url)))) {
    assert.equal(core.typed(kind, text, core.region(code)), expected === false ? undefined : expected, `${text} ${kind} ${code}`);
  }
  const de = core.region('de-DE');
  // untouched, the value keeps what the field does not show; what is no date is not valid
  for (const [kind, old] of [['time', '08:05:30'], ['datetime', '2026-12-26 08:05:30.5'], ['date', '2026-12-26T00:00'], ['number', 1.25]]) {
    assert.equal(core.typed(kind, core.format(old, kind, de, ''), de, old), old);
  }
  assert.equal(core.typed('date', 'soon', de, 'soon'), undefined);
  assert.equal(core.typed('datetime', '26.12.2026', de, '2026-12-26'), undefined);
  assert.equal(core.hint('date', de, true), 'TT.MM.JJJJ');
  assert.equal(core.hint('datetime', core.region('en-US'), false), 'MM/DD/YYYY HH:MM AM');
  assert.equal(core.hint('number', de, true), '1234,5');
});

test('formats in texts, repeat entries, filter and csv', () => {
  const de = core.region('de-DE');
  const s = { due: '2026-12-26', price: 1234.5, list: [{ due: '2026-01-02' }] };
  assert.equal(core.text('@k', { k: 'Due {due|date}: {price|number:2} ({due})' }, s, de), 'Due 26.12.2026: 1.234,50 (2026-12-26)');
  assert.deepEqual(core.textDeps('{due|date} {price|number:2}', {}), ['due', 'price']);
  assert.equal(core.text('{due|day} {price|number:7}', {}, s, de), '{due|day} {price|number:7}'); // unknown: the checker reports it
  const entry = core.expand({ type: 'text', text: '{.due|date} {.|number:2}' }, 'list', 0);
  assert.equal(entry.text, '{list.0.due|date} {list.0|number:2}');
  const cols = [{ key: 'due', format: 'date' }, { key: 'price', format: 'number:2' }];
  assert.deepEqual(core.filterRows([s], cols, '26.12. 1.234', false, de), [s]);
  assert.deepEqual(core.filterRows([s], cols, '2026-12', false, de), []);
  // R14.58: the label of a choice is what is seen, a value that is no choice stays
  const kinds = [{ key: 'k', edit: 'select', badges: { 1: 'danger' }, names: [{ value: 1, label: 'High' }, { value: 'x', label: 'Extra' }] }];
  const picks = [{ k: 1 }, { k: 'x' }, { k: 7 }, { k: '1' }];
  assert.deepEqual(core.filterRows(picks, kinds, 'high'), [{ k: 1 }]);
  assert.equal(core.csv(picks, kinds, ['K'], false, de), '\ufeffK\r\nHigh\r\nExtra\r\n7\r\n1\r\n');
  assert.equal(core.csv([s, { due: null, price: -1234.5 }], cols, ['D', 'P'], false, de), '\ufeffD;P\r\n26.12.2026;1234,50\r\n;-1234,50\r\n');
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
  // single keys; "/" is Shift+7 on a German keyboard, where the key position Slash is "-"
  assert.equal(core.keyMatch('X', ev('x'), false), true);
  assert.equal(core.keyMatch('X', ev('X', { shiftKey: true }), false), false);
  assert.equal(core.keyMatch('X', ev('x', { ctrlKey: true }), false), false);
  assert.equal(core.keyMatch('/', ev('/', { shiftKey: true }, 'Digit7'), false), true);
  assert.equal(core.keyMatch('/', ev('/', { ctrlKey: true }, 'Slash'), false), false);
  assert.equal(core.keyMatch('/', ev('-', {}, 'Slash'), false), false);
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
