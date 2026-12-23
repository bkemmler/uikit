// Diagnostics recording (R14.17): how fast the renderer is and which errors it has, in a file the
// user saves. Nothing of the application may get into that file. So this module copies nothing:
// it only writes numbers and words from the lists below. Whatever is not in a list becomes "other".
export const VERSION = '0.17.0';

const TYPES = [
  'window', 'row', 'column', 'grid', 'tabs', 'tab', 'split', 'text', 'input', 'select', 'checkbox', 'switch',
  'button', 'stat', 'progress', 'table', 'tree', 'menu', 'toolbar', 'dialog', 'statusbar', 'image', 'tray',
  'repeat', 'richtext', 'chart', 'embed', 'entry', 'submit',
];
const MESSAGES = ['init', 'patch', 'rows', 'notify', 'focus', 'download', 'message', 'choose_file', 'window', 'link', 'close', 'error'];
const CODES = ['protocol_mismatch', 'bad_token', 'logged_out', 'bad_message', 'unknown_type', 'web_only', 'template_invalid'];
const ERRORS = ['Error', 'TypeError', 'RangeError', 'ReferenceError', 'SyntaxError', 'URIError', 'EvalError', 'AggregateError', 'DOMException'];
const INPUTS = ['input', 'select', 'checkbox', 'switch'];
const MAX_TIME = 600000; // ms
const MAX_ENTRIES = 20000;
const MAX_WAIT = 10000; // ms: a message later than this is no answer to a click

const TEXT = navigator.language.startsWith('de')
  ? { on: 'Diagnose läuft, Inhalte werden nicht aufgezeichnet', full: 'Diagnose beendet: Höchstdauer oder Höchstmenge erreicht', save: 'Beenden und speichern', drop: 'Verwerfen' }
  : { on: 'Diagnostics running, contents are not recorded', full: 'Diagnostics ended: maximum time or amount reached', save: 'Stop and save', drop: 'Discard' };

const now = () => performance.now();
const pick = (list, word) => (list.includes(word) ? word : 'other');
const num = (v) => (Number.isFinite(v) ? Math.round(v * 10) / 10 : 0);
// Calls f once the browser has drawn what was just changed; a hidden tab draws nothing.
const drawn = (f) => document.hidden || requestAnimationFrame(() => setTimeout(f));

const times = { script: num(now()) }; // of the last window build, always kept, ms since the page was opened
let run = null; // the recording

// Elements and entries get running numbers: the only way to name them without their id or text.
// An entry of a repeat keeps the number from its pattern, expand() copies it.
export function number(root) {
  let elements = 0;
  let entries = 0;
  // the items of a repeat are a binding
  const list = (items) => Array.isArray(items) && items.forEach((it) => { it._no = entries++; list(it.items); });
  (function walk(el) {
    el._no = elements++;
    list(el.items);
    list(el.context_menu);
    el.children?.forEach(walk);
  })(root);
  times.elements = elements;
}

export const socket = () => { times.connected = num(now()); };

export function built(start) {
  times.init = num(start);
  times.built = num(now());
  delete times.shown;
  drawn(() => { times.shown = num(now()); });
}

function add(entry) {
  if (!run || run.full) return undefined;
  run.entries.push({ t: num(now() - run.start), ...entry });
  if (run.entries.length >= MAX_ENTRIES) full();
  return run.entries.at(-1);
}

// The user did something. `edit`: a value was entered. Of that only the element and its longest
// reaction are kept, no single times and no count: they would tell how somebody types a password.
export function used(it, edit) {
  if (!run || run.full) return;
  const no = num(it._no);
  const t = now();
  if (edit || INPUTS.includes(it.type)) {
    run.inputs[no] ??= { input: no, type: pick(TYPES, it.type), longest_ms: 0 };
    const waiting = run.typing && !run.typing.answered && run.typing.no === no && t - run.typing.t < MAX_WAIT;
    if (!waiting) run.typing = { no, t, answered: false };
    run.action = null;
    return;
  }
  run.typing = null;
  const entry = add({ kind: 'action', element: it.type ? pick(TYPES, it.type) : 'entry', no });
  run.action = { entry, t };
  drawn(() => { if (entry) entry.drawn_ms = num(now() - t); });
}

// What belongs to entering a value is not listed: up to the first answer and for one second.
const typing = () => run.typing && (!run.typing.answered || now() - run.typing.t < 1000);

