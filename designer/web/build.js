// What the designer does to a template and its test data: insert, delete, move, duplicate and
// rename elements. Every function takes {template, state} as texts and returns new ones plus
// `select`, the path of the element to select; it throws an Error with the reason for the user
// if something is not possible. `rules` is {in_repeat, window_only}, the lists of the checker.
import { get, insert, move, remove, renameKey, set } from './edit.js';

export const PALETTE = {
  Layout: ['column', 'row', 'grid', 'tabs', 'tab', 'split', 'repeat'],
  Input: ['input', 'select', 'checkbox', 'switch', 'button'],
  Display: ['text', 'richtext', 'stat', 'progress', 'table', 'tree', 'chart', 'image', 'embed'],
  Window: ['menu', 'toolbar', 'statusbar', 'dialog', 'tray'],
};
const CONTAINERS = ['window', 'column', 'row', 'grid', 'tabs', 'tab', 'split', 'repeat', 'toolbar', 'statusbar', 'dialog'];
const FIXED = { split: 'A split always has exactly two elements', repeat: 'A repeat always has exactly one element' };

const parse = ({ template, state }) => ({ doc: JSON.parse(template), data: state.trim() ? JSON.parse(state) : {} });
const parentOf = (path) => path.slice(0, -2); // without "children" and the index
const column = () => ({ type: 'column', gap: 'm', children: [] });

// Depth first, children in order: the same count as `_no` in web/diagnostics.js.
export function elements(doc) {
  const list = [];
  (function walk(el, path) {
    list.push({ el, path });
    el?.children?.forEach?.((c, i) => walk(c, [...path, 'children', i]));
  })(doc.root, ['root']);
  return list;
}

// ---- names ------------------------------------------------------------------------------
// A binding inside a repeat belongs to its list: {.name} below items {people} has the full
// name people[].name. Renaming and test data work on full names.

const BINDING = /\{(!?)(\.|\.?[A-Za-z_][A-Za-z0-9_.]*)(\|[a-z0-9:]+)?\}/g;
const PURE = /^\{(!?)(\.|\.?[A-Za-z_][A-Za-z0-9_.]*)\}$/;
const LITERAL = ['type', 'pattern', 'kind', 'key', 'row_key', 'x', 'y_labels', 'eq', 'ne']; // no names in there
const full = (name, scope) => (name === '.' ? scope : name.startsWith('.') ? scope + name : name);
const below = (name, base) => name === base || name.startsWith(`${base}.`) || name.startsWith(`${base}[`);
const inner = (el, scope) => (el?.type === 'repeat' ? `${full(PURE.exec(el.items)?.[2] ?? '?', scope)}[]` : scope);

function scopeAt(doc, path) {
  let scope = '?'; // no list here: relative names mean nothing
  path.forEach((key, i) => { if (key === 'children') scope = inner(get(doc, path.slice(0, i)), scope); });
  return scope;
}

// Calls visit(kind, text, path, scope) for every string that can hold names.
function scan(value, path, scope, visit) {
  for (const [key, v] of Object.entries(value)) {
    const at = [...path, Array.isArray(value) ? Number(key) : key];
    if (LITERAL.includes(key) || (key === 'value' && path.at(-2) === 'options')) continue;
    if (v && typeof v === 'object') {
      if (key !== 'data' && key !== 'badges') scan(v, at, key === 'children' ? inner(value, scope) : scope, visit);
    } else if (typeof v === 'string') {
      const kind = key.startsWith('on_') ? 'event' : ['id', 'csv', 'shown', 'navigates'].includes(key) ? 'id' : key === 'path' ? 'path' : 'bind';
      visit(kind, v, at, scope);
    }
  }
}

// rename(kind, full name, name, scope, path) returns the new name; collects [path, new text].
function renamed(value, path, scope, rename) {
  const changes = [];
  scan(value, path, scope, (kind, text, at, here) => {
    const one = (name) => rename(kind === 'path' ? 'bind' : kind, kind === 'id' || kind === 'event' ? name : full(name, here), name, here, at);
    const result = kind === 'bind' ? text.replace(BINDING, (_, not, name, format = '') => `{${not}${one(name)}${format}}`) : one(text);
    if (result !== text) changes.push([at, result]);
  });
  return changes;
}

