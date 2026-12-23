// Changes to a JSON text that touch only the place concerned: everything else keeps its
// formatting. Paths are arrays of keys and indexes. All functions return the new text and
// expect valid JSON (they throw otherwise).
import { entry, tree } from './locate.js';

const WIDTH = 110;

export const get = (value, path) => path.reduce((v, key) => v?.[key], value);
const find = (text, path) => path.reduce((n, key) => entry(n, key)?.node, tree(text));
const splice = (text, start, end, insert) => text.slice(0, start) + insert + text.slice(end);
const lineIndent = (text, pos) => /^[ \t]*/.exec(text.slice(text.lastIndexOf('\n', pos - 1) + 1))[0];
const column = (text, pos) => pos - text.lastIndexOf('\n', pos - 1) - 1;
const unitOf = (text) => /\n([ \t]+)\S/.exec(text)?.[1] ?? '  ';
const reindent = (raw, from, to) =>
  raw.replace(/\n([ \t]*)/g, (_, ws) => `\n${ws.startsWith(from) ? to + ws.slice(from.length) : ws}`);

// Line ends are edited as \n and put back at the end.
const lf = (text, change) => {
  const crlf = text.includes('\r\n');
  const result = change(crlf ? text.replaceAll('\r\n', '\n') : text);
  return crlf ? result.replaceAll('\n', '\r\n') : result;
};

const inline = (value) => {
  if (!value || typeof value !== 'object') return JSON.stringify(value);
  if (Array.isArray(value)) return `[${value.map(inline).join(', ')}]`;
  const props = Object.entries(value).map(([k, v]) => `${JSON.stringify(k)}: ${inline(v)}`);
  return props.length ? `{ ${props.join(', ')} }` : '{}';
};

// The style of the project's templates: what is short stays on one line, elements with
// children are spread over several.
export function print(value, indent = '', unit = '  ') {
  const line = inline(value);
  if (!value || typeof value !== 'object') return line;
  const list = Array.isArray(value);
  const elements = list ? value.some((v) => v?.type) : value.children?.length;
  if (!elements && indent.length + line.length <= WIDTH) return line;
  const inner = indent + unit;
  const parts = list
    ? value.map((v) => inner + print(v, inner, unit))
    : Object.entries(value).map(([k, v]) => `${inner}${JSON.stringify(k)}: ${print(v, inner, unit)}`);
  if (!parts.length) return line;
  return `${list ? '[' : '{'}\n${parts.join(',\n')}\n${indent}${list ? ']' : '}'}`;
}

// Whitespace in front of an entry, back to the bracket or comma before it.
const before = (text, pos) => /\s*$/.exec(text.slice(0, pos))[0];

function cut(text, node, at) {
  const { entries } = node;
  if (entries.length === 1) return splice(text, node.start, node.end, node.object ? '{}' : '[]');
  if (at < entries.length - 1) return splice(text, entries[at].start, entries[at + 1].start, '');
  return splice(text, entries[at - 1].end, entries[at].end, '');
}

export const remove = (text, path) => lf(text, (t) => {
  const parent = find(t, path.slice(0, -1));
  const at = parent?.entries?.indexOf(entry(parent, path.at(-1))) ?? -1;
  return at < 0 ? t : cut(t, parent, at);
});