// A message arrived; the returned function is called once it is handled.
export function message(msg, size) {
  if (!run || run.full) return () => {};
  const start = now();
  return () => {
    if (!run) return;
    if (typing()) {
      const { no, t, answered } = run.typing;
      const input = run.inputs[no];
      run.typing.answered = true;
      if (!answered && start - t < MAX_WAIT) drawn(() => { input.longest_ms = Math.max(input.longest_ms, num(now() - t)); });
      return;
    }
    // whole kilobytes: the exact size would tell the length of a value just entered
    const entry = add({ kind: 'message', type: pick(MESSAGES, msg?.type), kb: Math.ceil(num(size) / 1024), ms: num(now() - start) });
    if (!entry) return;
    if (Array.isArray(msg?.rows)) entry.rows = msg.rows.length;
    if (msg?.type === 'error') entry.code = pick(CODES, msg.code);
    drawn(() => { entry.drawn_ms = num(now() - start); });
    if (run.action?.entry && start - run.action.t < MAX_WAIT) run.action.entry.answer_ms = num(start - run.action.t);
    run.action = null;
  };
}

export const requested = () => run && !typing() && add({ kind: 'rows_request' });
export const lost = () => add({ kind: 'connection_lost' });

// The kind of an error and its place in uikit's own files. Each one is noted once: how often an
// error comes back while somebody types would tell how much was typed.
export function error(err) {
  if (!run) return;
  const stack = String(err?.stack ?? '').replaceAll(String(err?.message || '\n'), '\n');
  const at = /\/(?:(uikit|core|diagnostics)\.js|vendor\/(tabulator|chart|webawesome)\/[^\s:]*)[^\s:]*:(\d+)/.exec(stack);
  const entry = { kind: 'error', error: pick(ERRORS, err?.name), file: at ? at[1] ?? at[2] : 'other', line: at ? num(Number(at[3])) : 0 };
  const key = `${entry.error} ${entry.file} ${entry.line}`;
  if (run.errors.has(key)) return;
  run.errors.add(key);
  const added = add(entry);
  if (added && typing()) delete added.t;
}
window.addEventListener('error', (e) => error(e.error));
window.addEventListener('unhandledrejection', (e) => error(e.reason));

function system() {
  const ua = navigator.userAgent;
  const find = (list) => list.find(([, re]) => re.test(ua));
  const browser = find([['Edge', /Edg\/(\d+)/], ['Firefox', /Firefox\/(\d+)/], ['Chrome', /Chrome\/(\d+)/], ['Safari', /Version\/(\d+)/]]);
  const os = find([['Windows', /Windows/], ['Android', /Android/], ['iOS', /iPhone|iPad/], ['macOS', /Mac OS/], ['Linux', /Linux/]]);
  return {
    browser: browser ? `${browser[0]} ${browser[1].exec(ua)[1]}` : 'other',
    os: os ? os[0] : 'other',
  };
}

// facts() counts the rows and columns of the tables: [{ table: number, rows, columns }]
function file(facts) {
  const { entries, inputs } = run;
  const head = {
    uikit: VERSION, renderer: 'web', ...system(), window: [innerWidth, innerHeight],
    build: times, tables: facts().map((t) => ({ table: num(t.table), rows: num(t.rows), columns: num(t.columns) })),
    inputs: Object.values(inputs),
  };
  const lines = Object.entries(head).map(([k, v]) => `"${k}": ${JSON.stringify(v)}`);
  return `{\n${lines.join(',\n')},\n"entries": [\n${entries.map((e) => JSON.stringify(e)).join(',\n')}\n]}\n`;
}

function full() {
  run.full = true;
  run.bar.firstChild.textContent = TEXT.full;
}

function end() {
  clearTimeout(run.timer);
  run.bar.remove();
  run = null;
}

function save(facts) {
  const href = URL.createObjectURL(new Blob([file(facts)], { type: 'application/json' }));
  const day = new Date().toLocaleDateString('sv'); // 2026-12-22, local time
  end();
  Object.assign(document.createElement('a'), { href, download: `uikit-diagnostics_${day}.json` }).click();
  setTimeout(() => URL.revokeObjectURL(href), 60000); // the browser reads it after the click
}

// The first click starts the recording, the second one saves it.
export function toggle(facts) {
  if (run) return save(facts);
  const bar = document.createElement('div');
  bar.id = 'diagnostics';
  bar.setAttribute('role', 'status');
  const button = (text, fire) => {
    const b = Object.assign(document.createElement('wa-button'), { textContent: text, size: 'small', appearance: 'outlined' });
    b.addEventListener('click', fire);
    return b;
  };
  bar.append(Object.assign(document.createElement('span'), { textContent: TEXT.on }),
    button(TEXT.save, () => save(facts)), button(TEXT.drop, end));
  document.body.append(bar);
  run = { start: now(), entries: [], inputs: {}, errors: new Set(), typing: null, action: null, full: false, bar, timer: setTimeout(full, MAX_TIME) };
  return undefined;
}
