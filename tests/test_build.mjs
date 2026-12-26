// Self-test of designer/web/build.js:  node --test tests/test_build.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  PALETTE, add, addItem, aim, bindings, change, drop, duplicate, elements, erase, moveItem, removeItem, shift,
} from '../designer/web/build.js';
import { get } from '../designer/web/edit.js';

const read = (name) => readFileSync(new URL(name, import.meta.url), 'utf8');
const schema = JSON.parse(read('../schema/template.schema.json'));
const rules = {
  in_repeat: ['row', 'column', 'grid', 'text', 'input', 'select', 'checkbox', 'switch', 'button', 'stat', 'progress', 'image', 'repeat', 'table', 'tabs', 'tab'],
  window_only: ['menu', 'toolbar', 'statusbar', 'dialog', 'tray'],
};
const root = ['root'];
const kid = (...at) => ['root', ...at.flatMap((i) => ['children', i])];
const blank = { template: read('../designer/blank.ui.json'), state: '{}\n' };
const doc = (t) => JSON.parse(t.template);
const data = (t) => JSON.parse(t.state);
const el = (t, path) => get(doc(t), path);
const build = (...types) => types.reduce((t, type) => add(t, type, root, rules), blank);
const pair = ({ template, state }) => ({ template, state });

test('the palette has every element of the schema', () => {
  const types = schema.$defs.element.oneOf.map((o) => o.$ref.split('/').pop().slice(3));
  assert.deepEqual([...Object.values(PALETTE).flat(), 'window'].sort(), [...new Set([...types, 'tab', 'window'])].sort());
});

test('new elements get names and test data', () => {
  const t = build('input', 'input', 'table', 'button', 'dialog', 'menu', 'toolbar', 'statusbar', 'text');
  assert.deepEqual(doc(t).root.children.map((c) => c.type),
    ['menu', 'toolbar', 'text', 'input', 'input', 'table', 'button', 'text', 'dialog', 'statusbar']);
  const [one, two] = doc(t).root.children.filter((c) => c.type === 'input');
  assert.deepEqual([one.value, two.value], ['{input1}', '{input2}']);
  assert.equal(data(t).input2, '');
  assert.equal(data(t).open1, false);
  assert.equal(data(t).rows1.length, 3);
});

test('an element lands in the selected container or behind the selected element', () => {
  let t = add(build('column'), 'text', kid(1), rules);
  assert.deepEqual(t.select, kid(1, 0));
  t = add(t, 'button', kid(1, 0), rules);
  assert.deepEqual(t.select, kid(1, 1));
  assert.deepEqual(add(t, 'dialog', kid(1, 1), rules).select, kid(2));
  assert.throws(() => add(t, 'tab', root, rules), /only goes into "tabs"/);
  const s = add(build('split'), 'text', kid(1), rules); // a split is full: the text goes behind it
  assert.deepEqual(s.select, kid(2));
  assert.deepEqual(add(build('tabs'), 'tab', kid(1, 0), rules).select, kid(1, 1)); // from inside a tab: next tab
});

test('inside a repeat names are relative and the data goes into every entry', () => {
  const t = add(build('repeat'), 'checkbox', kid(1, 0), rules);
  assert.equal(el(t, t.select).value, '{.checkbox1}');
  assert.deepEqual(data(t).list1.map((e) => e.checkbox1), [false, false, false]);
  assert.deepEqual(add(t, 'tree', kid(1, 0), rules).select, kid(2)); // not possible inside
  const twice = duplicate(pair(t), t.select);
  assert.equal(el(twice, twice.select).value, '{.checkbox2}');
  assert.equal(data(twice).list1[2].checkbox2, false);
  const renamed = change(t, [...t.select, 'value'], '{.done}', 'bind');
  assert.deepEqual(Object.keys(data(renamed).list1[0]), ['id', 'name', 'value', 'done']);
  const list = change(renamed, [...kid(1), 'items'], '{people}', 'bind');
  assert.equal(data(list).people[0].done, false);
  assert.equal(el(list, t.select).value, '{.done}');
});

test('delete keeps the rules of split, repeat and tabs', () => {
  assert.throws(() => erase(blank, root), /window/);
  assert.deepEqual(erase(blank, kid(0)).select, root);
  const split = add(build('split'), 'text', kid(1, 0), rules);
  assert.equal(doc(erase(split, kid(1, 0))).root.children[1].children.length, 2);
  const one = erase(build('tabs'), kid(1, 0));
  assert.throws(() => erase(one, kid(1, 0)), /at least one tab/);
});

