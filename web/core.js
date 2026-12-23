// Renderer rules without any DOM access (docs/protocol.md, "Resolving texts and bindings").
// Kept separate so that they can be tested with node (tests/test_core.mjs).

const PLACEHOLDER = /\{!?([A-Za-z_][A-Za-z0-9_.]*)\}/g;

export function get(state, path) {
  let cur = state;
  for (const seg of path.split('.')) {
    if (cur === null || typeof cur !== 'object' || !(seg in cur)) return undefined;
    cur = cur[seg];
  }
  return cur;
}

// Applies patch operations in place; returns the changed paths.
export function applyPatch(state, ops) {
  for (const op of ops) {
    const segs = op.path.split('.');
    const last = segs.pop();
    let cur = state;
    for (const seg of segs) {
      if (cur[seg] === null || typeof cur[seg] !== 'object') cur[seg] = {};
      cur = cur[seg];
    }
    if (op.remove) {
      if (Array.isArray(cur)) cur.splice(Number(last), 1);
      else delete cur[last];
    } else {
      cur[last] = op.value;
    }
  }
  return ops.map((op) => op.path);
}

// "{a.b}" -> "a.b"
export const bindingPath = (binding) => binding.slice(1, -1);

function translate(str, i18n) {
  return str.startsWith('@') ? (i18n[str.slice(1)] ?? str.slice(1)) : str;
}

// Text property -> shown string.
export function text(str, i18n, state) {
  return translate(str, i18n).replace(PLACEHOLDER, (_, path) => {
    const v = get(state, path);
    return v === undefined || v === null ? '' : String(v);
  });
}

// State paths a text property depends on.
export function textDeps(str, i18n) {
  return [...translate(str, i18n).matchAll(PLACEHOLDER)].map((m) => m[1]);
}

const truthy = (v) => !(v === undefined || v === null || v === false || v === 0 || v === '' || (Array.isArray(v) && v.length === 0));

// Condition (visible/enabled) -> boolean. A missing condition is true.
export function cond(c, state) {
  if (c === undefined) return true;
  if (typeof c === 'boolean') return c;
  if (typeof c === 'string') {
    const neg = c.startsWith('{!');
    const v = truthy(get(state, c.slice(neg ? 2 : 1, -1)));
    return neg ? !v : v;
  }
  const v = JSON.stringify(get(state, c.path) ?? null);
  if ('eq' in c) return v === JSON.stringify(c.eq);
  if ('ne' in c) return v !== JSON.stringify(c.ne);
  return truthy(get(state, c.path));
}

export function condDeps(c) {
  if (typeof c === 'string') return [c.replace(/[{}!]/g, '')];
  return c && typeof c === 'object' ? [c.path] : [];
}

// repeat (R3.49): a copy of the entry template for entry `index` of the list at `list`, with
// {.x}, {!.x}, {.} and condition paths ".x" made absolute; every element gets _index (sent as data.index)
// and _indexes (outer entries first, R3.52). The children of an inner repeat keep their {.x}: they
// belong to the inner entries and are expanded when the inner repeat draws them.
export function expand(node, list, index, outer = []) {
  const abs = (p) => `${list}.${index}${p === '.' ? '' : p}`;
  if (typeof node === 'string') return node.replace(/\{(!?)(\.[A-Za-z0-9_.]*)\}/g, (_, neg, p) => `{${neg}${abs(p)}}`);
  if (Array.isArray(node)) return node.map((v) => expand(v, list, index, outer));
  if (node === null || typeof node !== 'object') return node;
  const out = {};
  for (const [k, v] of Object.entries(node)) {
    if (k === 'children' && node.type === 'repeat') out[k] = v;
    else out[k] = k === 'path' && typeof v === 'string' && v.startsWith('.') ? abs(v) : expand(v, list, index, outer);
  }
  if (typeof node.type === 'string') {
    out._index = index;
    out._indexes = [...outer, index];
  }
  return out;
}

// True if a change at path `changed` can affect something that depends on path `dep`.
export function affects(changed, dep) {
  return changed === dep || changed.startsWith(dep + '.') || dep.startsWith(changed + '.');
}

// Validation of an input element. Returns true if the value passes.
export function valid(el, value) {
  const empty = value === undefined || value === null || value === '';
  if (empty) return !el.required;
  if (el.kind === 'number') {
    if (typeof value !== 'number' || Number.isNaN(value)) return false;
    if (el.min !== undefined && value < el.min) return false;
    if (el.max !== undefined && value > el.max) return false;
    return true;
  }
  const s = String(value);
  if (el.min_length !== undefined && s.length < el.min_length) return false;
  if (el.max_length !== undefined && s.length > el.max_length) return false;
  if (el.pattern !== undefined) {
    try {
      if (!new RegExp(el.pattern).test(s)) return false;
    } catch {
      return false; // broken pattern in the template: refuse rather than let everything pass
    }
  }
  return true;
}

// Entries of an input's suggestion list that contain what was typed (at most 8, the typed text itself left out).
export function suggest(list, typed) {
  const t = String(typed ?? '').toLowerCase();
  if (!Array.isArray(list)) return [];
  return list.map(String).filter((s) => s.toLowerCase().includes(t) && s.toLowerCase() !== t).slice(0, 8);
}

