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
  /* these swallow clicks: the element around them gets the event, hit() finds the right one */
  .uk-pick :is([disabled], [inert], iframe) { pointer-events: none !important; }`;
document.head.append(style);

const nodes = (from = app) => [...from.querySelectorAll('*')].filter((n) => n.ukNo !== undefined);
const mark = (name, list) => {
  document.querySelectorAll(`[${name}]`).forEach((n) => !list.includes(n) && n.removeAttribute(name));
  list.forEach((n) => n.setAttribute(name, ''));
};

function hit(e) {
  const path = e.composedPath();
  const [top] = path;
  if (top.localName === 'dialog') { // a click beside an open dialog: back to the window
    const box = top.getBoundingClientRect();
    if (e.clientX < box.left || e.clientX > box.right || e.clientY < box.top || e.clientY > box.bottom) return nodes()[0];
  }
  const base = path.find((n) => n.ukNo !== undefined) ?? nodes()[0];
  return base && (nodes(base).findLast((n) => [...n.getClientRects()].some((r) =>
    e.clientX >= r.left && e.clientX <= r.right && e.clientY >= r.top && e.clientY <= r.bottom)) ?? base);
}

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
    if (type !== 'click') return;
    const node = hit(e);
    if (node) parent.postMessage({ uikit: 'pick', no: node.ukNo }, DESIGNER);
  }, { capture: true, passive: false });
}
addEventListener('pointermove', (e) => { if (edit) mark('data-hover', [hit(e)].filter(Boolean)); }, true);
document.documentElement.addEventListener('pointerleave', () => mark('data-hover', []));

addEventListener('message', (e) => {
  if (e.source !== parent || e.origin !== DESIGNER || e.data?.uikit !== 'edit') return;
  // tabs and dialogs shown here may differ from the state: start again from the state
  if (edit && !e.data.on) return location.reload();
  edit = e.data.on === true;
  picked = e.data.no;
  show(true);
});
new MutationObserver(() => show(false)).observe(app, { childList: true, subtree: true });
parent.postMessage({ uikit: 'ready' }, DESIGNER);
