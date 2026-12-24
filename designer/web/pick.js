// Runs inside the preview, only there: designer/app.py adds it to the page of its preview.
// "Edit": a click selects the element for the designer page around it, and nothing reaches the
// controls. "Try": the preview works like the real application.
const DESIGNER = '__DESIGNER_ORIGIN__';
const app = document.getElementById('app');
let edit = false;
let picked = -1;

const style = document.createElement('style');
style.textContent = `
  .uk-pick [data-pick] { outline: 2px solid #0b7ad6 !important; outline-offset: -2px; }
  .uk-pick wa-dialog[data-pick]::part(dialog) { outline: 2px solid #0b7ad6; } /* the host itself has no box */
  .uk-pick [data-hover]:not([data-pick]) { outline: 1px dashed #0b7ad6 !important; outline-offset: -1px; }
  .uk-pick :is(.uk-row, .uk-column, .uk-grid, .uk-toolbar, .uk-statusbar):empty {
    min-height: 32px; min-width: 48px; outline: 1px dashed #808080; outline-offset: -1px; }
  #uk-drop { position: fixed; inset: auto; margin: 0; padding: 0; border: 0; background: #d6006c; pointer-events: none; }
  #uk-drop.frame { background: none; border: 3px dashed #d6006c; }
  /* these swallow clicks: the element around them gets the event, hit() finds the right one */
  .uk-pick :is([disabled], [inert], iframe) { pointer-events: none !important; }`;
document.head.append(style);

const nodes = (from = app) => [...from.querySelectorAll('*')].filter((n) => n.ukNo !== undefined);
const mark = (name, list) => {
  document.querySelectorAll(`[${name}]`).forEach((n) => !list.includes(n) && n.removeAttribute(name));
  list.forEach((n) => n.setAttribute(name, ''));
};

const send = (uikit, data = {}) => parent.postMessage({ uikit, ...data }, DESIGNER);
const contains = (r, x, y) => x >= r.left && x <= r.right && y >= r.top && y <= r.bottom;

// The innermost element at a point; path holds the nodes there, from the inside out.
function innermost(path, x, y) {
  const base = path.find((n) => n.ukNo !== undefined) ?? nodes()[0];
  return base && (nodes(base).findLast((n) => [...n.getClientRects()].some((r) => contains(r, x, y))) ?? base);
}
function hit(e) {
  const path = e.composedPath();
  const [top] = path;
  // a click beside an open dialog: back to the window
  if (top.localName === 'dialog' && !contains(top.getBoundingClientRect(), e.clientX, e.clientY)) return nodes()[0];
  return innermost(path, e.clientX, e.clientY);
}

// ---- dragging: the designer page decides where the element may land, this page knows the layout
const ancestors = (node) => { const list = []; for (let n = node; n; n = n.parentElement) list.push(n); return list; };
const boxed = (n) => n.getClientRects().length > 0;

// Do the neighbours of this element stand beside it (not above and below)?
function across(node) {
  if (node.localName === 'wa-tab') return true;
  const s = getComputedStyle(node.parentElement);
  return s.display.endsWith('grid') ? s.gridTemplateColumns.trim().includes(' ') : s.display.endsWith('flex') && s.flexDirection.startsWith('row');
}

let pointer = [0, 0];
function over({ x, y, id }) {
  pointer = [x, y];
  const path = ancestors(document.elementFromPoint(x, y));
  const scroller = path.find((n) => n.scrollHeight > n.clientHeight && /auto|scroll/.test(getComputedStyle(n).overflowY));
  if (scroller) {
    const r = scroller.getBoundingClientRect();
    scroller.scrollTop += y < Math.max(0, r.top) + 20 ? -10 : y > Math.min(innerHeight, r.bottom) - 20 ? 10 : 0;
  }
  const node = innermost(path, x, y);
  if (!node) return;
  const r = node.getBoundingClientRect();
  const [at, size] = across(node) ? [x - r.left, r.width] : [y - r.top, r.height];
  const next = nodes(node).find((n) => {
    if (n.localName === 'wa-tab-panel' || !boxed(n) || ancestors(n.parentElement).find((p) => p.ukNo !== undefined) !== node) return false;
    const b = n.getBoundingClientRect();
    return across(n) ? b.bottom > y && (b.top > y || (b.left + b.right) / 2 > x) : (b.top + b.bottom) / 2 > y;
  });
  send('over', {
    id, no: node.ukNo, next: next?.ukNo ?? -1, before: at < size / 2,
    edge: node.localName !== 'wa-tab' && Math.min(at, size - at) < Math.min(10, size / 4),
  });
}

