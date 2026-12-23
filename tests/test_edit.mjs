// Self-test of designer/web/edit.js:  node --test tests/test_edit.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { difference, get, insert, move, print, remove, renameKey, set } from '../designer/web/edit.js';

const read = (name) => readFileSync(new URL(name, import.meta.url), 'utf8');
const blank = read('../designer/blank.ui.json');
const kids = ['root', 'children'];

test('set changes, adds and removes in place', () => {
  assert.equal(set(blank, [...kids, 0, 'text'], 'Hi'), blank.replace('"Hello"', '"Hi"'));
  assert.equal(set(blank, [...kids, 0, 'id'], 'a'), blank.replace('"heading"', '"heading", "id": "a"'));
  assert.equal(set(blank, [...kids, 0, 'style'], undefined), blank.replace(', "style": "heading"', ''));
  // new properties of a container come before its children
  assert.equal(set(blank, ['root', 'hidden'], true), blank.replace('"padding": "m",', '"padding": "m",\n    "hidden": true,'));
  assert.equal(set('{}\n', ['a'], ''), '{\n  "a": ""\n}\n');
  assert.equal(set('{\n  "a": 1\n}', ['b', 'c'], 2), '{\n  "a": 1,\n  "b": { "c": 2 }\n}');
  assert.equal(remove(blank, ['root', 'nothing']), blank);
});

test('a one-line element that gets too long is spread over lines', () => {
  const long = set(blank, [...kids, 0, 'tooltip'], 'x'.repeat(90));
  assert.match(long, /\n {6}\{\n {8}"type": "text",\n/);
  assert.equal(JSON.parse(long).root.children[0].tooltip.length, 90);
});

test('insert keeps the style of the array', () => {
  const el = { type: 'text', text: 'x' };
  const line = '{ "type": "text", "text": "x" }';
  assert.equal(insert(blank, kids, 0, el), blank.replace('      { "type"', `      ${line},\n      { "type"`));
  assert.equal(insert(blank, kids, 1, el), blank.replace('"heading" }', `"heading" },\n      ${line}`));
  assert.equal(insert('{"a": [1, 2]}', ['a'], 1, 5), '{"a": [1, 5, 2]}');
  assert.equal(insert('{\n  "a": []\n}', ['a'], 0, 5), '{\n  "a": [\n    5\n  ]\n}');
  assert.equal(insert('{\n  "a": 1\n}', ['b'], 0, 5), '{\n  "a": 1,\n  "b": [5]\n}');
});

test('move keeps the text of the item and says where it is now', () => {
  let text = insert(blank, kids, 1, { type: 'column', children: [{ type: 'text', text: 'in' }] });
  const [into, path] = move(text, [...kids, 0], [...kids, 1, 'children'], 1);
  assert.deepEqual(path, [...kids, 0, 'children', 1]);
  assert.equal(get(JSON.parse(into), path).text, 'Hello');
  assert.match(into, /\n {10}\{ "type": "text", "text": "Hello", "style": "heading" \}\n/);
  const [back] = move(into, path, kids, 0);
  assert.equal(back, text);
  assert.equal(move(text, [...kids, 1], [...kids, 1, 'children'], 0), null);
  const [swapped, now] = move(text, [...kids, 0], kids, 2);
  assert.deepEqual([now, JSON.parse(swapped).root.children.map((c) => c.type)], [[...kids, 1], ['column', 'text']]);
});

test('Windows line ends stay', () => {
  const crlf = blank.replaceAll('\n', '\r\n');
  const el = { type: 'column', children: [{ type: 'text', text: 'x' }] };
  assert.equal(insert(crlf, kids, 1, el), insert(blank, kids, 1, el).replaceAll('\n', '\r\n'));
});

test('renameKey and difference', () => {
  assert.equal(renameKey('{ "a": { "b": 1 } }', ['a', 'b'], 'c'), '{ "a": { "c": 1 } }');
  assert.deepEqual(difference('abcabc', 'abcXabc'), { start: 3, end: 3, text: 'X' });
  assert.deepEqual(difference('aa', 'aaa'), { start: 2, end: 2, text: 'a' });
});

test('every element of the catalog can be changed, moved, removed and printed', () => {
  const text = read('../catalog/catalog.ui.json');
  const doc = JSON.parse(text);
  assert.deepEqual(JSON.parse(print(doc)), doc);
  const walk = (el, path) => {
    const changed = structuredClone(doc);
    get(changed, path).zz = 1;
    assert.deepEqual(JSON.parse(set(text, [...path, 'zz'], 1)), changed);
    el.children?.forEach((c, i) => {
      const at = [...path, 'children'];
      const without = structuredClone(doc);
      get(without, at).splice(i, 1);
      assert.deepEqual(JSON.parse(remove(text, [...at, i])), without);
      const moved = structuredClone(doc);
      moved.root.children.unshift(get(moved, at).splice(i, 1)[0]);
      assert.deepEqual(JSON.parse(move(text, [...at, i], kids, 0)[0]), moved);
      walk(c, [...at, i]);
    });
  };
  walk(doc.root, ['root']);
});
