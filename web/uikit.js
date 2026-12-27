// uikit web renderer: builds the window from the template and keeps it in sync with the
// application over the WebSocket protocol (docs/protocol.md).
// State-derived content is only ever written as text nodes or properties, never as HTML.
/* global Tabulator, Chart */
import * as core from './core.js';
import * as diagnostics from './diagnostics.js';

const PROTOCOL = 1;
const FORMAT = 1; // highest template format version this renderer knows
const FATAL = ['protocol_mismatch', 'bad_token', 'template_invalid', 'web_only'];
const GERMAN = navigator.language.startsWith('de');
const MSG = GERMAN
  ? { calendar: 'Kalender öffnen', lost: 'Verbindung verloren, neuer Versuch …', ended: 'Sitzung beendet. Dieses Fenster kann geschlossen werden.', error: 'Fehler', invalid: 'Ungültiger Wert', kept: 'Eingabe nicht übernommen', embed: 'Eingebettete Seite', expanded: 'aufgeklappt', collapsed: 'zugeklappt' }
  : { calendar: 'Open calendar', lost: 'Connection lost, retrying …', ended: 'Session ended. You can close this window.', error: 'Error', invalid: 'Invalid value', kept: 'Input not taken over', embed: 'Embedded page', expanded: 'expanded', collapsed: 'collapsed' };

const app = document.getElementById('app');
const overlay = document.getElementById('overlay');
const toasts = document.getElementById('toasts');
const darkQuery = matchMedia('(prefers-color-scheme: dark)');

