// Self-test of designer/web/locate.js:  node --test tests/test_locate.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { locate } from '../designer/web/locate.js';

const at = (text, path) => { const s = locate(text, path); return s && text.slice(s[0], s[1]); };

test('finds values by checker path', () => {
  const text = `{
    "uikit": 1,
    "i18n": { "de": "i18n/de.json" },
    "root": { "type": "window", "title": "a \\"b\\" ] }", "children": [
      { "type": "text", "text": "one" },
      { "type": "row", "children": [ { "type": "button", "text": "two", "enabled": false } ] }
    ] }
  }`;
  assert.equal(at(text, 'uikit'), '1');
  assert.equal(at(text, 'i18n.de'), '"i18n/de.json"');
  assert.equal(at(text, 'root.children[0].text'), '"one"');
  assert.equal(at(text, 'root.children[1].children[0].enabled'), 'false');
  assert.equal(at(text, 'root.children[1].children[0]'), '{ "type": "button", "text": "two", "enabled": false }');
  assert.ok(at(text, 'root').startsWith('{ "type": "window"'));
});

test('unknown paths and broken JSON give null', () => {
  assert.equal(locate('{"a": [1, 2]}', 'a[5]'), null);
  assert.equal(locate('{"a": 1}', 'state'), null);
  assert.equal(locate('{"a": [1, ', 'a[1]'), null);
  assert.equal(locate('{"a": "open', 'a'), null);
  assert.equal(locate('', 'a'), null);
});

test('every element of the catalog is found', () => {
  const text = readFileSync(new URL('../catalog/catalog.ui.json', import.meta.url), 'utf8');
  const walk = (el, path) => {
    assert.deepEqual(JSON.parse(at(text, path)), el, path);
    for (const key of ['children', 'tabs', 'items']) {
      (Array.isArray(el[key]) ? el[key] : []).forEach((c, i) => c && typeof c === 'object' && walk(c, `${path}.${key}[${i}]`));
    }
  };
  walk(JSON.parse(text).root, 'root');
});