test('move up, down, in and out', () => {
  const t = build('column', 'text');
  assert.deepEqual(shift(t, kid(2), 'in', rules).select, kid(1, 0));
  assert.deepEqual(shift(shift(t, kid(2), 'in', rules), kid(1, 0), 'out', rules).select, kid(2));
  assert.deepEqual(shift(t, kid(2), 'up', rules).select, kid(1));
  assert.deepEqual(shift(t, kid(0), 'down', rules).select, kid(1));
  assert.throws(() => shift(t, kid(0), 'up', rules), /first/);
  assert.throws(() => shift(t, kid(2), 'down', rules), /last/);
  assert.throws(() => shift(t, kid(0), 'in', rules), /no element above/);
  assert.throws(() => shift(t, kid(1), 'out', rules), /directly in the window/);
  assert.throws(() => shift(build('text', 'tree'), kid(2), 'in', rules), /cannot contain/);
});

test('a dragged element lands where it is pointed at', () => {
  const t = build('column', 'text', 'split', 'tabs'); // 0 is the text of the blank template
  const to = (source, path, want) => aim(doc(t), source, path, want, rules);
  const text = { path: kid(2) };
  assert.deepEqual(to(text, kid(1)), { at: kid(1), index: 0 }); // into the column
  assert.deepEqual(to(text, kid(1), { edge: true, before: true }), { at: root, index: 1 });
  assert.deepEqual(to(text, kid(0), { before: true }), { at: root, index: 0 }); // a text takes nothing: beside it
  for (const want of [{}, { before: true }]) assert.equal(to(text, kid(2), want), null);
  assert.equal(to(text, kid(1), { edge: true }), null); // it is there already
  assert.equal(to({ path: kid(3) }, kid(3, 0)), null); // not into itself
  assert.deepEqual(to({ path: kid(3, 0) }, kid(3, 1), { edge: true }), { at: kid(3), index: 2 }); // swap in a split
  assert.throws(() => to({ path: kid(3, 0) }, kid(1)), /exactly two/);
  assert.deepEqual(to({ path: kid(4, 0) }, kid(4, 1)), { at: kid(4), index: 2 }); // tabs change places
  assert.throws(() => to({ path: kid(4, 0) }, kid(1)), /only goes into "tabs"/);
  assert.throws(() => to({ path: root }, kid(1)), /window itself/);
  assert.deepEqual(to({ type: 'menu' }, kid(4, 0)), { at: root, index: 0 });
  assert.deepEqual(to({ type: 'text' }, root, { next: 2 }), { at: root, index: 2 });

  const moved = drop(t, text, to(text, kid(4, 1)));
  assert.deepEqual(moved.select, kid(3, 1, 0)); // the tabs moved up by one
  assert.equal(el(moved, moved.select).type, 'text');
  const made = drop(t, { type: 'input' }, to({ type: 'input' }, kid(3, 1)));
  assert.deepEqual([made.select, data(made)], [kid(3, 1, 0), { input1: '' }]);
});

// A window with a list and the elements given; the repeat is kid(0), its row kid(0, 0).
const people = (state, ...children) => ({
  template: JSON.stringify({ uikit: 1, root: { type: 'window', title: 'T', children: [
    { type: 'repeat', items: '{people}', children: [{ type: 'row', children: [{ type: 'text', text: '{.first} {.}' }] }] }, ...children] } }),
  state: JSON.stringify({ people: [{ first: 'Ada' }, { first: 'Bob' }], ...state }),
});
const into = (t, path) => drop(t, { path }, aim(doc(t), { path }, kid(0, 0), {}, rules));

test('moved into a repeat the content belongs to the entry, conditions and lists stay', () => {
  const t = people({ city: 'Bonn', open: true, towns: ['Bonn'], tip: 'x' },
    { type: 'input', label: 'City {tip}', value: '{city}', enabled: '{open}', visible: { path: 'city', ne: 'city' }, suggestions: '{towns}' },
    { type: 'text', text: '{tip}' });
  const moved = into(t, kid(1));
  const input = el(moved, moved.select);
  assert.deepEqual([input.label, input.value, input.enabled, input.visible.path, input.suggestions],
    ['City {.tip}', '{.city}', '{open}', 'city', '{towns}']);
  assert.equal(moved.note, '{tip} is now {.tip}, {city} is now {.city}');
  assert.deepEqual(data(moved).people[1], { first: 'Bob', tip: 'x', city: 'Bonn' });
  assert.deepEqual([data(moved).city, data(moved).tip], ['Bonn', 'x']); // both still used outside

  // the same with the buttons In and Out: a repeat is entered and left together with its one element
  const alone = shift(people({ city: 'Bonn' }, { type: 'input', label: 'City', value: '{city}' }), kid(1), 'in', rules);
  assert.deepEqual(alone.select, kid(0, 0, 1));
  assert.deepEqual(data(alone), { people: [{ first: 'Ada', city: 'Bonn' }, { first: 'Bob', city: 'Bonn' }] });
  const back = shift(alone, alone.select, 'out', rules);
  assert.deepEqual([back.select, el(back, kid(1)).value, data(back).city], [kid(1), '{city}', 'Bonn']);
});