// Add or replace a value; undefined removes it. Missing parents are created.
export const set = (text, path, value) => (value === undefined ? remove(text, path) : lf(text, (t) => {
  const node = find(t, path);
  const unit = unitOf(t);
  if (node) return splice(t, node.start, node.end, print(value, lineIndent(t, node.start), unit));
  const key = path.at(-1);
  const up = path.slice(0, -1);
  const parent = find(t, up);
  if (!parent?.entries) return set(t, up, typeof key === 'number' ? [value] : { [key]: value });
  if (!parent.object) return insert(t, up, key, value);
  const { entries } = parent;
  const outer = lineIndent(t, parent.start);
  const prop = (indent) => `${JSON.stringify(key)}: ${print(value, indent, unit)}`;
  if (!entries.length) {
    return splice(t, parent.start, parent.end, up.length
      ? print({ [key]: value }, outer, unit)
      : `{\n${unit}${prop(unit)}\n}`);
  }
  const children = entry(parent, 'children');
  const ref = children ?? entries.at(-1);
  const space = before(t, ref.start);
  const added = prop(lineIndent(t, ref.start));
  const result = children
    ? splice(t, ref.start, ref.start, `${added},${space}`)
    : splice(t, ref.end, ref.end, `,${space}${added}`);
  // a one-line object that got too long is spread over several lines
  const end = parent.end + result.length - t.length;
  const raw = result.slice(parent.start, end);
  return raw.includes('\n') || column(result, end) <= WIDTH
    ? result
    : splice(result, parent.start, end, print(JSON.parse(raw), outer, unit));
}));

// make(indent) gives the text of the new item.
function place(t, path, index, make) {
  const array = find(t, path);
  const { entries } = array;
  const outer = lineIndent(t, array.start);
  const inner = outer + unitOf(t);
  if (entries.length) {
    const at = Math.min(index, entries.length);
    const ref = entries[Math.min(at, entries.length - 1)];
    const space = before(t, ref.start);
    if (space.includes('\n')) {
      const raw = make(lineIndent(t, ref.start));
      return at < entries.length
        ? splice(t, ref.start, ref.start, `${raw},${space}`)
        : splice(t, ref.end, ref.end, `,${space}${raw}`);
    }
    const raw = make(inner);
    if (!raw.includes('\n') && column(t, array.end) + raw.length < WIDTH) {
      return at < entries.length
        ? splice(t, ref.start, ref.start, `${raw}, `)
        : splice(t, ref.end, ref.end, `, ${raw}`);
    }
  }
  const items = entries.map((e) => reindent(t.slice(e.start, e.end), lineIndent(t, e.start), inner));
  items.splice(index, 0, make(inner));
  return splice(t, array.start, array.end, `[\n${items.map((i) => inner + i).join(',\n')}\n${outer}]`);
}

// Insert a value into the array at path; a missing array is created.
export const insert = (text, path, index, value) => lf(text, (t) => (find(t, path)?.entries
  ? place(t, path, index, (indent) => print(value, indent, unitOf(t)))
  : set(t, path, [value])));

// Move an array item in front of position index of the array `to` (both as they are now).
// Returns [text, new path of the item], or null for a move into itself.
export function move(text, from, to, index) {
  const at = from.at(-1);
  const parent = from.slice(0, -1);
  const inside = (path, prefix) => prefix.every((key, i) => String(path[i]) === String(key));
  if (inside(to, from)) return null;
  const target = [...to];
  let pos = index;
  if (inside(to, parent)) {
    if (to.length === parent.length) pos -= index > at ? 1 : 0;
    else if (to[parent.length] > at) target[parent.length] -= 1;
  }
  const result = lf(text, (t) => {
    const node = find(t, from);
    const raw = t.slice(node.start, node.end);
    const old = lineIndent(t, node.start);
    return place(remove(t, from), target, pos, (indent) => reindent(raw, old, indent));
  });
  return [result, [...target, pos]];
}

export const renameKey = (text, path, key) => {
  const parent = find(text, path.slice(0, -1));
  const e = entry(parent, path.at(-1));
  return e && parent.object ? splice(text, e.start, e.start + JSON.stringify(e.key).length, JSON.stringify(key)) : text;
};

// The smallest replacement that turns a into b: {start, end, text} in offsets of a.
export function difference(a, b) {
  let start = 0;
  const max = Math.min(a.length, b.length);
  while (start < max && a[start] === b[start]) start++;
  let tail = 0;
  while (tail < max - start && a[a.length - 1 - tail] === b[b.length - 1 - tail]) tail++;
  return { start, end: a.length - tail, text: b.slice(start, b.length - tail) };
}