// The mark: a line before the element `next` or behind `prev`, or a frame around the empty container.
const sign = document.createElement('div');
sign.popover = 'manual'; // in front of open dialogs too
sign.id = 'uk-drop';
document.body.append(sign);
function line({ no, next, prev }) {
  const near = (number, skip) => { // inside a repeat there are several: the one at the pointer
    const away = (n) => {
      const r = n.getBoundingClientRect();
      return Math.hypot(Math.max(r.left - pointer[0], 0, pointer[0] - r.right), Math.max(r.top - pointer[1], 0, pointer[1] - r.bottom));
    };
    return nodes().filter((n) => n.ukNo === number && n.localName !== skip && boxed(n)).sort((a, b) => away(a) - away(b))[0];
  };
  const before = near(next, 'wa-tab-panel');
  const node = before ?? near(prev, 'wa-tab-panel') ?? near(no, 'wa-tab') ?? near(no);
  if (!node) return void (sign.matches(':popover-open') && sign.hidePopover());
  const r = node.getBoundingClientRect();
  let [left, top, width, height] = [r.left, r.top, r.width, r.height];
  const frame = node.ukNo === no;
  if (!frame && across(node)) [left, width] = [(before ? left : r.right) - 2, 4];
  else if (!frame) [top, height] = [(before ? top : r.bottom) - 2, 4];
  sign.classList.toggle('frame', frame);
  Object.assign(sign.style, { left: `${Math.max(0, left)}px`, top: `${Math.max(0, top)}px`, width: `${width}px`, height: `${height}px` });
  if (!sign.matches(':popover-open')) sign.showPopover();
}

// A press on an element that then moves drags it; the designer page gets every step.
let down = null; // {x, y, no, id, on: dragging, done: released}
addEventListener('pointermove', (e) => {
  if (!edit) return;
  mark('data-hover', down?.on && !down.done ? [] : [hit(e)].filter(Boolean));
  if (!down || down.done) return;
  const at = { x: e.clientX, y: e.clientY };
  if (!e.buttons) {
    down.done = true;
    send('cancel');
  } else if (down.on) {
    send('move', at);
  } else if (Math.hypot(at.x - down.x, at.y - down.y) > 5) {
    down.on = true;
    document.documentElement.setPointerCapture(e.pointerId); // goes on outside this frame
    send('drag', { ...at, no: down.no });
  }
}, true);
addEventListener('pointercancel', () => { down = null; send('cancel'); }, true);

// Outline the selected element; its tab comes to the front, its dialog opens, others close.
function show(scroll) {
  document.documentElement.classList.toggle('uk-pick', edit);
  if (!edit) return;
  const list = nodes().filter((n) => n.ukNo === picked);
  mark('data-pick', list);
  for (const dialog of app.querySelectorAll('wa-dialog')) {
    const open = list.some((n) => dialog.contains(n));
    if (dialog.open !== open) dialog.open = open;
  }
  for (let n = list.at(-1); n && n !== app; n = n.parentElement) {
    const panel = { 'wa-tab-panel': n.name, 'wa-tab': n.panel }[n.localName];
    if (panel && n.parentElement.active !== panel) n.parentElement.active = panel;
  }
  if (scroll) list[0]?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
}

for (const type of ['pointerdown', 'pointerup', 'mousedown', 'mouseup', 'click', 'dblclick', 'contextmenu', 'touchstart',
  'keydown', 'keyup', 'beforeinput', 'dragstart', 'wa-tab-show', 'wa-hide', 'blur']) {
  addEventListener(type, (e) => {
    if (!edit || (type === 'blur' && e.target !== window)) return;
    e.stopImmediatePropagation();
    if (type.startsWith('wa-')) return; // caused by show(): the state of the application stays as it is
    if (type.startsWith('key') && (e.key === 'Tab' || /^F\d/.test(e.key))) return;
    e.preventDefault();
    if (type === 'keydown' && e.key === 'Escape') send('cancel');
    if (type === 'pointerdown') down = e.button ? null : { x: e.clientX, y: e.clientY, no: hit(e)?.ukNo };
    if (type === 'pointerup' && down) {
      down.done = true;
      if (down.on) send('up', { x: e.clientX, y: e.clientY });
    }
    if (type !== 'click' || down?.on) return; // the click that ends a drag means nothing
    const node = hit(e);
    if (node) send('pick', { no: node.ukNo });
  }, { capture: true, passive: false });
}
document.documentElement.addEventListener('pointerleave', () => mark('data-hover', []));

addEventListener('message', (e) => {
  if (e.source !== parent || e.origin !== DESIGNER) return;
  if (e.data?.uikit === 'over' && edit) over(e.data);
  if (e.data?.uikit === 'line') line(e.data);
  if (e.data?.uikit !== 'edit') return;
  // tabs and dialogs shown here may differ from the state: start again from the state
  if (edit && !e.data.on) return location.reload();
  edit = e.data.on === true;
  picked = e.data.no;
  show(true);
});
new MutationObserver(() => show(false)).observe(app, { childList: true, subtree: true });
send('ready');