test('moved out of a repeat every binding of the entry gets a free name', () => {
  const t = people({ first: 'taken', towns: [] });
  const out = drop(t, { path: kid(0, 0, 0) }, { at: root, index: 1 });
  assert.equal(el(out, kid(1)).text, '{first1} {value}');
  assert.equal(data(out).first1, 'Ada');
  assert.deepEqual(data(out).people, data(t).people); // other elements may show the list
  assert.equal(out.note, '{.first} is now {first1}, {.} is now {value}');
});

test('an inner list keeps its bindings, an empty list loses no test data', () => {
  const inner = { type: 'column', children: [{ type: 'repeat', items: '{tags}', children: [{ type: 'text', text: '{.} {city}' }] }] };
  const t = into(people({ tags: ['a'], city: 'Bonn' }, inner), kid(1));
  assert.deepEqual([el(t, t.select).children[0], t.note], [inner.children[0], '']);
  const none = into(people({ people: [], city: 'Bonn' }, { type: 'text', text: '{city}' }), kid(1));
  assert.deepEqual([el(none, none.select).text, data(none)], ['{.city}', { people: [], city: 'Bonn' }]);
  const whole = into(people({}, { type: 'text', text: '{people}' }), kid(1));
  assert.equal(el(whole, whole.select).text, '{people}');
});

test('a copy has its own names, the rest is shared', () => {
  let t = add(build('column'), 'input', kid(1), rules);
  t = add(t, 'button', kid(1), rules);
  t = change(t, [...kid(1, 1), 'enabled'], '{input1}');
  t = change(t, [...kid(1, 1), 'text'], 'Save {customer}');
  t = duplicate(t, kid(1));
  const [input, button] = el(t, kid(2)).children;
  assert.equal(input.value, '{input2}');
  assert.deepEqual([button.enabled, button.text, button.on_click], ['{input2}', 'Save {customer}', 'button2.click']);
  assert.equal(data(t).input2, '');
});

test('a new name renames everywhere, a known name is only pointed to', () => {
  let t = build('input', 'input', 'text', 'button');
  const at = (type, n = 0) => elements(doc(t)).filter((e) => e.el.type === type)[n].path;
  t = change(t, [...at('text', 1), 'text'], '{input1} and {input1.x|number:2} not {input11}');
  t = change(t, [...at('button'), 'visible'], { path: 'input1', eq: 'input1' });
  t = change(t, [...at('input'), 'value'], '{customer.name}', 'bind');
  assert.equal(el(t, at('text', 1)).text, '{customer.name} and {customer.name.x|number:2} not {input11}');
  assert.deepEqual(el(t, at('button')).visible, { path: 'customer.name', eq: 'input1' });
  assert.deepEqual(data(t), { input2: '', customer: { name: '' } });
  t = change(t, [...at('input'), 'value'], '{input2}', 'bind');
  assert.equal(el(t, at('text', 1)).text.slice(0, 15), '{customer.name}');
  assert.deepEqual(bindings(doc(t)), ['customer.name', 'customer.name.x', 'input11', 'input2']);
  t = change(t, [...at('button'), 'on_click'], 'save', 'event');
  assert.equal(el(t, at('button')).on_click, 'save');
  t = change(t, [...at('button'), 'enabled'], '{!locked}');
  assert.equal(data(t).locked, false);
});

test('ids are renamed where they are used, column keys in the rows', () => {
  let t = change(build('table', 'button'), [...kid(2), 'csv'], 'table1');
  t = change(t, [...kid(1), 'id'], 'people', 'id');
  assert.equal(el(t, kid(2)).csv, 'people');
  t = change(t, [...kid(1), 'columns', 0, 'key'], 'title', 'key');
  assert.deepEqual(Object.keys(data(t).rows1[0]), ['id', 'title', 'value']);
  t = addItem(t, [...kid(1), 'columns']);
  assert.equal(data(t).rows1[1].column1, '');
  t = moveItem(t, [...kid(1), 'columns', 2], -1);
  assert.deepEqual(el(t, kid(1)).columns.map((c) => c.key), ['title', 'column1', 'value']);
  t = addItem(t, [...kid(1), 'context_menu']);
  assert.equal(el(t, kid(1)).context_menu[0].on_click, 'entry1.click');
  assert.equal(el(removeItem(t, [...kid(1), 'context_menu', 0]), kid(1)).context_menu, undefined);
});

test('the catalog survives a rename there and back', () => {
  const catalog = { template: read('../catalog/catalog.ui.json'), state: read('../catalog/state.json') };
  for (const { el: e, path } of elements(doc(catalog))) {
    if (!/^\{[a-z][a-z_.]*\}$/.test(e.value ?? '')) continue;
    const there = change(catalog, [...path, 'value'], '{zzz_new}', 'bind');
    const back = change(there, [...path, 'value'], e.value, 'bind');
    assert.deepEqual(doc(back), doc(catalog));
    assert.deepEqual(data(back), data(catalog));
  }
});
