// uikit designer: palette, element tree, live web preview and properties around one JSON text.
// The text is the only source; every change goes through build.js and touches only its place.
// The server (designer/app.py) checks every draft and shows it in the preview.
import { add, aim, drop, duplicate, elements, erase, PALETTE, shift } from './build.js';
import { difference, get } from './edit.js';
import { locate, split } from './locate.js';
import { createPanel, h } from './panel.js';
import { startPage } from './start.js';

const $ = (id) => document.getElementById(id);
const status = (text, error = false) => {
  $('status').textContent = text;
  $('status').classList.toggle('error', error);
};

// The access token arrives in the address and leaves it at once (same as the web renderer).
const fromHash = /(?:^#|&)token=([^&]+)/.exec(location.hash);
if (fromHash) {
  sessionStorage.setItem('uikit_designer_token', fromHash[1]);
  history.replaceState(null, '', location.pathname);
}
const token = sessionStorage.getItem('uikit_designer_token') ?? '';

async function api(path, body) {
  const response = await fetch(path, {
    method: body ? 'POST' : 'GET',
    headers: { 'X-Uikit-Token': token, 'Content-Type': 'application/json' },
    body: body && JSON.stringify(body),
  });
  const data = await response.json();
  if (!response.ok) throw Object.assign(new Error(data.error ?? response.statusText), { status: response.status });
  return data;
}

const FILES = ['template', 'state'];
const ROOT = ['root'];
const same = (a, b) => a.join() === b.join();
const pathText = (path) => path.reduce((t, k) => (typeof k === 'number' ? `${t}[${k}]` : `${t}.${k}`));

async function main() {
  const start = location.search === '?start' ? {} : await api('/api/doc');
  if (!start.name) return startPage($('start'), api, status);
  window.require.config({ paths: { vs: 'vendor/monaco/vs' } });
  const monaco = await new Promise((resolve, reject) => {
    window.require(['vs/editor/editor.main'], (m) => resolve(globalThis.monaco ?? m), reject);
  });
  const jsonDefaults = (monaco.json ?? monaco.languages.json).jsonDefaults;

  document.title = `${start.name} – uikit designer`;
  $('name').textContent = start.name;
  $('files').hidden = !start.folder;
  $('files').addEventListener('click', () => location.assign('/?start')); // beforeunload asks about changes
  $('tab-state').textContent = `Test data (${start.state_name})`;
  $('mode').value = start.mode;
  $('region').replaceChildren(new Option('Default', ''), ...start.regions.map((r) => new Option(r, r)));
  $('region').value = start.region;

  // ---- the text -------------------------------------------------------------------------
  const uri = (name) => monaco.Uri.parse(`${location.origin}/doc/${encodeURIComponent(name)}`);
  const models = {
    template: monaco.editor.createModel(start.template, 'json', uri(start.name)),
    state: monaco.editor.createModel(start.state, 'json', uri(`state-${start.state_name}`)),
  };
  const dark = matchMedia('(prefers-color-scheme: dark)');
  const editor = monaco.editor.create($('editor'), {
    model: models.template,
    theme: dark.matches ? 'vs-dark' : 'vs',
    automaticLayout: true,
    minimap: { enabled: false },
    tabSize: 2,
    scrollBeyondLastLine: false,
  });
  dark.addEventListener('change', () => monaco.editor.setTheme(dark.matches ? 'vs-dark' : 'vs'));

  // Schema help: the schema is registered under the address the template's "$schema" points
  // to, so that the editor uses it without fetching anything.
  let schemaUri;
  function registerSchema() {
    let ref;
    try { ref = JSON.parse(models.template.getValue()).$schema; } catch { /* draft is not JSON right now */ }
    let target = `${location.origin}/template.schema.json`;
    try { if (typeof ref === 'string') target = new URL(ref, models.template.uri.toString()).href; } catch { /* odd $schema */ }
    if (target === schemaUri) return;
    schemaUri = target;
    jsonDefaults.setDiagnosticsOptions({
      validate: true,
      enableSchemaRequest: true,
      schemas: [{ uri: target, fileMatch: [models.template.uri.toString()], schema: start.schema }],
    });
  }

  const textShown = () => !$('text').hidden;
  function showText(on) {
    $('text').hidden = !on;
    $('text').nextElementSibling.hidden = !on;
    $('toggle').setAttribute('aria-pressed', String(on));
    if (on) reveal();
  }
  $('toggle').addEventListener('click', () => showText(!textShown()));

  function show(file) {
    editor.setModel(models[file]);
    for (const name of FILES) $(`tab-${name}`).setAttribute('aria-selected', String(name === file));
  }
  for (const file of FILES) $(`tab-${file}`).addEventListener('click', () => { show(file); editor.focus(); });

  // Open the text at a place of a file and put the cursor there.
  function goTo(file, path) {
    if (!textShown()) showText(true);
    show(file);
    const span = path && locate(models[file].getValue(), path);
    if (span) {
      const at = models[file].getPositionAt(span[0]);
      editor.setPosition(at);
      editor.revealLineInCenter(at.lineNumber);
    }
    editor.focus();
  }

  // ---- document, selection, undo ----------------------------------------------------------
  const texts = () => ({ template: models.template.getValue(), state: models.state.getValue() });
  let doc = null; // the parsed template; null while one of the texts is broken
  let selected = ROOT;
  let saved = texts();
  let fresh = start.new; // not on disk yet: can be saved without a change
  let current = { ...saved, selected };
  const past = [];
  const future = [];
  let writing = false;
  let typedAt = 0;
  let timer;

  function read() {
    try {
      const { template, state } = texts();
      const parsed = JSON.parse(template);
      const data = state.trim() ? JSON.parse(state) : {};
      doc = parsed?.root?.type && data && typeof data === 'object' && !Array.isArray(data) ? parsed : null;
    } catch {
      doc = null;
    }
    while (doc && selected.length > 1 && !get(doc, selected)?.type) selected = selected.slice(0, -2);
  }
  const dirty = () => FILES.some((f) => models[f].getValue() !== saved[f]);
  const buttons = () => {
    $('save').disabled = !dirty() && !fresh;
    $('undo').disabled = !past.length;
    $('redo').disabled = !future.length;
  };
  const remember = () => {
    past.push(current);
    if (past.length > 200) past.shift();
    future.length = 0;
  };

  let note = ''; // what a change did besides, e.g. to bindings; stands in front of the next result
  function write(next) {
    writing = true;
    for (const file of FILES) {
      const model = models[file];
      const { start: from, end, text } = difference(model.getValue(), next[file]);
      if (from === end && !text) continue;
      const [a, b] = [model.getPositionAt(from), model.getPositionAt(end)];
      model.applyEdits([{ range: new monaco.Range(a.lineNumber, a.column, b.lineNumber, b.column), text }]);
    }
    writing = false;
    typedAt = 0;
    selected = next.selected;
    note = next.note ? `${next.note}. ` : '';
    read();
    current = { ...texts(), selected };
    expand();
    buttons();
    render();
    draft();
  }

  // Apply a change of build.js; the reason why something is not possible goes to the status line.
  function run(operation) {
    if (!doc) {
      status('First correct the text: the template or the test data is not valid.', true);
      showText(true);
      return false;
    }
    let next;
    try {
      next = operation(texts());
    } catch (e) {
      status(e.message, true);
      refused = true;
      return false;
    }
    if (FILES.every((f) => next[f] === models[f].getValue())) return true;
    remember();
    write({ ...next, selected: next.select ?? selected });
    return true;
  }

  function step(from, to) {
    if (!from.length) return;
    to.push({ ...current, selected });
    write(from.pop());
  }
  const undo = () => step(past, future);
  const redo = () => step(future, past);

  for (const model of Object.values(models)) {
    model.onDidChangeContent(() => {
      if (writing) return;
      if (Date.now() - typedAt > 1000) remember(); // one step for what is typed without a pause
      typedAt = Date.now();
      note = '';
      read();
      current = { ...texts(), selected };
      buttons();
      render();
      clearTimeout(timer);
      timer = setTimeout(draft, 400);
    });
  }

  function select(path, focus = false) {
    selected = path;
    current = { ...current, selected };
    expand();
    render(focus);
    mark();
    reveal();
  }

  function reveal() {
    if (!textShown() || editor.getModel() !== models.template || editor.hasTextFocus()) return;
    const span = locate(models.template.getValue(), pathText(selected));
    if (!span) return;
    const at = models.template.getPositionAt(span[0]);
    editor.setPosition(at);
    editor.revealLineInCenterIfOutsideViewport(at.lineNumber);
  }

  // ---- tree -------------------------------------------------------------------------------
  // shortcut: folded elements are remembered by path, so a move above them unfolds others;
  // keep them by identity if anyone minds
  const folded = new Set();
  const webOnly = (type) => start.schema.$defs[`el_${type}`]?.['x-target'] === 'web';
  function expand() {
    for (let up = selected.slice(0, -2); up.length; up = up.slice(0, -2)) folded.delete(up.join());
  }
  const caption = (el) => {
    const text = ['title', 'label', 'text', 'items', 'rows', 'nodes', 'value', 'id'].map((k) => el[k]).find((v) => typeof v === 'string' && v);
    return text && text.length > 40 ? `${text.slice(0, 40)}…` : text ?? '';
  };

  let rows = []; // the paths shown in the tree, in order
  function renderTree(focus) {
    const tree = $('tree');
    tree.classList.toggle('stale', !doc);
    if (!doc) return;
    const hadFocus = focus || tree.contains(document.activeElement);
    rows = elements(doc).map(({ path }) => path)
      .filter((p) => !p.some((k, i) => k === 'children' && folded.has(p.slice(0, i).join())));
    let active;
    tree.replaceChildren(...rows.map((path) => {
      const el = get(doc, path) ?? {};
      const on = same(path, selected);
      const text = caption(el);
      const node = h('li', {
        role: 'treeitem', tabIndex: on ? 0 : -1, 'aria-level': (path.length + 1) / 2, 'aria-selected': on,
        'aria-setsize': path.length > 1 ? get(doc, path.slice(0, -1)).length : 1, 'aria-posinset': path.length > 1 ? path.at(-1) + 1 : 1,
        ...(el.children?.length ? { 'aria-expanded': !folded.has(path.join()) } : {}),
      }, String(el.type), text ? h('small', {}, ` ${text}`) : null, webOnly(el.type) ? h('small', { title: 'The native program refuses it' }, ' (web only)') : null);
      node.style.setProperty('--level', (path.length - 1) / 2);
      if (on) active = node;
      return node;
    }));
    active?.scrollIntoView({ block: 'nearest' });
    if (hadFocus) active?.focus();
  }

  function fold(path, on) {
    if (on) folded.add(path.join());
    else folded.delete(path.join());
    render();
  }
  $('tree').addEventListener('click', (e) => {
    const node = e.target.closest('li');
    const path = node && rows[[...$('tree').children].indexOf(node)];
    if (!path || !doc) return;
    const arrow = e.detail && e.clientX - node.getBoundingClientRect().left < 8 + (path.length - 1) * 7 + 14;
    if (arrow && node.hasAttribute('aria-expanded')) {
      const on = !folded.has(path.join());
      if (on && selected.length > path.length && same(selected.slice(0, path.length), path)) selected = path;
      fold(path, on);
      mark();
    } else {
      select(path, true);
    }
  });

  const STEPS = { ArrowUp: 'up', ArrowDown: 'down', ArrowLeft: 'out', ArrowRight: 'in' };
  const move = (to) => run((t) => shift(t, selected, to, start.rules));
  const copy = () => run((t) => duplicate(t, selected));
  const remove = () => run((t) => erase(t, selected));
  $('tree').addEventListener('keydown', (e) => {
    if (!doc) return;
    const at = rows.findIndex((p) => same(p, selected));
    const el = get(doc, selected);
    const open = el?.children?.length && !folded.has(selected.join());
    const action = e.altKey && !e.ctrlKey && !e.shiftKey ? STEPS[e.key] && (() => move(STEPS[e.key]))
      : (e.ctrlKey || e.metaKey) && !e.altKey ? e.key === 'd' && copy
        : {
          Delete: remove,
          ArrowUp: () => rows[at - 1] && select(rows[at - 1], true),
          ArrowDown: () => rows[at + 1] && select(rows[at + 1], true),
          Home: () => select(rows[0], true),
          End: () => select(rows.at(-1), true),
          ArrowLeft: () => (open ? fold(selected, true) : selected.length > 1 && select(selected.slice(0, -2), true)),
          ArrowRight: () => (open ? select(rows[at + 1], true) : el?.children?.length && fold(selected, false)),
        }[e.key];
    if (!action) return;
    e.preventDefault();
    action();
  });
  for (const button of document.querySelectorAll('[data-step]')) button.addEventListener('click', () => move(button.dataset.step));
  $('copy').addEventListener('click', copy);
  $('delete').addEventListener('click', remove);

  $('palette').append(...Object.entries(PALETTE).flatMap(([group, types]) => [
    h('h2', {}, group),
    h('div', { role: 'group', 'aria-label': `Insert: ${group}` }, ...types.map((type) => h('button', {
      type: 'button',
      title: `Insert: ${start.schema.$defs[`el_${type}`]?.description ?? type}`,
      onclick: () => run((t) => add(t, type, selected, start.rules)),
    }, type))),
  ]));

  // ---- tree and properties are drawn after the event that changed them: a field that loses the
  // focus must not take the button away under the mouse, nor the field the focus goes to
  const panel = createPanel($('panel'), start.schema, run, (path) => goTo('template', pathText(path)));
  let held = false;
  let waiting = false;
  let wantFocus = false;
  function render(focus = false) {
    wantFocus ||= focus;
    if (waiting) return;
    waiting = true;
    if (!held) setTimeout(paint, 0);
  }
  function paint() {
    if (held || !waiting) return;
    waiting = false;
    renderTree(wantFocus);
    wantFocus = false;
    if (doc) panel(doc, selected);
    $('panel').inert = !doc;
  }
  addEventListener('pointerdown', () => { held = true; }, true);
  for (const type of ['pointerup', 'pointercancel', 'blur']) {
    addEventListener(type, (e) => {
      if (type === 'blur' && e.target !== window) return; // a field, not the window
      held = false;
      setTimeout(paint, 0);
    }, true);
  }

  // ---- preview: selection and Edit/Try ------------------------------------------------------
  const preview = $('preview');
  const origin = new URL(start.preview).origin;
  let editing = true;
  let shown = null; // the document the preview shows
  function mark() {
    const no = shown ? elements(shown).findIndex(({ el, path }) => same(path, selected) && el.type === get(doc, path)?.type) : -1;
    preview.contentWindow.postMessage({ uikit: 'edit', on: editing, no }, origin);
  }
  addEventListener('message', (e) => {
    if (e.source !== preview.contentWindow || e.origin !== origin) return;
    if (e.data?.uikit === 'ready') mark();
    dragMessage(e.data ?? {});
    if (e.data?.uikit !== 'pick' ||!editing || !shown || !doc) return;
    const hit = elements(shown)[e.data.no];
    if (hit && get(doc, hit.path)?.type === hit.el.type) select(hit.path, true);
    else status('The preview shows an older draft: select the element in the list.', true);
  });
  function setEditing(on) {
    editing = on;
    $('edit').setAttribute('aria-pressed', String(on));
    $('try').setAttribute('aria-pressed', String(!on));
    mark();
  }
  $('edit').addEventListener('click', () => setEditing(true));
  $('try').addEventListener('click', () => setEditing(false));

  // ---- dragging: from the palette, the tree or the preview into the tree or the preview -----
  // Pointer events instead of the browser's drag and drop: that one ends at the frame's border.
  // For the preview the pointer's position goes to pick.js, which answers what is there.
  let press = null; // pressed on something that can be dragged, not moved yet
  let drag = null; // {source, x, y, spot: where it would land, frame: over the preview, last: released}
  let asked = 0;
  let dragged = false; // the click that ends a drag means nothing

  // Does the preview show the same elements as the text? Their properties may be newer already.
  const outline = (d) => elements(d).map(({ el, path }) => `${path.join()} ${el.type}`).join('\n');
  const upToDate = () => shown === doc || Boolean(shown && doc && outline(shown) === outline(doc));

  function begin(source, x, y) {
    const field = document.activeElement;
    if ($('panel').contains(field)) field.blur(); // what is typed there counts first
    if (!doc) return void run();
    drag = { source, x, y, spot: null, timer: setInterval(track, 40) }; // the timer also scrolls at the edges
    dragged = true;
    held = true;
    track();
  }
  function end() {
    if (!drag) return;
    clearInterval(drag.timer);
    drag = null;
    held = false;
    document.body.classList.remove('dragging');
    showSpot(null);
    render();
  }
  function track() {
    const { x, y } = drag;
    const over = (node) => {
      const r = node.getBoundingClientRect();
      return x >= r.left && x < r.right && y >= r.top && y < r.bottom && r;
    };
    const tree = $('tree');
    const frame = over(preview);
    const list = over(tree);
    drag.frame = Boolean(frame);
    if (frame) {
      if (editing && upToDate()) {
        preview.contentWindow.postMessage({ uikit: 'over', x: x - frame.left, y: y - frame.top, id: ++asked }, origin);
        return; // goes on in dragMessage()
      }
      aimAt(null, {}, editing ? 'The preview shows an older draft: use the list.' : 'Choose "Edit" to drop into the preview.');
    } else if (list) {
      tree.scrollTop += y < list.top + 20 ? -10 : y > list.bottom - 20 ? 10 : 0;
      const at = [...tree.children].findIndex((n) => y < n.getBoundingClientRect().bottom);
      const r = tree.children[at]?.getBoundingClientRect();
      const part = r && (y - r.top) / r.height;
      const first = part > 0.75 && tree.children[at].getAttribute('aria-expanded') === 'true'; // between it and its first child
      aimAt(rows[at] ?? ROOT, first ? { next: 0 } : { before: part < 0.5, edge: part < 0.25 || part > 0.75 });
    } else {
      aimAt(null, {}, 'Drop it in the list or the preview, Esc cancels.');
    }
    if (drag.last) finish();
  }
  function aimAt(path, want, reason = '') {
    let spot = null;
    try {
      spot = path && aim(doc, drag.source, path, want, start.rules);
    } catch (e) {
      reason = e.message;
    }
    drag.spot = spot;
    const text = reason || (spot ? 'Drop it here, Esc cancels.' : 'It stays where it is.');
    if ($('status').textContent !== text) status(text, Boolean(path && reason));
    showSpot(spot);
  }
  // The mark: a line before or after a neighbour, or a frame around an empty (or folded) container.
  function showSpot(spot) {
    for (const node of $('tree').querySelectorAll('[data-drop]')) node.removeAttribute('data-drop');
    const count = spot ? get(doc, spot.at).children?.length ?? 0 : 0;
    const child = (i) => (i >= 0 && i < count ? [...spot.at, 'children', i] : null);
    const [next, prev] = spot ? [child(spot.index), child(spot.index - 1)] : [];
    const all = spot ? elements(doc) : [];
    const no = (path) => (path ? all.findIndex((e) => same(e.path, path)) : -1);
    preview.contentWindow.postMessage({ uikit: 'line', no: no(spot?.at), next: no(next), prev: no(prev) }, origin);
    if (!spot) return;
    const row = (path) => (path ? rows.findIndex((p) => same(p, path)) : -1);
    const [at, kind] = row(next) >= 0 ? [row(next), 'before']
      : row(prev) >= 0 ? [rows.findLastIndex((p) => same(p.slice(0, prev.length), prev)), 'after'] : [row(spot.at), 'inside'];
    const node = $('tree').children[at];
    node?.setAttribute('data-drop', kind);
    node?.style.setProperty('--drop', (spot.at.length + 1) / 2);
  }
  function finish() {
    const { source, spot } = drag;
    end();
    if (spot && run((t) => drop(t, source, spot))) render(true);
    else if (!$('status').classList.contains('error')) status('Nothing changed.');
  }
  function release(x, y) {
    clearInterval(drag.timer);
    Object.assign(drag, { x, y, last: true });
    track();
  }
  function cancel() {
    if (drag) status('Nothing changed.');
    end();
  }

  addEventListener('pointerdown', (e) => {
    end();
    dragged = false;
    press = null;
    if (e.button || e.pointerType === 'touch') return; // a finger scrolls the list; the buttons do the same
    const button = e.target.closest('#palette button');
    const path = rows[[...$('tree').children].indexOf(e.target.closest('#tree li'))];
    if (button || path) press = { source: button ? { type: button.textContent } : { path }, x: e.clientX, y: e.clientY, node: e.target };
  });
  addEventListener('pointermove', (e) => {
    if (press && Math.hypot(e.clientX - press.x, e.clientY - press.y) > 5) {
      const { source, node } = press;
      press = null;
      node.setPointerCapture(e.pointerId);
      begin(source, e.clientX, e.clientY);
      if (drag) document.body.classList.add('dragging');
    } else if (drag && !drag.last) {
      Object.assign(drag, { x: e.clientX, y: e.clientY });
    }
  });
  addEventListener('pointerup', (e) => {
    press = null;
    if (drag && !drag.last) release(e.clientX, e.clientY);
  });
  addEventListener('pointercancel', () => { press = null; cancel(); });
  addEventListener('blur', (e) => { if (e.target === window && document.activeElement !== preview) cancel(); });
  addEventListener('click', (e) => {
    if (!dragged || !e.detail) return; // detail 0: pressed with the keyboard
    dragged = false;
    e.preventDefault();
    e.stopImmediatePropagation();
  }, true);
  addEventListener('keydown', (e) => {
    if (!drag) return;
    e.preventDefault();
    e.stopImmediatePropagation();
    if (e.key === 'Escape') cancel();
  }, true);

  function dragMessage({ uikit, no, x, y, id, before, edge, next }) {
    const at = preview.getBoundingClientRect();
    if (uikit === 'drag') {
      if (!editing || !doc || !upToDate()) status('The preview shows an older draft: use the list.', true);
      else if (elements(doc)[no]) begin({ path: elements(doc)[no].path }, x + at.left, y + at.top);
    }
    if (!drag) return;
    if (uikit === 'move') Object.assign(drag, { x: x + at.left, y: y + at.top });
    if (uikit === 'up' && !drag.last) release(x + at.left, y + at.top);
    if (uikit === 'cancel') cancel();
    if (uikit !== 'over' || !drag?.frame || (drag.last && id !== asked)) return;
    const list = upToDate() ? elements(doc) : [];
    const child = list[next]?.path.at(-1);
    aimAt(list[no]?.path ?? null, { before, edge, next: child });
    if (drag.last) finish();
  }
  preview.src = start.preview;

  // ---- check, save ------------------------------------------------------------------------
  const SEVERITY = { error: monaco.MarkerSeverity.Error, warning: monaco.MarkerSeverity.Warning, info: monaco.MarkerSeverity.Info };

  // The element a problem belongs to: the innermost one on its path.
  function elementAt(path) {
    const parts = split(path);
    if (!doc || parts[0] !== 'root') return null;
    let at = ROOT;
    for (let i = 1; parts[i] === 'children' && get(doc, [...at, 'children', Number(parts[i + 1])])?.type; i += 2) {
      at = [...at, 'children', Number(parts[i + 1])];
    }
    return at;
  }

  function showProblems(problems) {
    const list = $('problems');
    list.replaceChildren();
    const markers = { template: [], state: [] };
    for (const p of problems) {
      const model = models[p.file];
      const span = p.path ? locate(model.getValue(), p.path) : null;
      const at = span && model.getPositionAt(span[0]);
      if (at) {
        markers[p.file].push({
          severity: SEVERITY[p.level], message: p.message,
          startLineNumber: at.lineNumber, startColumn: at.column,
          endLineNumber: at.lineNumber, endColumn: model.getLineMaxColumn(at.lineNumber),
        });
      }
      list.append(h('li', {}, h('button', {
        type: 'button',
        className: p.level,
        onclick: () => {
          const path = p.file === 'template' ? elementAt(p.path) : null;
          if (path) select(path, !textShown());
          if (!path || textShown()) goTo(p.file, p.path);
        },
      }, `${p.file}${p.path ? ` ${p.path}` : ''}: ${p.message}${at ? ` (line ${at.lineNumber})` : ''}`)));
    }
    for (const [file, model] of Object.entries(models)) monaco.editor.setModelMarkers(model, 'uikit', markers[file]);
  }

  function showResult(result, sent, prefix = '') {
    showProblems(result.problems);
    const errors = result.problems.filter((p) => p.level === 'error').length;
    if (!refused || !result.shown) status(prefix + (result.shown
      ? 'Preview shows the current draft.'
      : `Preview shows the last draft without errors (${errors} error${errors === 1 ? '' : 's'} now).`), !result.shown);
    if (result.shown) shown = sent;
    mark();
    const choice = $('lang');
    const langs = result.langs.join();
    if (choice.dataset.langs !== langs) {
      const before = choice.value;
      choice.replaceChildren(new Option('Default', ''), ...result.langs.map((l) => new Option(l, l)));
      choice.value = result.langs.includes(before) ? before : '';
      choice.dataset.langs = langs;
    }
  }

  // One request at a time: the server shows drafts in the order they arrive.
  let running = null;
  let again = false;
  let refused = false; // since the last change: the answer to that change must not replace the reason
  function draft() {
    clearTimeout(timer);
    refused = false;
    again = true;
    running ??= check();
    return running;
  }
  async function check() {
    while (again) {
      again = false;
      registerSchema();
      const sent = doc;
      try {
        const result = await api('/api/draft', { name: start.name, ...texts() });
        if (!again) showResult(result, sent, note);
        else if (result.shown) shown = sent;
      } catch (e) {
        status(`Check failed: ${e.message}`, true);
      }
    }
    running = null;
  }

  // A value typed into the properties counts once the field is left; saving must not miss it.
  function flush() {
    const field = document.activeElement;
    if ($('panel').contains(field) && 'defaultValue' in field && field.value !== field.defaultValue) field.dispatchEvent(new Event('change'));
    const wrong = $('panel').querySelector('[aria-invalid="true"]');
    if (!wrong) return true;
    wrong.focus();
    status('Not saved: this property is not valid.', true);
    return false;
  }

  // Returns whether it was saved.
  async function save(force = false) {
    if (!flush()) return false;
    await draft(); // its answer must not come after "Saved" and replace it
    const sent = texts();
    const sentDoc = doc;
    try {
      const result = await api('/api/save', { name: start.name, ...sent, force });
      saved = sent;
      fresh = false;
      buttons();
      const { script, missing } = result.script ?? {};
      showResult(result, sentDoc, `Saved. ${missing?.length ? `${script} does not answer yet: ${missing.join(', ')} (button "PowerShell"). ` : ''}`);
      return true;
    } catch (e) {
      if (e.status === 409 && confirm(`${e.message}.\nOverwrite it with the text in the designer?`)) return save(true);
      status(`Not saved: ${e.message}`, true);
      return false;
    }
  }
  $('save').addEventListener('click', () => save());

  // ---- PowerShell start script: written once, afterwards only what it lacks is shown --------
  $('script').addEventListener('click', async () => {
    if (!flush()) return;
    if (dirty() || fresh) return void status('Save first: the start script belongs to the saved template.', true);
    try {
      const { script, path, created, missing, code } = await api('/api/script', { name: start.name });
      const about = created ? `${script} was written next to the template, with an empty function for every event. From now on the file is yours, the designer never changes it.`
        : `${script} exists already; the designer does not change it.`;
      $('dialog-text').textContent = missing.length
        ? `${about} It does not answer yet: ${missing.join(', ')}. Paste this above the line with $app.Run:`
        : `${about} ${created ? '' : 'It answers every event. '}Start it in a terminal with:`;
      $('dialog-code').textContent = missing.length ? code : `pwsh -NoProfile -File "${path}"`;
      $('dialog').showModal();
      status(created ? `${script} written.` : `${script} unchanged.`);
    } catch (e) {
      status(`No start script: ${e.message}`, true);
    }
  });
  $('dialog-copy').addEventListener('click', () => navigator.clipboard.writeText($('dialog-code').textContent)
    .then(() => { $('dialog-copy').textContent = 'Copied'; })
    .catch(() => getSelection().selectAllChildren($('dialog-code')))); // not allowed: ready for Ctrl+C
  $('dialog').addEventListener('close', () => { $('dialog-copy').textContent = 'Copy'; });

  // ---- run the start script: one at a time, it goes on when the dialog is closed -------------
  function showOutput({ script, running: runs, code, output }) {
    const pre = $('output-lines');
    const atEnd = pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 5;
    const text = runs ? `${script} is running. It goes on when you close this; "Run" shows it again.`
      : `${script} has ended${code ? ` with code ${code}` : ''}.`;
    if ($('output-text').textContent !== text) $('output-text').textContent = text;
    if (pre.textContent !== output) pre.textContent = output;
    if (atEnd) pre.scrollTop = pre.scrollHeight;
    $('output-stop').disabled = !runs;
  }
  let polling;
  async function follow() {
    clearTimeout(polling);
    try {
      const now = await api('/api/output', { name: start.name });
      if (!$('output').open) return;
      showOutput(now);
      if (now.running) polling = setTimeout(follow, 500);
    } catch (e) {
      $('output-text').textContent = `No output: ${e.message}`;
    }
  }
  $('run').addEventListener('click', async () => {
    if (!flush()) return;
    $('run').disabled = true; // a double click must not ask or start twice
    try {
      let now = await api('/api/output', { name: start.name });
      if (!now.running) {
        const unsaved = dirty() || fresh;
        const first = [unsaved && 'save the template and the test data', !now.exists && `write the start script ${now.script}`].filter(Boolean);
        if (first.length && !confirm(`Before it runs, the designer has to ${first.join(' and ')}. Go on?`)) return;
        if (unsaved && !await save()) return;
        now = await api('/api/run', { name: start.name });
        status(`${now.script} started.`);
      }
      showOutput(now);
      $('output').showModal();
      follow();
    } catch (e) {
      status(`Not started: ${e.message}`, true);
    } finally {
      $('run').disabled = false;
    }
  });
  $('output-stop').addEventListener('click', async () => {
    $('output-stop').disabled = true;
    try {
      showOutput(await api('/api/stop', { name: start.name }));
    } catch (e) {
      $('output-text').textContent = `Not stopped: ${e.message}`;
    }
  });

  // ---- package for a colleague: first show what goes in, then write -------------------------
  const size = (bytes) => (bytes < 1e6 ? `${Math.ceil(bytes / 1000)} KB` : `${(bytes / 1e6).toFixed(1)} MB`);
  let replace = false; // whether the user was told that the zip file exists
  function showPackage({ zip, path, exists, files, library, missing }) {
    replace = exists;
    $('handover-text').textContent = `${path} will hold these files, start files for Windows, macOS and Linux, and short instructions. The other computer needs PowerShell 7.5 and a browser.`;
    $('handover-files').textContent = [...files.map((f) => `${f.name}  (${size(f.size)})`),
      `uikit library: ${library.count} files  (${size(library.size)})`].join('\n');
    $('handover-note').textContent = [missing.length && `The start script does not answer yet: ${missing.join(', ')}.`,
      exists && `${zip} exists already and will be replaced.`].filter(Boolean).join(' ');
    $('handover-write').textContent = exists ? 'Replace zip file' : 'Write zip file';
  }
  $('package').addEventListener('click', async () => {
    if (!flush()) return;
    if (dirty() || fresh) return void status('Save first: the package holds the saved files.', true);
    try {
      showPackage(await api('/api/package', { name: start.name }));
      $('handover').showModal();
    } catch (e) {
      status(`No package: ${e.message}`, true);
    }
  });
  $('handover-write').addEventListener('click', async () => {
    $('handover-write').disabled = true;
    try {
      const { path } = await api('/api/package', { name: start.name, write: true, force: replace });
      $('handover').close();
      status(`${path} written.`);
    } catch (e) {
      $('handover-note').textContent = `Not written: ${e.message}`;
      if (e.status === 409) { // appeared meanwhile: the next click replaces it
        replace = true;
        $('handover-write').textContent = 'Replace zip file';
      }
    } finally {
      $('handover-write').disabled = false;
    }
  });
  $('undo').addEventListener('click', undo);
  $('redo').addEventListener('click', redo);

  // One undo for everything: the text editor uses it as well.
  const { CtrlCmd, Shift } = monaco.KeyMod;
  const { KeyS, KeyY, KeyZ } = monaco.KeyCode;
  editor.addCommand(CtrlCmd | KeyS, () => save());
  editor.addCommand(CtrlCmd | KeyZ, undo, 'editorTextFocus');
  editor.addCommand(CtrlCmd | KeyY, redo, 'editorTextFocus');
  editor.addCommand(CtrlCmd | Shift | KeyZ, redo, 'editorTextFocus');
  addEventListener('keydown', (e) => {
    if (!(e.ctrlKey || e.metaKey) || e.altKey || e.defaultPrevented) return;
    const key = e.key.toLowerCase();
    if (key === 's') {
      e.preventDefault();
      save();
    }
    if ((key !== 'z' && key !== 'y') || $('editor').contains(e.target)) return;
    if ('defaultValue' in e.target && e.target.value !== e.target.defaultValue) return; // still typing: the field's own undo
    e.preventDefault();
    if (key === 'z' && !e.shiftKey) undo();
    else redo();
  });
  addEventListener('beforeunload', (e) => { if (dirty()) e.preventDefault(); });

  // ---- dividers ---------------------------------------------------------------------------
  for (const divider of document.querySelectorAll('.divider')) {
    const area = $(divider.getAttribute('aria-controls'));
    const sign = divider.dataset.side === 'right' ? -1 : 1;
    const max = () => Math.max(160, Math.round(innerWidth * 0.6));
    const resize = (width) => {
      const px = Math.min(max(), Math.max(160, Math.round(width)));
      area.style.width = `${px}px`;
      divider.setAttribute('aria-valuenow', px);
    };
    divider.setAttribute('aria-valuemin', 160);
    divider.setAttribute('aria-valuemax', max());
    new ResizeObserver(() => area.offsetWidth && divider.setAttribute('aria-valuenow', area.offsetWidth)).observe(area);
    divider.addEventListener('pointerdown', (e) => {
      const from = area.offsetWidth - sign * e.clientX;
      const drag = (m) => resize(from + sign * m.clientX);
      divider.setPointerCapture(e.pointerId);
      divider.addEventListener('pointermove', drag);
      divider.addEventListener('lostpointercapture', () => divider.removeEventListener('pointermove', drag), { once: true });
    });
    divider.addEventListener('keydown', (e) => {
      const by = { ArrowLeft: -16, ArrowRight: 16 }[e.key];
      if (!by) return;
      e.preventDefault();
      resize(area.offsetWidth + sign * by);
    });
  }

  const view = (body) => api('/api/view', body).catch((e) => status(`View not changed: ${e.message}`, true));
  $('lang').addEventListener('change', () => view({ lang: $('lang').value }));
  $('region').addEventListener('change', () => view({ region: $('region').value }));
  $('mode').addEventListener('change', () => view({ mode: $('mode').value }));
  $('native').addEventListener('click', () => api('/api/native', {})
    .then(() => status('Native preview opened. It follows the editor like the web preview.'))
    .catch((e) => status(`No native preview: ${e.message}`, true)));

  read();
  buttons();
  render();
  if (!doc) showText(true);
  await draft();
}

main().catch((e) => status(`The designer could not start: ${e.message}`, true));
