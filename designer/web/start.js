// The start page: a new template made from a starter, or one of the project folder.
import { h } from './panel.js';

const STARTERS = [ // the files are designer/<kind>.ui.json
  ['blank', 'Empty window', 'Only the window; you add everything yourself.'],
  ['form', 'Form', 'Text field, selection, note, checkbox, Save and Cancel.'],
  ['table', 'Table with toolbar', 'A list with New, Edit and Delete above it.'],
];

export async function startPage(section, api, status) {
  const { folder, files, scripts } = await api('/api/files');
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
  const details = h('form', {});
  let read = null; // what the designer found in the chosen script
  const choose = h('select', { id: 'from-script', onchange: async () => {
    const script = choose.value;
    read = null;
    details.replaceChildren();
    if (!script) return;
    status(`Reading ${script} …`);
    try {
      const found = await api('/api/read-script', { script });
      if (choose.value !== script) return; // another one was chosen meanwhile
      read = found;
      details.replaceChildren(...describe(found));
      status(`${script} was read. It was not run.`);
    } catch (e) {
      if (choose.value === script) status(e.message, true);
    }
  } }, h('option', { value: '' }, '(choose a script)'), ...scripts.map((file) => h('option', { value: file }, file)));
  details.addEventListener('submit', async (e) => {
    e.preventDefault();
    const { elements } = details;
    const body = { script: choose.value, name: elements.name.value, set: read.sets.length > 1 ? elements.set.value : read.sets[0].name };
    try {
      try {
        await api('/api/from-script', body);
      } catch (error) {
        if (error.status !== 409) throw error;
        if (!confirm(`${error.message}. Replace?`)) return;
        await api('/api/from-script', { ...body, force: true });
      }
      location.assign('/');
    } catch (error) {
      status(error.message, true);
    }
  });
  section.replaceChildren(
    h('h1', {}, 'uikit designer'),
    h('p', {}, `Project folder: ${folder}`),
    form,
    h('h2', {}, 'From script'),
    h('p', {}, 'A form for the parameters of an existing PowerShell script. The script is only read, never run or changed.'),
    ...(scripts.length ? [h('label', { htmlFor: 'from-script' }, 'Script'), choose, details]
      : [h('p', {}, 'No scripts (*.ps1) in this folder yet.')]),
    h('h2', {}, 'Open'),
    files.length
      ? h('ul', { id: 'files-list' }, ...files.map((file) => h('li', {}, h('button', { type: 'button', onclick: () => open({ name: file }) }, file))))
      : h('p', {}, 'No templates (*.ui.json) in this folder yet.'));
  for (const node of document.querySelectorAll('header, main')) node.hidden = true;
  section.hidden = false;
  name.focus();
  status('A new template is written when you choose "Save", a form from a script when you choose "Create form".');
}

/** Name, parameter set and notes for a script that was read. */
function describe({ name, sets, prompts }) {
  const usable = sets.filter((set) => !set.refused);
  const notes = sets.flatMap((set) => {
    const prefix = sets.length > 1 ? `${set.name}: ` : '';
    return set.refused ? [`${prefix}not possible, ${set.refused}`]
      : set.omitted.length ? [`${prefix}left out, there is no field for the type: ${set.omitted.join(', ')}`] : [];
  });
  if (prompts.length) notes.push(`The script asks for input, which a window cannot answer: ${prompts.join(', ')}`);
  return [
    ...(notes.length ? [h('ul', { className: 'notes' }, ...notes.map((note) => h('li', {}, note)))] : []),
    ...(usable.length ? [
      ...(sets.length > 1 ? [h('fieldset', {}, h('legend', {}, 'Parameter set'), ...sets.map((set) => h('label', {},
        h('input', { type: 'radio', name: 'set', value: set.name, disabled: !!set.refused, defaultChecked: set === usable[0] }), ` ${set.name}`)))] : []),
      h('label', { htmlFor: 'script-name' }, 'Name of the form'),
      h('input', { id: 'script-name', name: 'name', defaultValue: name, required: true, maxLength: 64, autocomplete: 'off', spellcheck: false }),
      h('p', {}, 'Writes the template, its test data and the start script into the project folder.'),
      h('button', { type: 'submit' }, 'Create form'),
    ] : []),
  ];
}
