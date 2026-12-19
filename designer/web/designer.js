// uikit designer, stage 1: Monaco editor on the left, live web preview on the right.
// The server (designer/app.py) checks every draft and shows it in the preview.
import { locate } from './locate.js';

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

async function main() {
  const doc = await api('/api/doc');
  window.require.config({ paths: { vs: 'vendor/monaco/vs' } });
  const monaco = await new Promise((resolve, reject) => {
    window.require(['vs/editor/editor.main'], (m) => resolve(globalThis.monaco ?? m), reject);
  });
  const jsonDefaults = (monaco.json ?? monaco.languages.json).jsonDefaults;

  document.title = `${doc.name} – uikit designer`;
  $('name').textContent = doc.name;
  $('tab-state').textContent = `Test data (${doc.state_name})`;
  $('mode').value = doc.mode;
  $('preview').src = doc.preview;

  const uri = (name) => monaco.Uri.parse(`${location.origin}/doc/${encodeURIComponent(name)}`);
  const models = {
    template: monaco.editor.createModel(doc.template, 'json', uri(doc.name)),
    state: monaco.editor.createModel(doc.state, 'json', uri(`state-${doc.state_name}`)),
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
      schemas: [{ uri: target, fileMatch: [models.template.uri.toString()], schema: doc.schema }],
    });
  }

  function show(file) {
    editor.setModel(models[file]);
    for (const name of Object.keys(models)) $(`tab-${name}`).setAttribute('aria-selected', String(name === file));
    editor.focus();
  }
  $('tab-template').addEventListener('click', () => show('template'));
  $('tab-state').addEventListener('click', () => show('state'));

  const SEVERITY = { error: monaco.MarkerSeverity.Error, warning: monaco.MarkerSeverity.Warning, info: monaco.MarkerSeverity.Info };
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
      const item = document.createElement('li');
      const button = document.createElement('button');
      button.type = 'button';
      button.className = p.level;
      button.textContent = `${p.file}${p.path ? ` ${p.path}` : ''}: ${p.message}${at ? ` (line ${at.lineNumber})` : ''}`;
      button.addEventListener('click', () => {
        show(p.file);
        if (at) { editor.setPosition(at); editor.revealLineInCenter(at.lineNumber); }
      });
      item.append(button);
      list.append(item);
    }
    for (const [file, model] of Object.entries(models)) monaco.editor.setModelMarkers(model, 'uikit', markers[file]);
  }

  function showResult(result, prefix = '') {
    showProblems(result.problems);
    const errors = result.problems.filter((p) => p.level === 'error').length;
    status(prefix + (result.shown
      ? 'Preview shows the current draft.'
      : `Preview shows the last draft without errors (${errors} error${errors === 1 ? '' : 's'} now).`), !result.shown);
    const select = $('lang');
    const langs = result.langs.join();
    if (select.dataset.langs !== langs) {
      const current = select.value;
      select.replaceChildren(new Option('Default', ''), ...result.langs.map((l) => new Option(l, l)));
      select.value = result.langs.includes(current) ? current : '';
      select.dataset.langs = langs;
    }
  }

  const texts = () => ({ template: models.template.getValue(), state: models.state.getValue() });
  let dirty = false;
  let latest = 0;
  async function draft() {
    const mine = ++latest;
    registerSchema();
    try {
      const result = await api('/api/draft', texts());
      if (mine === latest) showResult(result); // an older answer must not overwrite a newer one
    } catch (e) {
      status(`Check failed: ${e.message}`, true);
    }
  }

  async function save(force = false) {
    try {
      const result = await api('/api/save', { ...texts(), force });
      dirty = false;
      $('save').disabled = true;
      showResult(result, 'Saved. ');
    } catch (e) {
      if (e.status === 409 && confirm(`${e.message}.\nOverwrite it with the text in the designer?`)) return save(true);
      status(`Not saved: ${e.message}`, true);
    }
  }
  $('save').addEventListener('click', () => save());
  editor.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.KeyS, () => save());

  let timer;
  for (const model of Object.values(models)) {
    model.onDidChangeContent(() => {
      dirty = true;
      $('save').disabled = false;
      clearTimeout(timer);
      timer = setTimeout(draft, 400);
    });
  }
  addEventListener('beforeunload', (e) => { if (dirty) e.preventDefault(); });

  const view = (body) => api('/api/view', body).catch((e) => status(`View not changed: ${e.message}`, true));
  $('lang').addEventListener('change', () => $('lang').value && view({ lang: $('lang').value }));
  $('mode').addEventListener('change', () => view({ mode: $('mode').value }));
  $('native').addEventListener('click', () => api('/api/native', {})
    .then(() => status('Native preview opened. It follows the editor like the web preview.'))
    .catch((e) => status(`No native preview: ${e.message}`, true)));

  await draft();
}

main().catch((e) => status(`The designer could not start: ${e.message}`, true));