// Badges of a table cell: [{text, color}]. A list cell gives one badge per entry, an empty cell none.
// The map may come from the state (R14.30): what is no colour there is neutral.
const COLOR = /^(neutral|primary|success|warning|danger|#[0-9a-fA-F]{6})$/;
export function badges(value, map) {
  const items = Array.isArray(value) ? value : [value];
  const colorOf = (key) => (Object.hasOwn(map ?? {}, key) && COLOR.test(map[key]) ? String(map[key]) : 'neutral');
  return items.filter((v) => v !== undefined && v !== null && v !== '').map((v) => ({ text: String(v), color: colorOf(String(v)) }));
}

// Text of a table cell as the filter and the CSV file see it.
const cellText = (c, v) => (c.badges ? badges(v, {}).map((b) => b.text).join(', ') : String(v ?? ''));

const words = (query) => String(query ?? '').toLowerCase().split(/\s+/).filter(Boolean);
export const filtering = (query) => words(query).length > 0;

// Rows in which every word of query occurs in some of the (visible) columns; in a tree also the rows above them.
export function filterRows(rows, columns, query, tree) {
  const all = words(query);
  if (!all.length) return rows;
  const cols = columns.filter((c) => c.edit !== 'checkbox');
  const keep = (list) => list.flatMap((row) => {
    const { children, ...own } = row;
    const kids = tree ? keep(children ?? []) : [];
    const shown = cols.map((c) => cellText(c, row[c.key])).join('\n').toLowerCase(); // no word contains a line break
    if (!kids.length && !all.every((w) => shown.includes(w))) return [];
    return [tree ? { ...own, ...(kids.length ? { children: kids } : {}) } : row];
  });
  return keep(rows);
}

// CSV file for Excel: semicolon, BOM, CRLF. titles: shown titles of the columns.
export function csv(rows, columns, titles, tree) {
  const cell = (s) => {
    // text that a spreadsheet would run as a formula; numbers like -5 stay numbers
    if (/^[=+\-@]/.test(s) && !/^-[0-9]+([.,][0-9]+)?$/.test(s)) s = `'${s}`;
    return /[;"\r\n]/.test(s) ? `"${s.replaceAll('"', '""')}"` : s;
  };
  const lines = [titles.map(cell)];
  const add = (list) => list.forEach((row) => {
    lines.push(columns.map((c) => (c.edit === 'checkbox' ? (row[c.key] ? '1' : '0') : typeof row[c.key] === 'number' ? String(row[c.key]) : cell(cellText(c, row[c.key])))));
    if (tree) add(row.children ?? []);
  });
  add(rows);
  return `\ufeff${lines.map((l) => `${l.join(';')}\r\n`).join('')}`;
}

// Markdown subset -> list of blocks, for richtext. Inline parts are [{t, b, i, code, href}].
// Does a keydown event match a template shortcut like "Ctrl+Shift+S"? Ctrl means Cmd on macOS.
export function keyMatch(spec, e, mac) {
  // "/" needs Shift on some keyboards (German: Shift+7), and its key position is "-" there
  if (spec === '/') return e.key === '/' && !e.ctrlKey && !e.altKey && !e.metaKey;
  const mods = spec.split('+');
  const want = mods.pop();
  if ((mac ? e.metaKey : e.ctrlKey) !== mods.includes('Ctrl') || e.altKey !== mods.includes('Alt') || e.shiftKey !== mods.includes('Shift')) return false;
  const key = e.key.length === 1 ? e.key.toUpperCase() : e.key;
  if (key === want) return true;
  // Shift or Alt (Option) turn letters and digits into other characters: fall back to the key position
  return !/^[A-Z0-9]$/.test(key) && (e.code === `Key${want}` || e.code === `Digit${want}`);
}

// shortcut: headings, paragraphs, lists, bold, italic, code, links only; use a Markdown
// library plus a sanitizer if a project needs tables or images.
export function markdown(src) {
  const blocks = [];
  let para = [];
  const flush = () => {
    if (para.length) blocks.push({ kind: 'p', parts: inline(para.join(' ')) });
    para = [];
  };
  for (const line of src.split('\n')) {
    const h = /^(#{1,3})\s+(.*)$/.exec(line);
    const li = /^\s*[-*]\s+(.*)$/.exec(line);
    if (h) {
      flush();
      blocks.push({ kind: 'h' + h[1].length, parts: inline(h[2]) });
    } else if (li) {
      flush();
      const lastBlock = blocks[blocks.length - 1];
      if (lastBlock?.kind === 'ul') lastBlock.items.push(inline(li[1]));
      else blocks.push({ kind: 'ul', items: [inline(li[1])] });
    } else if (line.trim() === '') {
      flush();
    } else {
      para.push(line.trim());
    }
  }
  flush();
  return blocks;
}

function inline(s) {
  const parts = [];
  const re = /\*\*(.+?)\*\*|\*(.+?)\*|`(.+?)`|\[(.+?)\]\((https?:\/\/[^\s)]+)\)/g;
  let pos = 0;
  for (const m of s.matchAll(re)) {
    if (m.index > pos) parts.push({ t: s.slice(pos, m.index) });
    if (m[1] !== undefined) parts.push({ t: m[1], b: true });
    else if (m[2] !== undefined) parts.push({ t: m[2], i: true });
    else if (m[3] !== undefined) parts.push({ t: m[3], code: true });
    else parts.push({ t: m[4], href: m[5] });
    pos = m.index + m[0].length;
  }
  if (pos < s.length) parts.push({ t: s.slice(pos) });
  return parts;
}