// The token arrives in the URL fragment (never sent to the server in a request line);
// keep it for reloads of this tab and take it out of the address bar.
const fromHash = /(?:^#|&)token=([^&]+)/.exec(location.hash);
if (fromHash) {
  sessionStorage.setItem('uikit_token', fromHash[1]);
  history.replaceState(null, '', location.pathname + location.search);
}
const token = sessionStorage.getItem('uikit_token') ?? undefined;

let ws;
let ended = false;
let ctx = null; // everything belonging to the currently built window

// A connection can hang without closing (after sleep, or dropped by a proxy), and a page sees no WebSocket
// pings. So it asks with `ping`, which every application answers: with `unknown_type`.
let asked = 0; // questions without an answer yet
let busy = false; // sent something since: its handler may still run, and holds up the answer
let silence; // timer: no message at all since the question

function send(msg) {
  if (ws.readyState !== WebSocket.OPEN) return;
  if (msg.type === 'ping') asked++;
  else busy = true;
  ws.send(JSON.stringify(msg));
}

function ask() {
  if (silence || ws.readyState !== WebSocket.OPEN) return;
  // shortcut: a handler that blocks for more than a minute without a sign of life looks like a dead
  // connection and the window is built again; long work belongs into a long run.
  silence = setTimeout(lost, busy ? 60_000 : 10_000);
  send({ type: 'ping' });
}
setInterval(ask, 30_000);
document.addEventListener('visibilitychange', ask);
addEventListener('online', ask);

function heard() {
  clearTimeout(silence);
  silence = undefined;
}

function lost() {
  heard();
  ws.onopen = ws.onmessage = ws.onclose = null; // a hanging one reports its end only minutes later
  ws.close();
  if (ended) return;
  diagnostics.lost();
  show(MSG.lost);
  setTimeout(async () => {
    // login option: without a valid login the server answers the page with a redirect
    const page = await fetch('/', { redirect: 'manual', cache: 'no-store', signal: AbortSignal.timeout(10_000) }).catch(() => null);
    if (page?.type === 'opaqueredirect') return toLogin();
    return connect();
  }, 2000);
}

function connect() {
  ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws`);
  fresh = true;
  asked = 0;
  ws.onopen = () => {
    diagnostics.socket();
    send({ type: 'hello', protocol: PROTOCOL, renderer: 'web', token, lang: navigator.language.slice(0, 2), link: linkOf(), opened });
    opened = false;
  };
  ws.onmessage = (e) => {
    heard();
    let msg;
    try {
      msg = JSON.parse(e.data);
    } catch {
      return send({ type: 'error', code: 'bad_message', message: 'not JSON' });
    }
    if (asked && msg.type === 'error' && msg.code === 'unknown_type') {
      if (!--asked) busy = false;
      return undefined;
    }
    const handled = diagnostics.message(msg, e.data.length);
    try {
      handle(msg);
    } catch (err) {
      console.error('uikit: failed to handle', msg.type, err);
      diagnostics.error(err);
    }
    return handled();
  };
  ws.onclose = lost;
}

function show(text) {
  overlay.textContent = text;
  overlay.hidden = false;
}

function toLogin() {
  ended = true;
  location.replace(`/login${location.search}`); // a direct link survives the login
}

function stop(text) {
  ended = true;
  show(text);
  ws.close();
}

function handle(msg) {
  switch (msg.type) {
    case 'init':
      return build(msg);
    case 'patch':
      return ctx && refresh(core.applyPatch(ctx.state, msg.ops));
    case 'rows':
      return ctx?.tables[msg.id]?.(msg);
    case 'notify':
      return onRelease(() => notify(msg));
    case 'focus':
      return onRelease(() => { // the element may be one that a held change shows
        const node = document.querySelector(`[data-uk="${CSS.escape(String(msg.id))}"]`);
        (node && (controls.get(node) ?? node))?.focus?.();
      });
    case 'download': {
      // only links to this server: the message must not be able to send the browser elsewhere
      const url = new URL(String(msg.url), location.href);
      if (url.origin !== location.origin || !url.pathname.startsWith('/download/')) return undefined;
      return h('a', '', { href: url.href, download: String(msg.name ?? '') }).click();
    }
    case 'message':
      if (!ctx?.init.template.root.on_message) return console.warn('uikit: message for the page dropped, the window has no on_message');
      posted.push(JSON.stringify(msg.data));
      return window.postMessage(msg.data, location.origin);
    case 'link': {
      const search = new URLSearchParams(msg.params).toString();
      if (sorted(search) === linkShown) return undefined;
      linkShown = sorted(search);
      return history[msg.push ? 'pushState' : 'replaceState'](null, '', search ? `?${search}` : location.pathname);
    }
    case 'close':
      return stop(MSG.ended);
    case 'error':
      if (msg.code === 'logged_out') return toLogin();
      console.error('uikit:', msg.code, msg.message);
      if (FATAL.includes(msg.code)) stop(`${MSG.error}: ${msg.message}`);
      return undefined;
    default:
      return send({ type: 'error', code: 'unknown_type', message: `unknown message type ${msg.type}` });
  }
}

// Direct links (R14.28): the query of the address goes to the application, which decides what to show.
const linkOf = () => Object.fromEntries(new URLSearchParams(location.search));
const sorted = (search) => { const p = new URLSearchParams(search); p.sort(); return p.toString(); };
let linkShown = sorted(location.search);
let opened = true; // the page was just opened, not only connected again
window.addEventListener('popstate', () => { // Back, Forward
  if (sorted(location.search) === linkShown) return;
  linkShown = sorted(location.search);
  send({ type: 'link', params: linkOf() });
});

// Bridge to a script in this page such as a browser extension (on_message, R14.9): its messages
// become events. Any script in the page can send them, so the application must not trust them.
// shortcut: only the last message is kept for (re)connecting, keep one per kind if an extension sends several
const MAX_PAGE_MESSAGE = 16384; // bytes
const posted = []; // sent by the application and still on their way back to this listener
let kept;
let fresh = true; // no init on this connection yet
window.addEventListener('message', (e) => {
  if (e.source !== window || e.origin !== location.origin) return;
  let text;
  try {
    text = JSON.stringify(e.data);
  } catch {
    return; // no JSON, e.g. a cycle
  }
  const own = posted.indexOf(text);
  if (own >= 0) return void posted.splice(own, 1);
  if (!text?.startsWith('{')) return; // objects only
  if (new TextEncoder().encode(text).length > MAX_PAGE_MESSAGE) return console.warn('uikit: message from the page is too large');
  kept = text;
  if (!fresh) forward();
});

function forward() {
  const { root } = ctx.init.template;
  if (kept) event(root, root.on_message, JSON.parse(kept));
}

async function notify(msg) {
  await customElements.whenDefined('wa-toast');
  const variant = { info: 'brand', success: 'success', warning: 'warning', error: 'danger' }[msg.level] ?? 'neutral';
  const seconds = msg.timeout ?? (msg.level === 'error' ? 0 : 4);
  toasts.create(core.text(String(msg.text), ctx?.i18n ?? {}, ctx?.state ?? {}, ctx?.region), { variant, duration: seconds * 1000 });
}

// --- building ------------------------------------------------------------

function build(init) {
  if (init.protocol !== PROTOCOL || !(init.template?.uikit <= FORMAT)) {
    send({ type: 'error', code: 'template_invalid', message: `renderer knows template format ${FORMAT}` });
    return stop(`${MSG.error}: template format ${init.template?.uikit}`);
  }
  const start = performance.now();
  diagnostics.number(init.template.root);
  ctx?.cleanup.forEach((f) => f());
  ctx = { init, state: init.state, i18n: init.i18n ?? {}, region: core.region(init.region ?? navigator.language), watchers: [], tables: {}, navs: {}, cleanup: [], after: [], dialogs: [], charts: new Set(), prints: new Set() };
  applyTheme(init.theme, init.mode);
  document.documentElement.lang = init.lang || 'en';
  app.replaceChildren(render(init.template.root, null));
  ctx.after.splice(0).forEach((f) => f()); // tables and charts need their element in the document
  overlay.hidden = true;
  diagnostics.built(start);
  if (fresh) {
    fresh = false;
    forward();
  }
  return undefined;
}

// A chart is a drawing: it does not follow the CSS variables, so it is drawn again.
function recolor(mode) {
  applyTheme(ctx.init.theme, mode);
  ctx.charts.forEach((draw) => draw());
}
darkQuery.addEventListener('change', () => ctx?.init.mode === 'system' && recolor('system'));

// Printing (Ctrl+P, R14.5): always light, and tables as plain HTML tables with all their rows,
// because Tabulator only has the visible ones in the document. The rest is @media print in uikit.css.
let printed = [];
window.addEventListener('beforeprint', () => {
  if (!ctx) return;
  recolor('light');
  printed.forEach((node) => node.remove()); // in case a browser left out the last afterprint
  printed = [...ctx.prints].map((show) => show()).filter(Boolean);
});
window.addEventListener('afterprint', () => {
  printed.splice(0).forEach((node) => node.remove());
  if (ctx) recolor(ctx.init.mode);
});

function applyTheme(theme, mode) {
  const dark = mode === 'dark' || (mode !== 'light' && darkQuery.matches);
  const c = dark ? theme.dark : theme.light;
  const root = document.documentElement;
  root.classList.toggle('wa-dark', dark);
  root.classList.toggle('wa-light', !dark);
  root.style.fontSize = `${theme.font.size}px`; // the component library sizes everything in rem
  const px = (v) => `${v}px`;
  const vars = {
    '--uk-bg': c.background, '--uk-surface': c.surface, '--uk-surface-alt': c.surface_alt,
    '--uk-text': c.text, '--uk-muted': c.text_muted, '--uk-border': c.border,
    '--uk-primary': c.primary, '--uk-danger': c.danger, '--uk-focus': c.focus,
    '--uk-success': c.success, '--uk-warning': c.warning,
    '--uk-selection': c.selection, '--uk-on-selection': c.on_selection,
    '--uk-font': theme.font.family, '--uk-mono': theme.font.mono, '--uk-radius': px(theme.radius),
    '--uk-s': px(theme.spacing.s), '--uk-m': px(theme.spacing.m), '--uk-l': px(theme.spacing.l),
    // the same theme, in the names the component library reads
    '--wa-color-surface-default': c.surface, '--wa-color-surface-raised': c.surface,
    '--wa-color-surface-lowered': c.background, '--wa-color-surface-border': c.border,
    '--wa-color-text-normal': c.text, '--wa-color-text-quiet': c.text_muted,
    '--wa-color-brand-fill-loud': c.primary, '--wa-color-brand-border-loud': c.primary, '--wa-color-brand-on-loud': c.on_primary,
    '--wa-color-danger-fill-loud': c.danger, '--wa-color-danger-border-loud': c.danger, '--wa-color-danger-on-loud': c.on_danger,
    '--wa-color-focus': c.focus,
    '--wa-form-control-background-color': c.surface, '--wa-form-control-border-color': c.border_input ?? c.border,
    '--wa-form-control-border-radius': px(theme.radius), '--wa-panel-border-radius': px(theme.radius),
    '--wa-border-radius-s': px(theme.radius / 2), '--wa-border-radius-m': px(theme.radius), '--wa-border-radius-l': px(theme.radius * 2),
    '--wa-font-family-body': theme.font.family, '--wa-font-family-heading': theme.font.family, '--wa-font-family-code': theme.font.mono,
  };
  for (const [name, value] of Object.entries(vars)) root.style.setProperty(name, value);
  ctx.colors = c;
}

// --- state plumbing ------------------------------------------------------

// Runs fn now and again whenever one of the state paths in deps changes.
function watch(deps, fn) {
  ctx.watchers.push({ deps, fn });
  fn();
}

// The state is up to date at once, only the drawing waits for the mouse button (R14.10).
// by: the control in which the user made the change; none: the application did.
function refresh(changed, by) {
  onRelease(() => {
    for (const w of [...ctx.watchers]) {
      if (changed.some((c) => w.deps.some((d) => core.affects(c, d)))) w.fn(by);
    }
  });
}

const T = (str) => core.text(String(str), ctx.i18n, ctx.state, ctx.region);
const bindText = (str, apply) => watch(core.textDeps(String(str), ctx.i18n), () => apply(T(str)));
const read = (binding) => core.get(ctx.state, core.bindingPath(binding));

// The user changed a bound value. Returns false if nothing changed.
function change(binding, value, by) {
  const path = core.bindingPath(binding);
  if (JSON.stringify(core.get(ctx.state, path) ?? null) === JSON.stringify(value ?? null)) return false;
  core.applyPatch(ctx.state, [{ path, value }]);
  send({ type: 'change', path, value });
  refresh([path], by);
  return true;
}

// view (R14.15): what the user arranged in a table or split. It may come from an old file, so
// everything read from it is checked where it is used; what does not fit is as in the template.
const isObject = (v) => v !== null && typeof v === 'object' && !Array.isArray(v);
const viewOf = (el) => { const v = el.view && read(el.view); return isObject(v) ? v : {}; };
const remember = (el, part) => !!el.view && change(el.view, { ...viewOf(el), ...part });

// `it`: what the user clicked, if it is not the element itself.
function event(el, name, data, it = el) {
  diagnostics.used(it, el.type === 'table' && data && 'value' in data);
  if (el._index !== undefined) data = { ...data, index: el._index, indexes: el._indexes }; // inside repeat
  if (name) send({ type: 'event', name, source: el.id, data });
}

// A click on a button or menu entry `it`: save the table named by csv, send on_click (with the keys of the
// rows that the table named by shown shows), start or save the diagnostics.
function click(el, it, data) {
  if (it.csv) saveCsv(it.csv);
  if (it.shown) data = { ...data, shown: shownKeys(it.shown) };
  event(el, it.on_click, data, it);
  if (it.diagnostics) diagnostics.toggle(tableSizes);
}

function tableSizes() {
  const find = (el) => [...(el.type === 'table' ? [el] : []), ...(el.children ?? []).flatMap(find)];
  return find(ctx.init.template.root).map((el) => {
    const rows = typeof el.rows === 'string' && read(el.rows);
    return { table: el._no, rows: Array.isArray(rows) ? rows.length : 0, columns: el.columns.length };
  });
}

// The choices of a column with edit select, labels as shown.
const choices = (c) => ((typeof c.options === 'string' ? read(c.options) : c.options) ?? []).map((o) => ({ value: o.value, label: T(String(o.label ?? o.value)) }));
const shownColumns = (table) => table.columns.filter((c) => core.cond(c.visible, ctx.state))
  .map((c) => (c.edit === 'select' ? { ...c, names: choices(c) } : c));
// The rows of a table that pass its filter, straight from the state.
const shownRows = (table) => core.filterRows((table.rows && read(table.rows)) ?? [], shownColumns(table), table.filter && read(table.filter), table.tree, ctx.region);

const byId = (id, el = ctx.init.template.root) => (el.id === id ? el : (el.children ?? []).reduce((hit, child) => hit ?? byId(id, child), undefined));

function shownKeys(id) {
  const table = byId(id);
  if (table?.type !== 'table') return [];
  const keys = (rows) => rows.flatMap((r) => [r[table.row_key ?? 'id'], ...(table.tree ? keys(r.children ?? []) : [])]);
  return keys(shownRows(table));
}

// From the state, so it also works for a table in a hidden tab.
function saveCsv(id) {
  const table = byId(id);
  if (table?.type !== 'table') return console.error('uikit: csv: no table', id);
  const cols = shownColumns(table);
  const text = core.csv(shownRows(table), cols, cols.map((c) => T(c.title)), table.tree, ctx.region);
  const href = URL.createObjectURL(new Blob([text], { type: 'text/csv;charset=utf-8' }));
  const day = new Date().toLocaleDateString('sv'); // 2026-12-22, local time
  h('a', '', { href, download: `${id}_${day}.csv` }).click();
  return setTimeout(() => URL.revokeObjectURL(href), 60000); // the browser reads it after the click
}

// A scope is the list of input checks of one window or dialog. It also carries the scope's
// shortcuts (not "keys": arrays have a keys() method), its default button (submit) and, for a dialog, whether it is open (open).
const validate = (scope) => scope.map((check) => check()).every(Boolean);

// Secret inputs (scope.secrets) never touch the state: their content only travels as event
// data of the scope's buttons and on_submit, and the fields are emptied right after.
function takeSecrets(scope) {
  if (!scope.secrets) return undefined;
  const secrets = {};
  for (const { id, ctl } of scope.secrets) {
    secrets[id] = ctl.value ?? '';
    ctl.value = '';
  }
  return { secrets };
}

const MAC = /Mac|iPhone|iPad/.test(navigator.platform);
const keyLabel = (spec) => (MAC ? spec.replace('Ctrl+', '⌘') : spec);
const addKey = (scope, spec, fire) => spec && (scope.shortcuts ??= []).push({ spec, fire });
// "keys" of a window or dialog: keys without a button
const addKeys = (el, scope) => el.keys?.forEach((k) => addKey(scope, k.key,
  () => (k.enabled === undefined || core.cond(k.enabled, ctx.state)) && event(el, k.on_key, k.data)));

// Keys without Ctrl/Alt belong to a field that takes text, to a select and to an open menu; and
// holding one down must not repeat the action.
const TEXT = 'textarea, select, wa-select, [contenteditable], '
  + 'input:not([type=checkbox], [type=radio], [type=range], [type=color], [type=button])';
const keysTaken = (e) => e.repeat || e.isComposing || !!document.querySelector('wa-dropdown[open], wa-select[open]')
  || e.composedPath().some((n) => n.matches?.(TEXT));

// Shortcuts: while a dialog is open only its own work.
document.addEventListener('keydown', (e) => {
  if (!ctx?.scope) return;
  // Delete without Ctrl/Alt belongs to the text field that has the focus
  const typing = e.composedPath()[0]?.matches?.('input, textarea, [contenteditable]');
  if (typing && e.key === 'Delete' && !e.ctrlKey && !e.metaKey && !e.altKey) return;
  const scope = ctx.dialogs.find((d) => d.open()) ?? ctx.scope;
  const hit = scope.shortcuts?.find((k) => core.keyMatch(k.spec, e, MAC));
  if (!hit || (hit.spec.length === 1 && keysTaken(e))) return;
  e.preventDefault();
  hit.fire();
});

function h(tag, cls, props) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  return Object.assign(node, props);
}

// While a mouse button is down nothing may move: a message that appears or goes when a field
// loses the focus, or a change by the application, would pull the button away from under the
// pointer, and the click would be lost.
let held = null; // functions waiting for the release
document.addEventListener('pointerdown', (e) => { if (e.button === 0) held ??= []; }, true);
for (const type of ['pointerup', 'pointercancel', 'pointermove']) {
  document.addEventListener(type, (e) => {
    // a move without a button: the release was not reported (scrollbar)
    if (!held || (type === 'pointermove' && e.buttons)) return;
    const waiting = held;
    held = null;
    waiting.forEach((f) => setTimeout(f)); // after the click; one by one, so an error stops only its own
  }, true);
}
const onRelease = (f) => (held ? held.push(f) : f());

const controls = new WeakMap(); // wrapper node -> the form control inside it

function render(el, scope) {
  const node = ELEMENTS[el.type](el, scope);
  const ctl = controls.get(node) ?? node;
  if (el.id) node.dataset.uk = el.id;
  node.ukNo = el._no; // tells the designer's preview which element was clicked
  if (el.grow) node.style.flex = `${el.grow} 1 0`;
  if (el.tooltip) bindText(el.tooltip, (v) => { node.title = v; });
  if (el.visible !== undefined) watch(core.condDeps(el.visible), () => { node.hidden = !core.cond(el.visible, ctx.state); });
  if (el.enabled !== undefined) {
    watch(core.condDeps(el.enabled), () => {
      const off = !core.cond(el.enabled, ctx.state);
      ctl.disabled = off;
      if (el.type === 'table' || el.type === 'tree') ctl.inert = off;
    });
  }
  return node;
}

// The browser's own calendar behind a button in the field (R14.53). It belongs to a date field that lies unseen
// under the button; that one needs the focus, or Escape and the arrows would not reach the calendar.
function calendar(el, current, picked) {
  const box = h('span', 'uk-calendar', { slot: 'end' });
  const btn = h('button', '', { type: 'button', title: MSG.calendar });
  const day = h('input', '', { type: 'date', tabIndex: -1 });
  for (const node of [btn, day]) node.setAttribute('aria-label', MSG.calendar);
  if (el.enabled !== undefined) watch(core.condDeps(el.enabled), () => { btn.disabled = !core.cond(el.enabled, ctx.state); });
  btn.addEventListener('click', () => {
    day.value = current(); // stays empty if that is no date
    day.focus();
    try { day.showPicker(); } catch { box.hidden = true; } // not allowed in a frame of another site
  });
  // nothing of this is meant for the field around it
  btn.addEventListener('keydown', (e) => { if (e.key === 'Enter') e.stopPropagation(); });
  day.addEventListener('keydown', (e) => {
    if (!e.ctrlKey && !e.metaKey) e.stopPropagation();
    if (e.key === 'Escape') btn.focus();
  });
  day.addEventListener('change', (e) => e.stopPropagation());
  // a browser may send every day the arrow keys pass: only the one that stands there when the calendar closes counts
  let timer;
  const take = () => {
    let open = false;
    try { open = day.matches(':open'); } catch { /* an older browser: take the day at once */ }
    if (open) timer = setTimeout(take, 50);
    else if (day.value && day.isConnected) picked(day.value);
  };
  day.addEventListener('input', (e) => { e.stopPropagation(); clearTimeout(timer); take(); });
  box.append(btn, day);
  return box;
}

const kids = (el, parent, scope) => parent.append(...el.children.map((c) => render(c, scope)));

function box(el, scope, cls) {
  const node = h('div', `${cls} uk-gap-${el.gap ?? 'm'} uk-pad-${el.padding ?? 'none'}`);
  if (el.align) node.style.alignItems = { start: 'flex-start', center: 'center', end: 'flex-end', stretch: 'stretch' }[el.align];
  kids(el, node, scope);
  return node;
}

// column/grid with a title: a card with a border and a heading around the box.
function card(el, node) {
  if (el.title === undefined) return node;
  const wrap = h('section', 'uk-card');
  const head = h('h3', 'uk-card-title');
  bindText(el.title, (v) => { head.textContent = v; });
  wrap.append(head, node);
  return wrap;
}

// --- accessibility (R14.21 ff) ---------------------------------------------

// Has a screen reader read the text out. A modal dialog hides everything outside from it, so
// every dialog has a region of its own.
function say(node, msg) {
  const region = node.closest('wa-dialog')?.querySelector(':scope > .uk-say') ?? document.getElementById('say');
  region.replaceChildren(h('div', '', { textContent: msg })); // a new node: the same text is read again
}
const sayRegion = () => {
  const region = h('div', 'uk-say uk-hidden');
  region.setAttribute('aria-live', 'polite');
  return region;
};

// The field a Web Awesome control keeps in its shadow root. The *Elements properties can link it
// to nodes out here, ids cannot; a browser without them ignores the link.
async function inner(ctl) {
  await customElements.whenDefined(ctl.localName);
  customElements.upgrade(ctl); // outside the page the browser does not; then the next line waits until it is shown
  await ctl.updateComplete;
  return ctl.shadowRoot.querySelector('[role="combobox"], input, textarea');
}
async function linkError(ctl, error) {
  const field = await inner(ctl);
  field.ariaDescribedByElements = error.hidden ? null : [error];
  field.setAttribute('aria-invalid', String(!error.hidden));
}

// Tabulator's context menu knows no keyboard: roles, focus and keys for the one just opened.
function menuKeys(tab, node) {
  const from = document.activeElement;
  const enter = () => {
    const box = document.querySelector('.tabulator-menu:not([role])');
    if (!box) return;
    box.setAttribute('role', 'menu');
    const items = [...box.querySelectorAll('.tabulator-menu-item')];
    const sub = (it) => it?.classList.contains('tabulator-menu-item-submenu');
    for (const it of items) {
      it.setAttribute('role', 'menuitem');
      it.tabIndex = -1;
      if (it.classList.contains('tabulator-menu-item-disabled')) it.setAttribute('aria-disabled', 'true');
      if (sub(it)) {
        it.setAttribute('aria-haspopup', 'menu');
        it.addEventListener('click', enter);
      }
    }
    const parent = document.activeElement.closest('.tabulator-menu-item');
    items[0]?.focus({ preventScroll: true });
    // some browsers send this only when the menu key is released, and the focus is here by then
    box.addEventListener('contextmenu', (e) => { e.preventDefault(); e.stopPropagation(); });
    box.addEventListener('keydown', (e) => {
      const at = items.indexOf(document.activeElement);
      const root = tab.modules.menu.rootPopup;
      const act = {
        ArrowDown: () => items[(at + 1) % items.length].focus(),
        ArrowUp: () => items[(Math.max(at, 0) + items.length - 1) % items.length].focus(),
        Home: () => items[0].focus(),
        End: () => items.at(-1).focus(),
        Enter: () => items[at]?.click(),
        ' ': () => items[at]?.click(),
        ArrowRight: () => sub(items[at]) && items[at].click(),
        ArrowLeft: () => {
          if (!parent) return;
          let popup = root;
          while (popup.childPopup && popup.childPopup.element !== box) popup = popup.childPopup;
          popup.childPopup?.hide();
          parent.focus();
        },
        Escape: () => root?.hide(),
        Tab: () => root?.hide(),
      }[e.key];
      if (!act) return;
      e.preventDefault();
      e.stopPropagation(); // Escape closes the menu, not the dialog around the table
      act();
    });
  };
  enter();
  return () => { // the menu is gone: the focus goes back to where it was
    if (document.activeElement === document.body) (from === document.body ? node : from).focus({ preventScroll: true });
  };
}

const DATA_IMAGE =/^data:image\/(png|jpeg);base64,/;

// --- elements ------------------------------------------------------------

const ELEMENTS = {
  window(el) {
    const scope = [];
    ctx.scope = scope;
    const root = h('div', 'uk-window');
    const body = h('div', `uk-body uk-column uk-gap-m uk-pad-${el.padding ?? 'none'}`);
    const places = { menu: [], toolbar: [], statusbar: [], dialog: [] };
    for (const child of el.children) {
      if (child.type === 'tray') continue; // native only
      if (places[child.type]) places[child.type].push(render(child, child.type === 'dialog' ? [] : scope));
      else body.append(render(child, scope));
    }
    root.append(...places.menu, ...places.toolbar, body, ...places.statusbar, ...places.dialog);
    bindText(el.title, (v) => { document.title = v; });
    addKeys(el, scope);
    if (el.on_blur) {
      const blur = () => event(el, el.on_blur);
      window.addEventListener('blur', blur);
      ctx.cleanup.push(() => window.removeEventListener('blur', blur));
    }
    return root;
  },

  row: (el, scope) => box(el, scope, 'uk-row'),
  column: (el, scope) => card(el, box(el, scope, 'uk-column')),
  toolbar: (el, scope) => box({ ...el, gap: 's' }, scope, 'uk-toolbar'),
  statusbar: (el, scope) => box({ ...el, gap: 'l' }, scope, 'uk-statusbar'),

  grid(el, scope) {
    const node = box(el, scope, 'uk-grid');
    node.style.setProperty('--uk-cols', el.columns); // uikit.css: at most this many, fewer when narrow
    return card(el, node);
  },

  tabs(el, scope) {
    const group = h('wa-tab-group', el._indexes !== undefined ? 'uk-fit' : '');
    const heads = el.children.map((tab, i) => {
      const head = h('wa-tab', '', { slot: 'nav', panel: `t${i}` });
      bindText(tab.title, (v) => { head.textContent = v; });
      const panel = h('wa-tab-panel', '', { name: `t${i}` });
      const body = h('div', 'uk-column uk-gap-m uk-tabbody');
      kids(tab, body, scope);
      head.ukNo = panel.ukNo = tab._no;
      panel.append(body);
      group.append(head, panel);
      return head;
    });
    // A hidden tab cannot stay open: the first visible one is shown instead (Web Awesome then sends wa-tab-show).
    const open = (i) => {
      const head = heads[i] && !heads[i].hidden ? heads[i] : heads.find((t) => !t.hidden);
      if (head) group.active = head.panel;
    };
    el.children.forEach((tab, i) => {
      if (tab.visible === undefined && tab.enabled === undefined) return;
      const head = heads[i];
      watch([...core.condDeps(tab.visible), ...core.condDeps(tab.enabled)], () => {
        const shown = core.cond(tab.visible, ctx.state);
        head.hidden = !shown;
        head.toggleAttribute('disabled', !shown || !core.cond(tab.enabled, ctx.state)); // keeps it out of arrow-key focus
        if (!shown && (group.active || 't0') === head.panel) open(0);
      });
    });
    if (el.value) watch([core.bindingPath(el.value)], () => open(read(el.value) ?? 0));
    group.addEventListener('wa-tab-show', (e) => {
      if (e.target !== group) return; // a nested tab group
      const index = Number(e.detail.name.slice(1));
      if (!el.value || change(el.value, index)) event(el, el.on_change, { value: index });
    });
    return group;
  },

  split(el, scope) {
    const split = h('wa-split-panel', '', { orientation: el.orientation ?? 'horizontal' });
    let stacked = false; // R14.29: too narrow for two panes side by side
    const place = () => {
      const { ratio } = stacked ? {} : viewOf(el);
      split.position = (typeof ratio === 'number' && ratio >= 0.1 && ratio <= 0.9 ? ratio : el.ratio ?? 0.5) * 100;
    };
    if (el.view) {
      watch([core.bindingPath(el.view)], () => stacked || place());
      const save = () => {
        if (stacked) return; // a height is no width to remember
        const { position } = split;
        if (!(position > 0 && position < 100)) return; // collapsed: only in this window, Enter opens it again
        const ratio = Math.round(Math.max(10, Math.min(90, position)) * 10) / 1000;
        if (position !== start && remember(el, { ratio })) place();
      };
      let start; // only what the user moved is kept, not a size the component calculates itself
      const onDivider = (e) => e.composedPath().includes(split.divider);
      split.addEventListener('pointerdown', (e) => { if (onDivider(e)) { start = split.position; onRelease(save); } });
      split.addEventListener('keydown', (e) => { if (onDivider(e)) start = split.position; }, true);
      split.addEventListener('keyup', (e) => onDivider(e) && save());
    } else place();
    if (split.orientation === 'horizontal') {
      new ResizeObserver(() => {
        const width = split.offsetWidth;
        if (!width || (width < 600) === stacked) return; // no width: in a hidden tab
        stacked = !stacked;
        split.orientation = stacked ? 'vertical' : 'horizontal';
        split.classList.toggle('uk-stacked', stacked);
        place();
      }).observe(split);
    }
    el.children.forEach((child, i) => {
      const pane = h('div', 'uk-pane', { slot: i ? 'end' : 'start' });
      pane.append(render(child, scope));
      // the arrow keys must reach what is out of sight, not every browser cares for that itself
      const sized = new ResizeObserver(() => {
        if (pane.scrollHeight > pane.clientHeight || pane.scrollWidth > pane.clientWidth) pane.tabIndex = 0;
        else pane.removeAttribute('tabindex');
      });
      sized.observe(pane);
      sized.observe(pane.firstElementChild);
      split.append(pane);
    });
    return split;
  },

  text(el) {
    const node = h({ heading: 'h2', subheading: 'h3' }[el.style] ?? 'div', `uk-text uk-text-${el.style ?? 'normal'}`);
    if (el.align) node.style.textAlign = el.align;
    bindText(el.text, (v) => { node.textContent = v; });
    return node;
  },

  // Rebuilt only when the list's length changes; values follow through the normal bindings of
  // the expanded entries. What the old entries registered (watchers, checks, shortcuts) goes,
  // including what inner repeats (R3.52) registered since; they hand their drop to ctx.drops.
  repeat(el, scope) {
    const node = h('div', `uk-column uk-gap-${el.gap ?? 'm'} uk-pad-${el.padding ?? 'none'}`);
    const list = core.bindingPath(el.items);
    let length = -1;
    let dead = false; // dropped by an outer repeat; refresh() may still call this watcher once
    let mine = { watchers: [], checks: [], keys: [] };
    let inner = [];
    const drop = () => {
      inner.forEach((d) => d());
      ctx.watchers = ctx.watchers.filter((w) => !mine.watchers.includes(w));
      for (const c of mine.checks) if (scope.includes(c)) scope.splice(scope.indexOf(c), 1);
      if (scope.shortcuts) scope.shortcuts = scope.shortcuts.filter((k) => !mine.keys.includes(k));
    };
    ctx.drops?.push(() => { dead = true; drop(); });
    watch([list], () => {
      const items = read(el.items);
      const n = Array.isArray(items) ? items.length : 0;
      if (dead || n === length) return;
      length = n;
      drop();
      const w0 = ctx.watchers.length;
      const c0 = scope.length;
      const k0 = scope.shortcuts?.length ?? 0;
      const outer = ctx.drops;
      const a0 = ctx.after.length;
      ctx.drops = inner = [];
      node.replaceChildren(...Array.from({ length: n }, (_, i) => render(core.expand(el.children[0], list, i, el._indexes), scope)));
      ctx.drops = outer;
      // tables in the entries (R3.56) need their element in the document; at start init runs them
      if (node.isConnected) ctx.after.splice(a0).forEach((f) => f());
      mine = { watchers: ctx.watchers.slice(w0), checks: scope.slice(c0), keys: scope.shortcuts?.slice(k0) ?? [] };
    });
    return node;
  },

  input(el, scope) {
    const multi = el.kind === 'multiline';
    const ctl = h(multi ? 'wa-textarea' : 'wa-input');
    // R14.53: these are text fields in the chosen region; the browser's own ones would follow the browser
    const kind = !el.secret && ['date', 'time', 'datetime', 'number'].includes(el.kind) ? el.kind : undefined;
    // no inputMode for numbers: such a keypad has the decimal sign of the phone, maybe not the one of the region
    if (!multi) ctl.type = kind ? 'text' : el.kind === 'datetime' ? 'datetime-local' : el.kind ?? (el.secret ? 'password' : 'text');
    else if (el.rows) ctl.rows = el.rows;
    const show = (v) => (kind ? core.format(v, kind, ctx.region, '') : String(v ?? ''));
    const none = kind === 'number' ? null : '';
    if (el.align) ctl.style.setProperty('--uk-align', el.align); // uikit.css hands it to the inner field
    const error = h('div', 'uk-error', { hidden: true });
    error.setAttribute('role', 'alert');
    const wrap = h('div', 'uk-field');
    wrap.append(ctl, error);
    controls.set(wrap, ctl);
    if (el.label) bindText(el.label, (v) => { ctl.label = v; });
    if (el.placeholder) bindText(el.placeholder, (v) => { ctl.placeholder = v; });
    else if (kind && kind !== 'number') ctl.placeholder = core.hint(kind, ctx.region, GERMAN);
    // undefined: what stands there is no date, time or number
    const value = () => (kind ? core.typed(kind, ctl.value ?? '', ctx.region, read(el.value))
      : el.kind === 'number' ? (ctl.value ? Number(ctl.value) : null) : ctl.value ?? ''); // number: a secret one
    if (el.on_focus) ctl.addEventListener('focus', () => event(el, el.on_focus));
    let refused = null; // the text that is no date, time or number and that the application was told about (R14.56)
    let own = ''; // message of the field's own validation; wins over the application's error
    const paint = () => onRelease(() => {
      const msg = own || (el.error ? T(el.error) : '');
      error.hidden = !msg;
      error.textContent = msg;
      wrap.classList.toggle('uk-invalid', !!msg);
      linkError(ctl, error);
    });
    const check = () => {
      const v = value();
      const ok = wrap.hidden || ctl.disabled || (v !== undefined && core.valid(el, v));
      own = ok ? '' : T(el.message ?? MSG.invalid) + (v === undefined ? ` (${core.hint(kind, ctx.region, GERMAN)})` : '');
      paint();
      return ok;
    };
    if (el.error) watch(core.textDeps(String(el.error), ctx.i18n), () => paint());
    if (el.secret) (scope.secrets ??= []).push({ id: el.id, ctl });
    else {
      watch([core.bindingPath(el.value)], (by) => {
        if (by === ctl) return; // commit takes care of the text; one that is not understood stays for correcting
        refused = null;
        const v = read(el.value);
        const typed = value();
        if (kind && ctl.value && typed !== undefined && typed === (v ?? none)) return; // typed another way: 1.2.26
        if (ctl.value === show(v)) return; // do not disturb the cursor
        ctl.value = show(v);
        if (own) { // it was about the text that is gone
          own = '';
          paint();
        }
      });
    }
    scope.push(check);
    const commit = () => {
      if (el.secret) return check();
      const known = value();
      const v = known ?? none; // the application gets nothing instead of a text that is no date
      const untouched = kind && (ctl.value ?? '') === show(read(el.value));
      const changed = !untouched && change(el.value, v, ctl);
      if (kind && known !== undefined && ctl.value !== show(v)) ctl.value = show(v); // 1.2.26 becomes 01.02.2026
      if (changed || (kind && (ctl.value || own))) check();
      const nope = known === undefined && !untouched ? ctl.value : null;
      const told = nope === refused;
      refused = nope;
      if (changed || !told) event(el, el.on_change, { value: v, ...(nope !== null && { invalid: true }) });
    };
    if ((kind === 'date' || kind === 'datetime') && HTMLInputElement.prototype.showPicker) {
      ctl.append(calendar(el, () => core.format(value(), 'date'), (day) => {
        const time = kind === 'datetime' && value() ? core.format(value(), 'time', ctx.region) : '';
        ctl.value = `${core.format(day, 'date', ctx.region)}${kind === 'datetime' ? ` ${time}` : ''}`;
        ctl.focus();
        if (kind === 'date' || time) commit();
        else ctl.addEventListener('blur', commit, { once: true }); // the time is still to be typed; if not, say so
      }));
    }
    if (el.suggestions && !multi) {
      // The component keeps its field in a shadow root, where a <datalist> cannot reach it: own list.
      // shortcut: the list opens inside the field's box, so a scrolling parent can clip it;
      // move it to a popup layer if a project shows suggestions at the bottom edge of a dialog.
      const list = h('div', 'uk-suggest', { hidden: true });
      list.setAttribute('role', 'listbox');
      if (el.label) bindText(el.label, (v) => list.setAttribute('aria-label', v));
      wrap.append(list);
      let hits = [];
      let active = -1;
      let field = null;
      const mark = () => {
        [...list.children].forEach((o, i) => o.setAttribute('aria-selected', String(i === active)));
        if (!field) return;
        field.setAttribute('aria-expanded', String(!list.hidden));
        field.ariaActiveDescendantElement = list.hidden ? null : list.children[active] ?? null;
      };
      inner(ctl).then((f) => {
        field = f;
        f.setAttribute('role', 'combobox');
        f.setAttribute('aria-autocomplete', 'list');
        f.ariaControlsElements = [list];
        mark();
      });
      const close = () => { list.hidden = true; active = -1; mark(); };
      const pick = (s) => { ctl.value = s; close(); };
      const show = () => {
        hits = core.suggest(read(el.suggestions), ctl.value);
        active = -1;
        list.replaceChildren(...hits.map((s) => {
          const option = h('div', 'uk-suggest-item', { textContent: s });
          option.setAttribute('role', 'option');
          // mousedown, not click: the field must not lose the focus first
          option.addEventListener('mousedown', (e) => { e.preventDefault(); pick(s); commit(); });
          return option;
        }));
        list.hidden = !hits.length;
        mark();
      };
      ctl.addEventListener('input', show);
      ctl.addEventListener('focusin', show);
      ctl.addEventListener('focusout', close);
      // Registered before the Enter handler below, so a marked suggestion is taken over first.
      ctl.addEventListener('keydown', (e) => {
        if (list.hidden) return;
        const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
        if (step) {
          e.preventDefault();
          active = Math.max(0, Math.min(hits.length - 1, active + step));
          mark();
        } else if (e.key === 'Escape') close();
        else if (e.key === 'Enter' && active >= 0) pick(hits[active]);
      });
    }
    ctl.addEventListener('change', commit);
    if (el.live) {
      let timer;
      // 26.12.20 on the way to 2026 is a date too: such a field waits until the text is written out
      const done = () => !kind || (value() !== undefined && show(value()) === (ctl.value ?? ''));
      ctl.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(() => done() && commit(), 150); });
    }
    if (el.navigates && !multi) {
      // after the suggestion list's handler: a list that is open takes the arrows first
      ctl.addEventListener('keydown', (e) => {
        if (e.defaultPrevented || e.ctrlKey || e.altKey || e.metaKey || e.shiftKey) return;
        if (ctx.navs[el.navigates]?.(e.key)) e.preventDefault();
      });
    }
    const submit = () => {
      commit();
      if (!el.on_submit) scope.submit?.();
      else if (validate(scope)) event(el, el.on_submit, takeSecrets(scope), { type: 'submit', _no: el._no });
    };
    if (multi && el.on_submit) {
      ctl.addEventListener('keydown', (e) => {
        const plain = () => el.enter_submits !== undefined && core.keyMatch('Enter', e, MAC)
          && core.cond(el.enter_submits, ctx.state) && !matchMedia('(pointer: coarse)').matches;
        if (e.isComposing || !(core.keyMatch('Ctrl+Enter', e, MAC) || plain())) return;
        e.preventDefault();
        e.stopPropagation(); // the field wins over a shortcut with the same key
        if (!e.repeat) submit();
      });
    } else if (!multi && el.kind !== 'color') { // there Enter opens the picker
      ctl.addEventListener('keydown', (e) => { if (e.key === 'Enter') submit(); });
    }
    return wrap;
  },

  select(el) {
    const ctl = h('wa-select');
    if (el.on_focus) ctl.addEventListener('focus', () => event(el, el.on_focus));
    if (el.label) bindText(el.label, (v) => { ctl.label = v; });
    const bound = typeof el.options === 'string';
    const options = () => (bound ? read(el.options) : el.options) ?? [];
    const deps = bound ? [core.bindingPath(el.options)] : el.options.flatMap((o) => core.textDeps(String(o.label), ctx.i18n));
    let shown = '';
    // Option values may be anything in the state, so the control works with list positions.
    watch([core.bindingPath(el.value), ...deps], () => {
      const list = options();
      const labels = list.map((o) => T(o.label));
      if (JSON.stringify(labels) !== shown) {
        shown = JSON.stringify(labels);
        ctl.replaceChildren(...labels.map((label, i) => h('wa-option', '', { value: String(i), textContent: label })));
      }
      const i = list.findIndex((o) => o.value === read(el.value));
      ctl.value = i < 0 ? '' : String(i);
    });
    ctl.addEventListener('change', () => {
      const option = options()[Number(ctl.value)];
      if (option && change(el.value, option.value)) event(el, el.on_change, { value: option.value });
    });
    if (!el.error) return ctl;
    const error = h('div', 'uk-error');
    error.setAttribute('role', 'alert');
    const wrap = h('div', 'uk-field');
    wrap.append(ctl, error);
    controls.set(wrap, ctl);
    bindText(el.error, (v) => {
      error.hidden = !v;
      error.textContent = v;
      wrap.classList.toggle('uk-invalid', !!v);
      linkError(ctl, error);
    });
    return wrap;
  },

  checkbox: (el) => toggle(el, 'wa-checkbox'),
  switch: (el) => toggle(el, 'wa-switch'),

  button(el, scope) {
    const btn = h('wa-button');
    btn.variant = { primary: 'brand', danger: 'danger' }[el.variant] ?? 'neutral';
    btn.appearance = btn.variant === 'neutral' ? 'outlined' : 'accent';
    bindText(el.text, (v) => { btn.textContent = v; });
    // checkVisibility: also false inside a hidden tab or a closed dialog
    const fire = () => {
      if (btn.disabled || !btn.checkVisibility() || (el.validate && !validate(scope))) return;
      click(el, el, takeSecrets(scope));
    };
    btn.addEventListener('click', fire);
    addKey(scope, el.shortcut, fire);
    if (el.default) scope.submit = fire;
    return btn;
  },

  stat(el) {
    // With an event the tile is a real button: focus, Enter/Space and "disabled" come for free.
    const node = h(el.on_click ? 'button' : 'div', 'uk-stat');
    const value = h('div', 'uk-stat-value');
    const label = h('div', 'uk-stat-label');
    node.append(value, label);
    bindText(el.text, (v) => { value.textContent = v; });
    bindText(el.label, (v) => { label.textContent = v; });
    if (el.variant !== undefined) bindText(el.variant, (v) => { node.dataset.variant = v; });
    if (el.on_click) {
      node.type = 'button';
      node.addEventListener('click', () => event(el, el.on_click));
    }
    if (el.active !== undefined) {
      watch(core.condDeps(el.active), () => {
        const on = core.cond(el.active, ctx.state);
        node.classList.toggle('uk-stat-active', on);
        if (el.on_click) node.setAttribute('aria-pressed', String(on));
      });
    }
    return node;
  },

  progress(el) {
    const node = h('div', 'uk-progress');
    const bar = h('wa-progress-bar');
    node.append(bar);
    if (el.label) {
      const label = h('div', 'uk-progress-label');
      node.prepend(label);
      bindText(el.label, (v) => { label.textContent = v; bar.label = v; });
    }
    watch([core.bindingPath(el.value)], () => {
      const v = read(el.value);
      const known = typeof v === 'number';
      bar.indeterminate = !known;
      bar.value = known ? Math.max(0, Math.min(100, v)) : 0;
    });
    return node;
  },

  table(el) {
    const node = h('div', 'uk-table', { tabIndex: 0 });
    if (el.label) bindText(el.label, (v) => node.setAttribute('aria-label', v));
    const key = el.row_key ?? 'id';
    const keyOf = (row) => row.getData()[key];
    const align = { start: 'left', center: 'center', end: 'right' };
    const size = 100; // rows per request of a paged table
    // copies, Tabulator writes into its row data (children too in a tree table)
    const rows = () => shownRows(el).map((r) => structuredClone(r));
    const filtering = () => !!el.filter && core.filtering(read(el.filter)); // then every tree row is open
    const open = new Set(); // row keys of expanded tree rows (R3.53), kept over new rows
    let tab;
    let ready = false;
    let selected = null;
    let pending = null; // open rows_request: { offset, resolve }
    let total = 0; // rows of a paged table, loaded or not
    const NO_SORT = { key: null, dir: 'none' };
    let lastSort = JSON.stringify(NO_SORT);

    const list = () => tab.getRows(el.tree ? 'display' : 'active'); // display: with the open child rows
    const rowOf = (k) => list().find((r) => keyOf(r) === k);

    // Whatever rebuilds cells waits while a cell is open for editing or the mouse button is down,
    // otherwise the text being typed or the click would be lost.
    let editing = null; // the open cell: { row_key, key }
    const waiting = new Set();
    const flush = async () => {
      if (editing || !ready) return;
      // an open list of a select cell: nothing tells when it closes without a choice, so look again
      // shortcut: a browser without :open (Safari) closes the list when new rows arrive, upgrade if somebody misses choices
      if (waiting.size && CSS.supports('selector(:open)') && node.querySelector('.uk-cell-select:open')) return void setTimeout(flush, 200);
      const run = [...waiting];
      waiting.clear();
      const cell = node.contains(document.activeElement) && document.activeElement.closest('.uk-live');
      const row = cell && list().find((r) => r.getElement() === cell.closest('.tabulator-row'));
      const k = row && keyOf(row);
      await Promise.all(run.map((f) => f()));
      // the checkbox or button that had the focus has been replaced: give it to the new one
      if (!row || !ready || document.activeElement !== document.body) return;
      const again = rowOf(k)?.getCell(cell.getAttribute('tabulator-field')).getElement().querySelector('input, button, select');
      (again ?? node).focus({ preventScroll: true });
    };
    const hold = (f) => { waiting.add(f); onRelease(flush); };
    const rebuild = () => tab.replaceData(rows());
    // R14.38: the same rows with other values: only those that differ are drawn again
    const reload = () => {
      if (el.paged) return tab.setData();
      const next = shownRows(el);
      const old = tab.getRows();
      // Tabulator does not draw a changed row again that has no size (hidden tab)
      if (el.tree || !node.offsetWidth || next.length !== old.length || next.some((r, i) => r[key] !== keyOf(old[i]))) return rebuild();
      const changed = old.flatMap((row, i) => (JSON.stringify(row.getData()) === JSON.stringify(next[i]) ? [] : [[row, next[i]]]));
      if (changed.length > 1000) return rebuild(); // measured: from there on the whole table is faster
      return Promise.all(changed.map(([row, r]) => {
        const gone = Object.keys(row.getData()).filter((k) => !(k in r)); // update() only adds and replaces
        const done = row.update({ ...structuredClone(r), ...Object.fromEntries(gone.map((k) => [k, undefined])) });
        // update() draws only the cells whose own value changed, not the one that shows an error or is locked
        return el.columns.some((c) => c.error || c.locked) ? done.then(() => row.reformat()) : done;
      }));
    };
    const restore = () => tab.getRows('visible').forEach((r) => r.reformat());

    // Cells never write: they send an event, the application changes the row or leaves it.
    const known = (k, all) => all.some((r) => r[key] === k || (el.tree && known(k, r.children ?? [])));
    let asked = {}; // the cell edited last: an error the application sets there is its answer and is read out
    const edited = (k, c, value) => {
      if (el.rows && !known(k, read(el.rows) ?? [])) return false; // the row is gone meanwhile
      asked = { row_key: k, key: c.key };
      event(el, el.on_edit, { row_key: k, key: c.key, value });
      return true;
    };
    // R14.60: a field of the row that the column names locks the cell
    const locked = (row, c) => !!c.locked && core.truthy(row.getData()[c.locked]);
    const editable = (row) => el.columns.filter((c) => ['text', 'select'].includes(c.edit) && !locked(row, c) && (c.visible === undefined || core.cond(c.visible, ctx.state)));
    // R14.59: why the application did not take an edit, from the field of the row that the column names
    const errorOf = (data, c) => String((c.error && data[c.error]) ?? '');
    const complain = (ctl, why) => {
      ctl.setAttribute('aria-invalid', 'true');
      ctl.setCustomValidity(why);
      ctl.reportValidity(); // the browser's own message at the field
    };
    // By F2 and Tab: a text cell opens, a select cell gets the focus.
    const enter = (row, c) => (c.edit === 'select' ? row.getCell(c.key).getElement().querySelector('select')?.focus() : openCell(row, c));
    const openCell = (row, c) => {
      const me = { row_key: keyOf(row), key: c.key };
      if (editing?.row_key === me.row_key && editing.key === me.key) return;
      editing = me;
      const box = row.getCell(c.key).getElement();
      const old = row.getData()[c.key];
      const kind = c.format?.split(':')[0]; // R14.54: the open cell shows and takes what an input field of this kind does
      const input = h('input', 'uk-cell-input', { value: kind ? core.format(old, kind, ctx.region, '') : String(old ?? '') });
      const clean = input.value; // without the line breaks of `old`, so leaving the cell is no edit
      input.setAttribute('aria-label', T(c.title));
      const hint = kind && ` (${core.hint(kind, ctx.region, GERMAN)})`;
      const typed = () => (input.value === clean ? old : kind ? core.typed(kind, input.value, ctx.region, old) : input.value);
      const refused = () => input.value !== clean && typed() === undefined; // no date, time or number
      const finish = (commit, next) => {
        if (editing !== me) return;
        editing = null;
        const value = typed();
        const sent = commit && !refused() && value !== old && edited(me.row_key, c, value);
        box.textContent = shownAs(c, sent ? value : old); // until restore or the application's new rows
        if (commit && refused()) notify({ level: 'warning', text: `${MSG.kept}: ${T(c.title)}${hint}` });
        if (next && (sent || value === old)) enter(row, next);
        hold(restore);
      };
      input.addEventListener('input', () => {
        input.removeAttribute('aria-invalid');
        input.setCustomValidity('');
      });
      input.addEventListener('blur', () => finish(true));
      input.addEventListener('contextmenu', (e) => e.stopPropagation()); // the browser's own, with "paste"
      input.addEventListener('keydown', (e) => {
        // neither the dialog around the table nor Tabulator's own keys (they scroll and take the focus) get these
        if (['Enter', 'Escape', 'Tab', 'Home', 'End', 'PageUp', 'PageDown'].includes(e.key)) e.stopPropagation();
        if (e.isComposing || !['Enter', 'Escape', 'Tab'].includes(e.key)) return;
        if (e.key !== 'Escape' && refused()) { // stays open for correcting
          e.preventDefault();
          return complain(input, MSG.invalid + hint);
        }
        if (e.key === 'Tab') {
          const cols = editable(row);
          const next = !e.shiftKey && cols[cols.indexOf(c) + 1];
          if (next) e.preventDefault();
          return next && finish(true, next); // otherwise the focus moves on, that commits
        }
        e.preventDefault();
        finish(e.key === 'Enter');
        node.focus({ preventScroll: true });
      });
      me.scrolled = () => input.isConnected || finish(true); // its row was scrolled away
      box.replaceChildren(input);
      input.focus();
      input.select();
      const why = errorOf(row.getData(), c);
      if (why) complain(input, why);
    };
    // R14.27: every row has room for this many lines; the renderer never measures a text
    const lines = el.lines ?? 1;
    const rowHeight = ctx.init.theme.row_height + (lines - 1) * Math.round(ctx.init.theme.font.size * 1.4);
    if (lines > 1) node.style.setProperty('--uk-lines', lines);
    // spans, as they also go into a cell button
    const shownAs = (c, v) => (c.edit === 'select' && choices(c).find((o) => o.value === v)?.label) || core.format(v, c.format, ctx.region);
    const lineCell = (c) => (cell) => h('span', 'uk-lines', { textContent: shownAs(c, cell.getValue()) });
    // R14.58: what the cell shows, with the browser's own list lying invisible over it
    const pickCell = (c, show) => (cell) => {
      const [row, value, list] = [cell.getRow(), cell.getValue(), choices(c)];
      const ctl = h('select', 'uk-cell-select');
      ctl.setAttribute('aria-label', T(c.title));
      ctl.append(...list.map((o) => h('option', '', { textContent: o.label })));
      const at = list.findIndex((o) => o.value === value);
      ctl.selectedIndex = at; // -1: a value that is not in the list
      ctl.addEventListener('mousedown', () => select(keyOf(row)));
      ctl.addEventListener('change', () => {
        const picked = list[ctl.selectedIndex];
        ctl.selectedIndex = at; // the application's new rows show it
        edited(keyOf(row), c, picked.value);
      });
      ctl.addEventListener('focus', () => { const why = errorOf(row.getData(), c); if (why) complain(ctl, why); });
      ctl.addEventListener('keydown', (e) => {
        const cols = editable(row);
        const next = e.key === 'Tab' && !e.shiftKey && cols[cols.indexOf(c) + 1];
        if (!next) return;
        e.preventDefault();
        enter(row, next);
      });
      const box = document.createDocumentFragment();
      box.append(show(cell), ctl);
      return box;
    };
    const markError = (c, draw) => (cell) => {
      const why = errorOf(cell.getData(), c);
      const box = cell.getElement();
      const content = draw(cell);
      box.classList.toggle('uk-wrong', !!why);
      box.title = why;
      const ctl = content.querySelector?.('select, input') ?? (content.matches?.('input') ? content : box);
      if (why) {
        ctl.setAttribute('aria-invalid', 'true');
        ctl.setAttribute('aria-description', why);
        if (asked.row_key === keyOf(cell.getRow()) && asked.key === c.key) {
          asked = {};
          say(node, `${T(c.title)}: ${why}`);
        }
      } else {
        box.removeAttribute('aria-invalid');
        box.removeAttribute('aria-description');
      }
      return content;
    };
    const cellFormat = (c) => {
      const draw = c.locked ? lockable(c) : cellContent(c);
      return c.error ? markError(c, draw) : draw;
    };
    const liveClass = (c) => ({ text: 'uk-live uk-edit', select: 'uk-live uk-edit uk-pick' }[c.edit] ?? 'uk-live');
    // A locked cell is one like any other: without these classes a click on it belongs to the row.
    const lockable = (c) => {
      const [draw, show] = [cellContent(c), shownCell(c)];
      return (cell) => {
        const off = locked(cell.getRow(), c);
        liveClass(c).split(' ').forEach((name) => cell.getElement().classList.toggle(name, !off));
        if (off && c.edit !== 'checkbox') return show(cell);
        const content = draw(cell);
        if (off) content.disabled = true;
        return content;
      };
    };
    const shownCell = (c) => (c.badges ? badgeCell(c) : lines > 1 ? lineCell(c) : (cell) => document.createTextNode(shownAs(c, cell.getValue())));
    const cellContent = (c) => {
      if (c.edit === 'checkbox') {
        return (cell) => {
          const box = h('input', '', { type: 'checkbox', checked: !!cell.getValue() });
          box.setAttribute('aria-label', T(c.title));
          box.addEventListener('change', () => {
            const value = box.checked;
            box.checked = !value; // the application's new rows show it
            edited(keyOf(cell.getRow()), c, value);
          });
          return box;
        };
      }
      const show = shownCell(c);
      if (c.edit === 'select') return pickCell(c, show);
      if (!c.on_click) return show;
      return (cell) => {
        if ((cell.getValue() ?? '') === '') return ''; // an empty cell is no button
        const btn = h('button', 'uk-cell-button', { type: 'button' });
        btn.append(show(cell));
        btn.setAttribute('aria-label', `${T(c.title)}: ${btn.textContent}`);
        btn.addEventListener('click', () => event(el, c.on_click, { row_key: keyOf(cell.getRow()), key: c.key }));
        return btn;
      };
    };

    const mark = (row) => {
      const on = selected !== null && keyOf(row) === selected;
      row.getElement().classList.toggle('uk-selected', on);
      row.getElement().setAttribute('aria-selected', String(on));
    };
    let marked = null; // the last selected row; 'visible' does not have it once it is scrolled away
    const paint = () => {
      if (!ready) return;
      if (marked?.getElement()) mark(marked);
      marked = rowOf(selected);
      if (marked) mark(marked); // drawn before and out of sight: Tabulator does not format it again
      tab.getRows('visible').forEach(mark);
    };
    const select = (k) => {
      if (k === selected) return;
      selected = k;
      if (el.selected) change(el.selected, k);
      paint();
      event(el, el.on_select, { row_key: k });
    };
    if (el.selected) {
      watch([core.bindingPath(el.selected)], () => {
        selected = read(el.selected) ?? null;
        paint();
        // a row of a paged table that is not loaded yet cannot be reached: the promise fails
        if (ready && selected !== null && !editing) tab.scrollToRow(selected, 'nearest', false).catch(() => {});
      });
    }
    if (el.rows) watch([el.rows, el.filter].filter(Boolean).map(core.bindingPath), () => hold(reload));
    const conditional = el.columns.filter((c) => c.visible !== undefined);
    const showColumns = () => conditional.forEach((c) => (core.cond(c.visible, ctx.state) ? tab.showColumn(c.key) : tab.hideColumn(c.key)));
    if (conditional.length) watch(conditional.flatMap((c) => core.condDeps(c.visible)), () => {
      hold(showColumns);
      if (filtering()) hold(reload); // only visible columns are searched
    });
    const widths = () => Object.fromEntries(el.columns.map((c) => [c.key, viewOf(el).widths?.[c.key]])
      .filter(([, w]) => typeof w === 'number' && w >= 20 && w <= 4000));
    const widthOf = (c) => widths()[c.key] ?? c.width;
    const sortOf = () => {
      const s = viewOf(el).sort;
      const fits = el.columns.some((c) => c.sortable && c.key === s?.key) && ['asc', 'desc'].includes(s.dir);
      return fits ? { key: s.key, dir: s.dir } : NO_SORT;
    };
    // Changed here, in another window or by the application. on_sort is not sent again.
    const showView = () => {
      el.columns.forEach((c) => {
        const col = tab.getColumn(c.key);
        const def = col.getDefinition(); // the layout only leaves columns with a width there alone
        const width = widthOf(c);
        if (def.width === width) return;
        def.width = width;
        if (width) col.setWidth(width);
      });
      if (node.offsetWidth) tab.redraw();
      const sort = sortOf();
      if (JSON.stringify(sort) === lastSort) return;
      lastSort = JSON.stringify(sort);
      if (sort.key === null) tab.clearSort();
      else tab.setSort(sort.key, sort.dir);
    };
    if (el.view) watch([core.bindingPath(el.view)], () => hold(showView));
    // Tabulator calls label/disabled when the menu opens, so texts and conditions are current.
    const menu = (items, k) => items.filter((it) => it.visible === undefined || core.cond(it.visible, ctx.state)).map((it) => (it.separator ? { separator: true } : {
      label: () => document.createTextNode(T(it.text)), // a node, so the text is never parsed as HTML
      disabled: () => it.enabled !== undefined && !core.cond(it.enabled, ctx.state),
      ...(it.items ? { menu: menu(it.items, k) } : { action: () => click(el, it, { row_key: k }) }),
    }));
    const badgeCell = (c) => (cell) => {
      const box = h('span', 'uk-badges');
      box.append(...core.badges(cell.getValue(), typeof c.badges === 'string' ? read(c.badges) : c.badges).map((b) => {
        const free = b.color.startsWith('#');
        const badge = h('span', free ? 'uk-badge' : `uk-badge uk-badge-${b.color}`, { textContent: c.edit === 'select' ? shownAs(c, cell.getValue()) : b.text });
        if (free) badge.style.setProperty('--c', b.color);
        return badge;
      }));
      return box; // a node, so a cell value is never parsed as HTML
    };
    const maps = [
      ...el.columns.flatMap((c) => [c.badges, c.options]).filter((m) => typeof m === 'string').map(core.bindingPath),
      ...el.columns.flatMap((c) => (Array.isArray(c.options) ? c.options : [])).flatMap((o) => core.textDeps(o.label, ctx.i18n)),
    ];
    // the loaded rows of a paged table stay, they only get their colours and labels again
    const recolour = () => list().forEach((row) => row.reformat());
    if (maps.length) watch(maps, () => hold(el.paged ? recolour : rebuild));

    // shortcut: a paged table loads its pages one after the other while scrolling (no jump to
    // row 80,000 without loading what is before it); replace by a windowed model if a project needs it.
    const request = (_url, _config, params) => new Promise((resolve) => {
      const sort = params.sort?.[0];
      const offset = ((params.page ?? 1) - 1) * size;
      pending = { offset, resolve };
      diagnostics.requested();
      send({ type: 'rows_request', id: el.id, offset, count: size, sort: sort && { key: sort.field, dir: sort.dir } });
    });
    if (el.paged) {
      ctx.tables[el.id] = (msg) => {
        if (msg.reset) {
          pending = null;
          hold(reload); // drop everything, ask again from the top
        } else if (pending?.offset === msg.offset) {
          const { resolve } = pending;
          pending = null;
          total = msg.total;
          resolve({ last_page: Math.max(1, Math.ceil(msg.total / size)), data: msg.rows });
        }
      };
    }

    // The table for the printer, put behind the one on the screen. Nodes only, no value becomes HTML.
    const print = () => {
      if (!ready || !node.checkVisibility()) return undefined; // hidden or in another tab
      const cols = el.columns.filter((c) => c.visible === undefined || core.cond(c.visible, ctx.state));
      const line = (tag, fill) => {
        const tr = h('tr');
        tr.append(...cols.map((c) => {
          const td = h(tag);
          td.style.textAlign = align[c.align] ?? 'left';
          td.append(fill(c));
          if (/\S{25}/.test(td.textContent)) td.className = 'uk-long'; // a path or key that must not widen the page
          return td;
        }));
        return tr;
      };
      const depth = (row) => { const up = row.getTreeParent(); return up ? depth(up) + 1 : 0; };
      const all = list();
      const thead = h('thead');
      thead.append(line('th', (c) => T(c.title)));
      const tbody = h('tbody');
      tbody.append(...all.map((row) => {
        const data = row.getData();
        const tr = line('td', (c) => {
          const v = data[c.key];
          if (c.edit === 'checkbox') return v ? '☑' : '☐';
          return c.badges ? badgeCell(c)({ getValue: () => v }) : shownAs(c, v);
        });
        if (el.tree && tr.firstChild) tr.firstChild.style.paddingInlineStart = `${depth(row) * 1.5 + 0.25}rem`;
        return tr;
      }));
      const table = h('table');
      table.append(thead, tbody);
      const box = h('div', 'uk-print');
      box.style.flex = node.style.flex;
      box.append(table);
      if (el.paged && all.length < total) {
        const n = (v) => core.format(v, 'number', ctx.region);
        box.append(h('p', '', { textContent: `${n(all.length)} / ${n(total)}` }));
      }
      node.after(box);
      return box;
    };

    // R3.56: in a repeat entry the table is as tall as its rows, without its own scrollbar.
    // shortcut: no height property, add one when a long table in an entry needs it.
    const fit = el._indexes !== undefined;
    if (fit) node.classList.add('uk-fit');
    else if (el.grow) node.classList.add('uk-fill');
    const drops = ctx.drops; // set while a repeat builds its entries; the table goes with its entry
    ctx.after.push(() => {
      tab = new Tabulator(node, {
        index: key,
        ...(fit ? {} : { height: '100%' }),
        layout: 'fitColumns',
        rowHeight,
        nestedFieldSeparator: false,
        popupContainer: node.closest('wa-dialog')?.querySelector(':scope > .uk-column') ?? false, // the page is behind the dialog
        selectableRows: false, // selection lives in the state, see rowFormatter
        columns: el.columns.map((c) => ({
          field: c.key,
          title: c.key,
          titleFormatter: () => document.createTextNode(T(c.title)), // a node, so the title is never parsed as HTML
          width: widthOf(c),
          minWidth: c.width ? 40 : 100, // R14.29: the table scrolls sideways instead; 40 is Tabulator's own
          hozAlign: align[c.align],
          headerHozAlign: align[c.align],
          headerSort: !!c.sortable,
          sorter: () => 0, // the application sorts; this only keeps the arrow in the header
          ...(lines > 1 ? { vertAlign: 'middle' } : {}),
          ...(lines > 1 || c.badges || c.format || c.on_click || c.error || c.locked || ['checkbox', 'select'].includes(c.edit) ? { formatter: cellFormat(c) } : {}),
          ...(c.on_click || c.edit ? { cssClass: liveClass(c) } : {}),
          ...(c.edit === 'text' ? { cellClick: (_e, cell) => { if (locked(cell.getRow(), c)) return; select(keyOf(cell.getRow())); openCell(cell.getRow(), c); } } : {}),
        })),
        rowFormatter: mark,
        // dataSorting then sends on_sort once, so the application sorts its rows
        ...(sortOf().key === null ? {} : { initialSort: [{ column: sortOf().key, dir: sortOf().dir }] }),
        ...(el.context_menu
          ? { rowContextMenu: (_e, row) => { select(keyOf(row)); return menu(el.context_menu, keyOf(row)); } }
          : {}),
        ...(el.paged
          ? { ajaxURL: 'rows', ajaxRequestFunc: request, progressiveLoad: 'scroll', paginationSize: size, sortMode: 'remote' }
          : { data: rows() }),
        ...(el.tree
          ? { dataTree: true, dataTreeChildField: 'children', dataTreeStartExpanded: (row) => filtering() || open.has(keyOf(row)) }
          : {}),
      });
      // not while filtering: afterwards the tree is as it was before
      tab.on('dataTreeRowExpanded', (row) => filtering() || open.add(keyOf(row)));
      tab.on('dataTreeRowCollapsed', (row) => filtering() || open.delete(keyOf(row)));
      tab.on('tableBuilt', () => {
        ready = true;
        // a grid may only hold row groups, and Tabulator's focusable scroll box is none
        node.querySelector('.tabulator-tableholder').setAttribute('role', 'rowgroup');
        node.querySelector('.tabulator-table').setAttribute('role', 'presentation');
        showColumns();
        if (el.rows) rebuild();
        el.columns.filter((c) => c.sortable).forEach((c) => { tab.getColumn(c.key).getElement().tabIndex = 0; });
      });
      let menuGone;
      tab.on('menuOpened', () => { menuGone = menuKeys(tab, node); });
      tab.on('menuClosed', () => menuGone?.());
      // cells with a function of their own neither select nor count as a double click
      tab.on('rowClick', (e, row) => e.target.closest('.uk-live') || select(keyOf(row)));
      tab.on('rowDblClick', (e, row) => e.target.closest('.uk-live') || event(el, el.on_activate, { row_key: keyOf(row) }));
      tab.on('scrollVertical', () => editing?.scrolled());
      tab.on('dataSorting', (sorters) => {
        const s = sorters[0];
        const sort = s ? { key: s.field, dir: s.dir } : NO_SORT;
        if (JSON.stringify(sort) === lastSort) return;
        lastSort = JSON.stringify(sort);
        remember(el, { sort: s ? sort : undefined });
        event(el, el.on_sort, sort);
      });
      tab.on('columnResized', (col) => remember(el, { widths: { ...widths(), [col.getField()]: Math.round(col.getWidth()) } }));
      // A table in a hidden tab has no size when it is built.
      const redraw = () => { if (node.offsetWidth) tab.redraw(); };
      const resized = new ResizeObserver(() => hold(redraw));
      resized.observe(node);
      let done = false;
      const { prints } = ctx;
      prints.add(print);
      const off = () => { if (!done) { done = true; ready = false; editing = null; prints.delete(print); resized.disconnect(); tab.destroy(); } };
      ctx.cleanup.push(off);
      drops?.push(off);
    });

    // What a screen reader reads of a row: the values of the visible columns, a set checkbox by its title.
    const spoken = (row) => el.columns.filter((c) => c.visible === undefined || core.cond(c.visible, ctx.state)).map((c) => {
      const v = row.getData()[c.key];
      if (c.edit === 'checkbox') return v ? T(c.title) : '';
      return c.badges && c.edit !== 'select' ? core.badges(v, {}).map((b) => b.text).join(' ') : shownAs(c, v);
    }).filter(Boolean).concat(el.columns.map((c) => errorOf(row.getData(), c)).filter(Boolean)).join(', ');

    // Arrow and page keys move the selection; also from an input with navigates (ctx.navs).
    const move = (key) => {
      const page = Math.max(1, Math.floor(node.clientHeight / rowHeight) - 2); // minus header
      const step = { ArrowDown: 1, ArrowUp: -1, PageDown: page, PageUp: -page }[key];
      if (!step || !ready) return false;
      const all = list();
      const next = all[Math.max(0, Math.min(all.length - 1, all.findIndex((r) => keyOf(r) === selected) + step))];
      if (next) {
        if (keyOf(next) !== selected) say(node, spoken(next));
        select(keyOf(next));
        tab.scrollToRow(next, 'nearest', false).catch(() => {});
      }
      return true;
    };
    if (el.id) ctx.navs[el.id] = move;
    const openMenu = async (row) => {
      await tab.scrollToRow(row, 'nearest', false).catch(() => {});
      row.getElement().dispatchEvent(new MouseEvent('contextmenu', {
        bubbles: true, cancelable: true, clientX: node.getBoundingClientRect().left + 24, clientY: row.getElement().getBoundingClientRect().bottom,
      }));
    };
    node.addEventListener('keydown', (e) => {
      if (!ready || e.target.closest('.uk-live')) return; // the key belongs to the cell
      const head = e.target.closest('.tabulator-col');
      if (head) { // a sortable header
        if (e.key !== 'Enter' && e.key !== ' ') return;
        e.preventDefault();
        head.click();
        return;
      }
      if (el.context_menu && (e.key === 'ContextMenu' || (e.key === 'F10' && e.shiftKey))) {
        e.preventDefault(); // not the browser's own menu
        const row = rowOf(selected);
        if (row) openMenu(row);
        return;
      }
      if (el.tree && ['ArrowRight', 'ArrowLeft'].includes(e.key)) {
        const row = rowOf(selected);
        const expand = e.key === 'ArrowRight';
        if (!row?.getTreeChildren().length) return;
        e.preventDefault();
        if (row.isTreeExpanded() === expand) return;
        if (expand) row.treeExpand();
        else row.treeCollapse();
        say(node, expand ? MSG.expanded : MSG.collapsed);
        return;
      }
      if (e.key === 'F2') {
        const row = rowOf(selected);
        const c = row && editable(row)[0];
        if (c) tab.scrollToRow(row, 'nearest', false).then(() => enter(row, c)).catch(() => {});
        return;
      }
      if (e.key === 'Enter' && selected !== null) return event(el, el.on_activate, { row_key: selected });
      if (move(e.key)) e.preventDefault();
    });
    return node;
  },

  tree(el) {
    const tree = h('wa-tree', '', { selection: 'single' });
    if (el.label) bindText(el.label, (v) => tree.setAttribute('aria-label', v));
    const ids = new Map(); // node ids may be numbers; the DOM only keeps strings
    const open = new Set();
    let first = true;
    const idOf = (item) => ids.get(item?.dataset.node);
    const mark = () => {
      if (!el.selected) return;
      for (const item of tree.querySelectorAll('wa-tree-item')) item.selected = idOf(item) === read(el.selected);
    };
    const item = (n) => {
      const node = h('wa-tree-item');
      node.dataset.node = String(n.id);
      ids.set(String(n.id), n.id);
      node.expanded = open.has(String(n.id));
      node.append(String(n.label ?? n.id), ...(n.children ?? []).map(item));
      return node;
    };
    watch([core.bindingPath(el.nodes)], () => {
      const nodes = read(el.nodes) ?? [];
      if (first) nodes.forEach((n) => open.add(String(n.id)));
      first = false;
      ids.clear();
      tree.replaceChildren(...nodes.map(item));
      mark();
    });
    if (el.selected) watch([core.bindingPath(el.selected)], mark);
    tree.addEventListener('wa-expand', (e) => open.add(e.target.dataset.node));
    tree.addEventListener('wa-collapse', (e) => open.delete(e.target.dataset.node));
    tree.addEventListener('wa-selection-change', (e) => {
      const picked = e.detail.selection[0];
      if (!picked) return;
      if (!el.selected || change(el.selected, idOf(picked))) event(el, el.on_select, { node_id: idOf(picked) });
    });
    const activate = (target) => {
      const picked = target?.closest?.('wa-tree-item');
      if (picked) event(el, el.on_activate, { node_id: idOf(picked) });
    };
    tree.addEventListener('dblclick', (e) => activate(e.target));
    tree.addEventListener('keydown', (e) => e.key === 'Enter' && activate(e.target));
    return tree;
  },

  menu(el, scope) {
    const bar = h('div', 'uk-menu');
    const entries = new WeakMap();
    // hidden or inside a hidden entry: its shortcut does nothing
    const off = (node) => node.disabled || node.closest('[hidden]');
    const conds = (it, node, shown = node) => {
      if (it.enabled !== undefined) watch(core.condDeps(it.enabled), () => { node.disabled = !core.cond(it.enabled, ctx.state); });
      if (it.visible !== undefined) watch(core.condDeps(it.visible), () => { shown.hidden = !core.cond(it.visible, ctx.state); });
    };
    const entry = (it) => {
      if (it.separator) return h('wa-divider');
      const node = h('wa-dropdown-item');
      const label = document.createTextNode('');
      node.append(label);
      bindText(it.text, (v) => { label.data = v; });
      conds(it, node);
      if (it.checked !== undefined) {
        node.type = 'checkbox';
        const show = () => { node.checked = core.cond(it.checked, ctx.state); };
        watch(core.condDeps(it.checked), show);
        node.addEventListener('click', () => setTimeout(show)); // the item ticks itself; the state decides
      }
      if (it.items) node.append(...it.items.map((sub) => Object.assign(entry(sub), { slot: 'submenu' })));
      else entries.set(node, it);
      if (it.shortcut) {
        node.append(h('span', '', { slot: 'details', textContent: keyLabel(it.shortcut) }));
        addKey(scope, it.shortcut, () => !off(node) && click(el, it));
      }
      return node;
    };
    for (const top of el.items) {
      if (top.separator) continue;
      const btn = h('wa-button', '', { appearance: 'plain', variant: 'neutral' });
      bindText(top.text, (v) => { btn.textContent = v; });
      if (!top.items) {
        conds(top, btn);
        const fire = () => !off(btn) && click(el, top);
        btn.addEventListener('click', fire);
        addKey(scope, top.shortcut, fire);
        bar.append(btn);
        continue;
      }
      const drop = h('wa-dropdown');
      conds(top, btn, drop); // hiding the whole dropdown also silences the shortcuts inside
      btn.slot = 'trigger';
      drop.append(btn, ...top.items.map(entry));
      drop.addEventListener('wa-select', (e) => click(el, entries.get(e.detail.item) ?? {}));
      bar.append(drop);
    }
    return bar;
  },

  dialog(el) {
    const dlg = h('wa-dialog');
    if (el.width) dlg.style.setProperty('--width', `${el.width}px`); // wa-dialog keeps it within the window
    if (el.height) {
      dlg.classList.add('uk-high');
      dlg.style.setProperty('--uk-height', `${el.height}px`);
    }
    bindText(el.title, (v) => { dlg.label = v; });
    const body = h('div', 'uk-column uk-gap-m');
    const scope = []; // a dialog validates its own inputs and has its own shortcuts
    scope.open = () => dlg.open;
    ctx.dialogs.push(scope);
    kids(el, body, scope);
    addKeys(el, scope);
    dlg.append(body, sayRegion());
    watch([core.bindingPath(el.open)], () => {
      dlg.open = !!read(el.open);
      if (!dlg.open) takeSecrets(scope); // closed by the application: empty secret fields
    });
    // Closed by the user (X, Escape, click outside). A close ordered by the application finds
    // the state already false and sends nothing.
    dlg.addEventListener('wa-hide', (e) => {
      if (e.target !== dlg) return;
      takeSecrets(scope);
      if (change(el.open, false)) event(el, el.on_close);
    });
    return dlg;
  },

  chart(el) {
    const node = h('div', 'uk-chart');
    const canvas = h('canvas');
    canvas.setAttribute('role', 'img');
    const table = h('table'); // the same numbers for screen readers
    const hidden = h('div', 'uk-hidden'); // around it: a table itself ignores height and would make the page scroll
    hidden.append(table);
    node.append(canvas, hidden);
    // R14.55: all numbers as the region writes them; y_labels come first
    const write = (v, as = 'number') => core.format(v, as, ctx.region);
    const xText = (r) => write(r[el.x], el.x_format ?? '');
    const shown = (v, s) => (el.y_labels?.[v] === undefined ? write(v, s.format) : T(el.y_labels[v]));
    // Nodes only, no value becomes HTML.
    const describe = () => {
      const name = el.label ? T(el.label) : el.y.map((s) => T(s.label)).join(', ');
      canvas.setAttribute('aria-label', name);
      table.setAttribute('aria-label', name);
      const line = (first, cells, tag) => {
        const tr = h('tr');
        tr.append(h('th', '', { textContent: first }), ...cells.map((v) => h(tag, '', { textContent: v })));
        return tr;
      };
      table.replaceChildren(
        line('', el.y.map((s) => T(s.label)), 'th'),
        ...(read(el.data) ?? []).map((r) => line(xText(r), el.y.map((s) => shown(r[s.key], s)), 'td')),
      );
    };
    const pie = el.kind === 'pie';
    const data = () => {
      const c = ctx.colors;
      const palette = [c.primary, c.danger, c.success, c.warning];
      const list = read(el.data) ?? [];
      return {
        labels: list.map(xText),
        datasets: el.y.map((series, i) => ({
          label: T(series.label),
          data: list.map((r) => r[series.key]),
          borderColor: pie ? c.surface : palette[i % palette.length],
          backgroundColor: pie ? list.map((_, j) => palette[j % palette.length]) : palette[i % palette.length],
          stepped: !!el.stepped,
        })),
      };
    };
    const options = () => {
      const c = ctx.colors;
      const axis = { ticks: { color: c.text_muted }, grid: { color: c.border } };
      // y_labels: the axis shows exactly the named values, with their text instead of the number.
      // Without a format all ticks get as many decimal places as the longest needs; toPrecision: 0.30000000000000004.
      const near = (v) => Number(v.toPrecision(12));
      const places = (ticks) => Math.min(6, Math.max(...ticks.map((t) => (String(near(t.value)).split('.')[1] ?? '').length)));
      const fixed = el.y[0].format?.includes(':') && el.y[0].format;
      const tick = (v, _, ticks) => write(near(v), fixed || `number:${places(ticks)}`);
      const yAxis = !el.y_labels ? { ...axis, ticks: { ...axis.ticks, callback: tick } } : {
        ...axis,
        afterBuildTicks: (scale) => { scale.ticks = Object.keys(el.y_labels).map((v) => ({ value: Number(v) })); },
        ticks: { ...axis.ticks, callback: (v) => T(el.y_labels[v] ?? '') },
      };
      const tip = ({ datasetIndex, dataset, raw }) => {
        const s = el.y[datasetIndex];
        return `${dataset.label}: ${shown(s.format || typeof raw !== 'number' ? raw : Number(raw.toFixed(3)), s)}`;
      };
      return {
        responsive: true,
        maintainAspectRatio: false,
        animation: false,
        scales: pie ? {} : { x: axis, y: yAxis },
        plugins: { legend: { labels: { color: c.text } }, tooltip: { callbacks: { label: tip } } },
      };
    };
    let chart;
    const draw = () => {
      describe();
      if (!chart) return;
      chart.options = options();
      chart.data = data();
      chart.update();
    };
    ctx.after.push(() => {
      chart = new Chart(canvas, { type: el.kind, data: data(), options: options() });
      ctx.charts.add(draw);
      ctx.cleanup.push(() => chart.destroy());
    });
    watch([core.bindingPath(el.data)], draw);
    return node;
  },

  richtext(el) {
    const node = h('div', 'uk-richtext');
    const inline = (parts) => parts.map((p) => {
      const part = p.href
        ? h('a', '', { href: p.href, target: '_blank', rel: 'noopener noreferrer' })
        : h(p.b ? 'strong' : p.i ? 'em' : p.code ? 'code' : 'span');
      part.textContent = p.t;
      return part;
    });
    bindText(el.text, (v) => {
      node.replaceChildren(...core.markdown(v).map((block) => {
        if (block.kind === 'ul') {
          const ul = h('ul');
          ul.append(...block.items.map((parts) => { const li = h('li'); li.append(...inline(parts)); return li; }));
          return ul;
        }
        const b = h(block.kind);
        b.append(...inline(block.parts));
        return b;
      }));
    });
    return node;
  },

  embed(el) {
    // No allow-same-origin: the embedded page can neither read this window nor the token.
    const frame = h('iframe', 'uk-embed', { title: MSG.embed, referrerPolicy: 'no-referrer' });
    frame.setAttribute('sandbox', 'allow-scripts allow-forms');
    frame.style.height = `${el.height ?? 300}px`;
    bindText(el.src, (v) => { frame.src = /^https?:\/\//.test(v) ? v : 'about:blank'; });
    return frame;
  },

  image(el) {
    const img = h('img', 'uk-image', { alt: '' });
    if (el.width) img.style.width = `${el.width}px`;
    if (el.height) img.style.height = `${el.height}px`;
    img.style.objectFit = el.fit ?? 'contain';
    if (el.alt) bindText(el.alt, (v) => { img.alt = v; });
    // only pictures carried in the data: no request to another server
    bindText(el.src, (v) => (DATA_IMAGE.test(v) ? (img.src = v) : img.removeAttribute('src')));
    return img;
  },
};

function toggle(el, tag) {
  const ctl = h(tag);
  bindText(el.label, (v) => { ctl.textContent = v; });
  watch([core.bindingPath(el.value)], () => { ctl.checked = !!read(el.value); });
  ctl.addEventListener('change', () => {
    if (change(el.value, ctl.checked)) event(el, el.on_change, { value: ctl.checked });
  });
  return ctl;
}

connect();
