// The start page: a new template made from a starter, or one of the project folder.
import { h } from './panel.js';

const STARTERS = [ // the files are designer/<kind>.ui.json
  ['blank', 'Empty window', 'Only the window; you add everything yourself.'],
  ['form', 'Form', 'Text field, selection, note, checkbox, Save and Cancel.'],
  ['table', 'Table with toolbar', 'A list with New, Edit and Delete above it.'],
];

export async function startPage(section, api, status) {
  const { folder, files } = await api('/api/files');
  const open = async (body) => {
    try {
      await api('/api/open', body);
      location.assign('/');
    } catch (e) {
      status(e.message, true);
    }
  };
  const name = h('input', { id: 'new-name', required: true, maxLength: 64, autocomplete: 'off', spellcheck: false });
  const form = h('form', {},
    h('h2', {}, 'New'),
    h('label', { htmlFor: 'new-name' }, 'Name'),
    name,
    h('fieldset', {}, h('legend', {}, 'Start with'), ...STARTERS.map(([kind, title, text], i) => h('label', {},
      h('input', { type: 'radio', name: 'kind', value: kind, defaultChecked: i === 0 }), ` ${title}`, h('small', {}, ` ${text}`)))),
    h('button', { type: 'submit' }, 'Create'));
  form.addEventListener('submit', (e) => {
    e.preventDefault();
    open({ name: name.value, kind: form.elements.kind.value });
  });
  section.replaceChildren(
    h('h1', {}, 'uikit designer'),
    h('p', {}, `Project folder: ${folder}`),
    form,
    h('h2', {}, 'Open'),
    files.length
      ? h('ul', { id: 'files-list' }, ...files.map((file) => h('li', {}, h('button', { type: 'button', onclick: () => open({ name: file }) }, file))))
      : h('p', {}, 'No templates (*.ui.json) in this folder yet.'));
  for (const node of document.querySelectorAll('header, main')) node.hidden = true;
  section.hidden = false;
  name.focus();
  status('Nothing is written before you choose "Save".');
}