// The full names in use, as {id: Set, event: Set, bind: Set}.
function names(doc) {
  const used = { id: new Set(), event: new Set(), bind: new Set() };
  renamed(doc.root, ['root'], '?', (kind, name, same) => { used[kind].add(name); return same; });
  return used;
}
export const bindings = (doc) => [...names(doc).bind].filter((n) => !/[?[]/.test(n)).sort();
export const events = (doc) => [...names(doc).event].sort();
export const tables = (doc) => elements(doc).filter(({ el }) => el.type === 'table' && el.id).map(({ el }) => el.id);

// Every simple word in use, so that a new element gets names nobody has.
function words(doc, data) {
  const used = names(doc);
  return new Set([...used.id, ...used.event, ...used.bind, ...Object.keys(data)].flatMap((n) => n.split(/[.[\]]+/)));
}
function fresh(used, base) {
  const stem = base.replace(/\d+$/, '') || base;
  let n = 1;
  while (used.has(stem + n)) n++;
  used.add(stem + n);
  return stem + n;
}

// ---- test data --------------------------------------------------------------------------

// Where a full name sits in the test data: one path, or one per entry of the lists above it.
function places(data, name) {
  let paths = [[]];
  for (const token of name.match(/\[\]|[^.[\]]+/g)) {
    paths = token === '[]'
      ? paths.flatMap((p) => (Array.isArray(get(data, p)) ? get(data, p).map((_, i) => [...p, i]) : []))
      : paths.map((p) => [...p, token]);
  }
  return paths;
}
const free = (data, path) => get(data, path) === undefined
  && path.every((_, i) => { const v = get(data, path.slice(0, i)); return v === undefined || (v && typeof v === 'object'); });

function addData(state, name, value) {
  if (name.startsWith('?')) return state;
  const data = state.trim() ? JSON.parse(state) : {};
  return places(data, name).filter((p) => free(data, p)).reduce((text, p) => set(text, p, value), state.trim() ? state : '{}\n');
}

function renameData(state, from, to) {
  const data = state.trim() ? JSON.parse(state) : {};
  const target = places(data, to);
  places(data, from).forEach((path, i) => {
    const value = get(data, path);
    if (value === undefined || !target[i] || !free(data, target[i])) return;
    const same = path.slice(0, -1).join('.') === target[i].slice(0, -1).join('.');
    state = same ? renameKey(state, path, target[i].at(-1)) : remove(set(state, target[i], value), path);
  });
  return state;
}

// ---- new elements -----------------------------------------------------------------------

const ICON = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAIAAAD8GO2jAAAAKklEQVR42mPgjllLU8QwasGoBaMWjFowasGoBaMWjFowasGoBaMWDBULAAw8UD02G6UCAAAAAElFTkSuQmCC';
const LIST = [{ id: 1, name: 'First', value: 10 }, { id: 2, name: 'Second', value: 25 }, { id: 3, name: 'Third', value: 15 }];

// name(value, stem) gives a new name and notes its test data; bind(...) the same as a binding.
const NEW = {
  column,
  row: () => ({ type: 'row', gap: 'm', children: [] }),
  grid: () => ({ type: 'grid', columns: 2, gap: 'm', children: [] }),
  tab: () => ({ type: 'tab', title: 'Tab', children: [] }),
  tabs: () => ({ type: 'tabs', grow: 1, children: [1, 2].map((n) => ({ type: 'tab', title: `Tab ${n}`, children: [] })) }),
  split: () => ({ type: 'split', grow: 1, children: [column(), column()] }),
  repeat: ({ bind }) => ({ type: 'repeat', gap: 's', items: bind(LIST, 'list'), children: [{ type: 'row', gap: 'm', children: [{ type: 'text', text: '{.name}' }] }] }),
  input: ({ bind }) => ({ type: 'input', label: 'Input', value: bind('') }),
  select: ({ bind }) => ({ type: 'select', label: 'Select', value: bind('a'), options: [{ value: 'a', label: 'Option A' }, { value: 'b', label: 'Option B' }] }),
  checkbox: ({ bind }) => ({ type: 'checkbox', label: 'Checkbox', value: bind(false) }),
  switch: ({ bind }) => ({ type: 'switch', label: 'Switch', value: bind(false) }),
  button: ({ name }) => ({ type: 'button', text: 'Button', on_click: `${name()}.click` }),
  text: () => ({ type: 'text', text: 'Text' }),
  richtext: () => ({ type: 'richtext', text: 'Text with **bold** words' }),
  stat: () => ({ type: 'stat', text: '42', label: 'Label' }),
  progress: ({ bind }) => ({ type: 'progress', label: 'Progress', value: bind(40) }),
  table: ({ bind, name }) => ({ type: 'table', id: name(), label: 'Table', grow: 1, rows: bind(LIST, 'rows'), columns: [{ key: 'name', title: 'Name' }, { key: 'value', title: 'Value', align: 'end' }] }),
  tree: ({ bind }) => ({ type: 'tree', label: 'Tree', grow: 1, nodes: bind([{ id: 'a', label: 'Branch', children: [{ id: 'b', label: 'Leaf' }] }]) }),
  chart: ({ bind }) => ({ type: 'chart', label: 'Chart', kind: 'bar', data: bind(LIST), x: 'name', y: [{ key: 'value', label: 'Value' }] }),
  image: () => ({ type: 'image', src: ICON, alt: 'Picture' }),
  embed: () => ({ type: 'embed', src: 'about:blank', height: 200 }),
  menu: ({ name }) => ({ type: 'menu', items: [{ text: 'Menu', items: [{ text: 'Entry', on_click: `${name(undefined, 'entry')}.click` }] }] }),
  toolbar: ({ name }) => ({ type: 'toolbar', children: [{ type: 'button', text: 'Button', on_click: `${name(undefined, 'button')}.click` }] }),
  statusbar: () => ({ type: 'statusbar', children: [{ type: 'text', text: 'Ready' }] }),
  dialog: ({ bind, name }) => ({ type: 'dialog', id: name(), title: 'Dialog', open: bind(false, 'open'), children: [] }),
  tray: () => ({ type: 'tray', icon: ICON, tooltip: 'Tray' }),
};

function create(type, used, relative = false) {
  const data = {};
  const name = (value, stem = type) => {
    const n = fresh(used, stem);
    if (value !== undefined) data[n] = value;
    return n;
  };
  const bind = (value, stem) => `{${relative ? '.' : ''}${name(value, stem)}}`;
  return { el: NEW[type]({ name, bind }), data };
}

// ---- where an element may go --------------------------------------------------------------

const inRepeat = (doc, path) => path.some((key, i) => key === 'children' && get(doc, path.slice(0, i)).type === 'repeat');

// Why an element of these types (it and everything in it) cannot go into the container at
// path; '' if it can.
function refuse(doc, path, types, rules) {
  const el = get(doc, path);
  const [type] = types;
  if (!CONTAINERS.includes(el.type)) return `${el.type} cannot contain elements`;
  if (type === 'tab' && el.type !== 'tabs') return 'A tab only goes into "tabs": select one first';
  if (type !== 'tab' && el.type === 'tabs') return 'Only a tab goes directly into "tabs"';
  if (rules.window_only.includes(type) && path.length > 1) return `${type} only goes directly into the window`;
  if (FIXED[el.type]) return FIXED[el.type];
  const bad = inRepeat(doc, [...path, 'children']) && types.find((t) => !rules.in_repeat.includes(t));
  return bad ? `${bad} is not possible inside a repeat` : '';
}
const typesIn = (el) => elements({ root: el }).map((e) => e.el.type);

// The end of a container; in the window menu and toolbar stay on top, the rest above the status bar.
function lastIndex(el, type) {
  const kids = el.children ?? [];
  if (el.type !== 'window') return kids.length;
  if (type === 'menu') return 0;
  if (type === 'toolbar') return kids.findLastIndex((k) => k.type === 'menu') + 1;
  if (['statusbar', 'dialog', 'tray'].includes(type)) return kids.length;
  return kids.findLastIndex((k) => !['statusbar', 'dialog', 'tray'].includes(k.type)) + 1;
}

const starts = (path, prefix) => prefix.every((key, i) => path[i] === key);

// Where an element lands that is pointed at the element at path: {at: container, index}, or null
// if it would stay where it is. source is {type} for a new element, {path} for an existing one.
// It goes into that element (in front of its child number next, or to the end); at its edge, or
// if it cannot go in, beside it in the nearest container around it that takes it.
export function aim(doc, source, path, { before = false, edge = false, next } = {}, rules) {
  const from = source.path;
  if (from?.length === 1) throw new Error('The window itself cannot be moved');
  const types = from ? typesIn(get(doc, from)) : [source.type];
  const home = from && parentOf(from);
  const isHome = (p) => from && p.length === home.length && starts(p, home);
  let at = path;
  let index = next;
  const out = () => {
    index = at.at(-1) + (before ? 0 : 1);
    at = parentOf(at);
  };
  if (edge && at.length > 1) out();
  for (let reason; !isHome(at) && (reason = refuse(doc, at, types, rules));) {
    if (at.length === 1) throw new Error(reason);
    out();
  }
  if (from && starts(at, from)) return null; // over itself
  const el = get(doc, at);
  if (!from && rules.window_only.includes(source.type)) index = undefined; // these have their usual place
  index ??= lastIndex(el, types[0]);
  if (isHome(at)) return index === from.at(-1) || index === from.at(-1) + 1 ? null : { at, index };
  const left = from && get(doc, home);
  if (FIXED[left?.type]) throw new Error(FIXED[left.type]);
  if (left?.type === 'tabs' && left.children.length === 1) throw new Error('"tabs" needs at least one tab');
  return { at, index };
}

// Insert a new element into the selected container, or after the selected element.
export const add = (texts, type, selected, rules) =>
  drop(texts, { type }, aim(parse(texts).doc, { type }, selected, {}, rules));

// Conditions and lists stay what they are when an element moves into a repeat; the rest is content.
const SHARED = ['visible', 'enabled', 'checked', 'active', 'enter_submits', 'options', 'suggestions', 'items', 'rows', 'filter', 'view'];

// Move an element; if that takes it into or out of a repeat, its bindings and test data follow:
// into one, its content belongs to the entry ({name} -> {.name}), out of one, {.name} gets a name
// of its own. `note` says so for the status line.
function relocate(texts, path, to, index) {
  const { doc, data } = parse(texts);
  const from = scopeAt(doc, path);
  const target = scopeAt(doc, to);
  const taken = new Set([...Object.keys(data), ...[...names(doc).bind].map((n) => n.split(/[.[]/)[0])]);
  const first = new Map(); // first word of an entry's name -> the free one outside
  const moved = new Map(); // full name before -> after
  const seen = new Map(); // the same as written in the template, for the note
  const outside = (name) => {
    const [word, ...rest] = name === '.' ? ['value'] : name.slice(1).split('.');
    if (!first.has(word)) first.set(word, taken.has(word) ? fresh(taken, word) : word);
    return [first.get(word), ...rest].join('.');
  };
  let { template, state } = texts;
  const changes = from === target ? [] : renamed(get(doc, path), [], from, (kind, name, same, here, at) => {
    if (kind !== 'bind' || here !== from) return same; // lists inside the element stay as they are
    let next = same;
    if (same.startsWith('.')) {
      if (from === '?') return same;
      if (target === '?') next = outside(same);
    } else if (from === '?' && !at.some((key) => SHARED.includes(key)) && !below(target, same)) {
      next = `.${same}`;
    } else return same;
    moved.set(name, full(next, target));
    if (next !== same) seen.set(`{${same}}`, `{${next}}`);
    return next;
  });
  for (const [at, text] of changes) template = set(template, [...path, ...at], text);
  const left = names(JSON.parse(template)).bind;
  for (const [old, now] of moved) {
    const value = places(data, old).map((p) => get(data, p)).find((v) => v !== undefined);
    if (value === undefined) continue;
    state = addData(state, now, value);
    // entries keep theirs: other elements, e.g. a table, may show the same list
    const copied = from === '?' && places(data, now).some((p) => get(JSON.parse(state), p) !== undefined);
    if (copied && ![...left].some((n) => below(n, old) || below(old, n))) state = remove(state, places(data, old)[0]);
  }
  const [result, select] = move(template, path, to, index);
  return { template: result, state, select, note: [...seen].map(([a, b]) => `${a} is now ${b}`).join(', ') };
}

// Insert or move an element to a place found by aim().
export function drop(texts, { type, path }, { at, index }) {
  const to = [...at, 'children'];
  if (path) return relocate(texts, path, to, index);
  const { doc, data } = parse(texts);
  const scope = scopeAt(doc, to);
  const made = create(type, words(doc, data), inRepeat(doc, to));
  return {
    template: insert(texts.template, to, index, made.el),
    state: Object.entries(made.data).reduce((state, [name, value]) => addData(state, inRepeat(doc, to) ? `${scope}.${name}` : name, value), texts.state),
    select: [...to, index],
  };
}

export function erase(texts, path) {
  const { doc } = parse(texts);
  if (path.length === 1) throw new Error('The window itself cannot be deleted');
  const up = get(doc, parentOf(path));
  if (FIXED[up.type]) return { ...texts, template: set(texts.template, path, column()), select: path };
  if (up.type === 'tabs' && up.children.length === 1) throw new Error('"tabs" needs at least one tab: delete the tabs instead');
  const last = up.children.length - 1;
  const index = Math.min(path.at(-1), last - 1);
  return { ...texts, template: remove(texts.template, path), select: index < 0 ? parentOf(path) : [...path.slice(0, -1), index] };
}

// step: up, down (among its neighbours), out (behind its container), in (into the element above)
export function shift(texts, path, step, rules) {
  const { doc } = parse(texts);
  if (path.length === 1) throw new Error('The window itself cannot be moved');
  const at = path.at(-1);
  const up = parentOf(path);
  const count = get(doc, up).children.length;
  let to = path.slice(0, -1);
  let index;
  if (step === 'up' || step === 'down') {
    index = step === 'up' ? at - 1 : at + 2;
    if (index < 0 || index > count) throw new Error(`Already the ${step === 'up' ? 'first' : 'last'} one here`);
  } else {
    if (step === 'out' && up.length === 1) throw new Error('Already directly in the window');
    if (step === 'in' && at === 0) throw new Error('There is no element above to move it into');
    if (FIXED[get(doc, up).type]) throw new Error(FIXED[get(doc, up).type]);
    if (get(doc, up).type === 'tabs' && count === 1) throw new Error('"tabs" needs at least one tab');
    let target = step === 'out' ? parentOf(up) : [...path.slice(0, -1), at - 1];
    // a repeat holds one element only: into that one, or out behind the repeat
    const repeat = get(doc, target).type === 'repeat';
    let behind = up;
    if (repeat && step === 'out') [behind, target] = [target, parentOf(target)];
    else if (repeat && get(doc, target).children?.length) target = [...target, 'children', 0];
    const reason = refuse(doc, target, typesIn(get(doc, path)), rules);
    if (reason) throw new Error(reason);
    to = [...target, 'children'];
    index = step === 'out' ? behind.at(-1) + 1 : get(doc, target).children?.length ?? 0;
  }
  return relocate(texts, path, to, index);
}

// The copy gets its own ids, events and values; other bindings are shared with the original.
const OWN = ['value', 'selected', 'open', 'view', 'filter'];
export function duplicate(texts, path) {
  const { doc, data } = parse(texts);
  if (path.length === 1) throw new Error('The window itself cannot be duplicated');
  const up = get(doc, parentOf(path));
  if (FIXED[up.type]) throw new Error(FIXED[up.type]);
  const used = words(doc, data);
  const scope = scopeAt(doc, path);
  const copy = structuredClone(get(doc, path));
  const map = { id: new Map(), event: new Map(), bind: new Map() };
  for (const { el } of elements({ root: copy })) {
    for (const key of OWN) {
      const name = PURE.exec(el[key])?.[2];
      if (!name || name === '.' || map.bind.has(full(name, scope))) continue;
      const cutAt = name.lastIndexOf('.') + 1;
      map.bind.set(full(name, scope), full(name.slice(0, cutAt) + fresh(used, name.slice(cutAt)), scope));
    }
  }
  const root = { root: copy };
  const changes = renamed(root, [], scope, (kind, name, same, here) => {
    if (kind === 'bind') {
      const old = [...map.bind.keys()].find((o) => below(name, o));
      if (!old || (same.startsWith('.') && here !== scope)) return same; // lists inside the copy stay shared
      const now = map.bind.get(old) + name.slice(old.length);
      return same.startsWith('.') ? now.slice(scope.length) : now;
    }
    if (!map[kind].has(name)) {
      const [first, ...rest] = name.split('.');
      map[kind].set(name, [fresh(used, first), ...rest].join('.'));
    }
    return map[kind].get(name);
  });
  // csv, shown and navigates may name a table outside the copy: that one is kept
  const inside = new Set(elements(root).map(({ el }) => el.id));
  for (const [at, text] of changes) {
    if (['csv', 'shown', 'navigates'].includes(at.at(-1)) && !inside.has(get(root, at))) continue;
    get(root, at.slice(0, -1))[at.at(-1)] = text;
  }
  let { state } = texts;
  for (const [from, to] of map.bind) {
    const values = from.startsWith('?') ? [] : places(data, from).map((p) => get(data, p));
    if (values[0] !== undefined) state = addData(state, to, values[0]);
  }
  const select = [...path.slice(0, -1), path.at(-1) + 1];
  return { template: insert(texts.template, select.slice(0, -1), select.at(-1), copy), state, select };
}

// ---- properties ---------------------------------------------------------------------------

// Test data for a binding that was typed into a property.
function sample(el, key, not) {
  if (['visible', 'enabled', 'checked', 'active', 'enter_submits'].includes(key)) return !not;
  const made = NEW[el?.type] ? create(el.type, new Set()) : { el: {}, data: {} };
  const value = made.data[PURE.exec(made.el[key])?.[2]];
  if (value !== undefined) return value;
  return { selected: null, view: {}, suggestions: ['One', 'Two'], options: made.el.options }[key] ?? (key === 'value' && el?.type === 'tabs' ? 0 : key === 'selected' ? null : '');
}

// Set a property from the panel; undefined removes it. kind says what the property holds:
// 'id', 'event', 'bind' or 'key' (of a table column). A name nobody uses yet renames the old one
// everywhere; a name that exists already is only pointed to.
export function change(texts, path, value, kind) {
  const { doc, data } = parse(texts);
  const old = get(doc, path);
  let { template, state } = texts;
  const only = () => set(template, path, value);
  const scope = scopeAt(doc, path);
  if (typeof value !== 'string' || value === old) return { template: only(), state };

  if (kind === 'id' || kind === 'event') {
    if (old === undefined || names(doc)[kind].has(value)) return { template: only(), state };
    for (const [at, text] of renamed(doc.root, ['root'], '?', (k, name) => (k === kind && name === old ? value : name))) {
      template = set(template, at, text);
    }
    return { template, state };
  }

  if (kind === 'key') {
    const rows = PURE.exec(get(doc, path.slice(0, -3)).rows)?.[2];
    const list = rows && `${full(rows, scope)}[]`;
    if (list && !list.startsWith('?')) state = addData(renameData(state, `${list}.${old}`, `${list}.${value}`), `${list}.${value}`, '');
    return { template: only(), state };
  }

  const now = PURE.exec(value);
  if (!now) return { template: only(), state };
  const to = full(now[2], scope);
  const from = kind === 'bind' && typeof old === 'string' ? PURE.exec(old)?.[2] : undefined;
  const known = [...names(doc).bind].some((n) => below(n, to))
    || (!to.startsWith('?') && places(data, to).some((p) => get(data, p) !== undefined));
  const source = from && full(from, scope);
  if (from && !known && from !== '.' && now[2] !== '.' && from.startsWith('.') === now[2].startsWith('.')
      && !below(to, source) && !source.startsWith('?')) {
    const rename = (k, name, same, here) => {
      if (k !== 'bind' || !below(name, source) || (same.startsWith('.') && below(here, source))) return same;
      const next = to + name.slice(source.length);
      return same.startsWith('.') ? next.slice(here.length) : next;
    };
    for (const [at, text] of renamed(doc.root, ['root'], '?', rename)) template = set(template, at, text);
    return { template, state: renameData(state, source, to) };
  }
  return { template: only(), state: known ? state : addData(state, to, sample(get(doc, path.slice(0, -1)), path.at(-1), now[1])) };
}

// Add an entry to a list of the panel: columns, options, menu entries, keys, chart values.
export function addItem(texts, path, separator) {
  const { doc, data } = parse(texts);
  const list = get(doc, path) ?? [];
  const key = path.at(-1);
  const n = list.length + 1;
  const used = words(doc, data);
  const entry = {
    columns: () => { const k = fresh(new Set(list.map((c) => c.key)), 'column'); return { key: k, title: `Column ${n}` }; },
    options: () => ({ value: fresh(new Set(list.map((o) => o.value)), 'option'), label: `Option ${n}` }),
    y: () => ({ key: 'value', label: 'Value' }),
    keys: () => ({ key: 'Ctrl+K', on_key: `${fresh(used, 'key')}.press` }),
  }[key]?.() ?? (separator ? { separator: true } : { text: 'Entry', on_click: `${fresh(used, 'entry')}.click` });
  let { state } = texts;
  if (key === 'columns') {
    const rows = PURE.exec(get(doc, path.slice(0, -1)).rows)?.[2];
    if (rows) state = addData(state, `${full(rows, scopeAt(doc, path))}[].${entry.key}`, '');
  }
  return { template: insert(texts.template, path, list.length, entry), state };
}

// Remove an entry; an optional list that gets empty is removed with it.
export function removeItem(texts, path, required) {
  const list = path.slice(0, -1);
  const last = get(JSON.parse(texts.template), list).length === 1;
  if (last && required) throw new Error('At least one entry is needed here');
  return { ...texts, template: remove(texts.template, last ? list : path) };
}

export function moveItem(texts, path, by) {
  const at = path.at(-1);
  return { ...texts, template: move(texts.template, path, path.slice(0, -1), by < 0 ? at - 1 : at + 2)[0] };
}
