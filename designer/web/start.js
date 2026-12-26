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
  // A select that has the chosen script read; show(found) gets the result, null while there is none.
  const chooser = (id, none, files, show) => {
    const choose = h('select', { id, onchange: async () => {
      const script = choose.value;
      show(null);
      if (!script) return;
      status(`Reading ${script} …`);
      try {
        const found = await api('/api/read-script', { script });
        if (choose.value !== script || !choose.isConnected) return; // another one was chosen meanwhile
        show(found);
        status(`${script} was read. It was not run.`);
      } catch (e) {
        if (choose.value === script) status(e.message, true);
      }
    } }, h('option', { value: '' }, none), ...files.map((file) => h('option', { value: file }, file)));
    return choose;
  };
  let read = null; // what the designer found in the chosen script
  let follow = null; // the select for the follow-up script
  let next = null; // and what was found in that one
  const choose = chooser('from-script', '(choose a script)', scripts, (found) => {
    read = found;
    next = null;
    details.replaceChildren();
    if (!found) return;
    details.append(...describe(found, 'set'));
    if (!usable(found.sets).length) return;
    const more = h('div', {});
    follow = chooser('follow-script', '(none)', scripts.filter((file) => file !== choose.value), (other) => {
      next = other;
      more.replaceChildren(...(other ? describe(other, 'follow_set') : []));
    });
    details.append(
      h('label', { htmlFor: 'follow-script' }, 'Follow-up script (optional): runs once for every row ticked in the result'), follow, more,
      h('label', { htmlFor: 'script-name' }, 'Name of the form'),
      h('input', { id: 'script-name', name: 'name', defaultValue: found.name, required: true, maxLength: 64, autocomplete: 'off', spellcheck: false }),
      h('p', {}, 'Writes the template, its test data and the start script into the project folder.'),
      h('button', { type: 'submit' }, 'Create form'));
  });
  details.addEventListener('submit', async (e) => {
    e.preventDefault();
    const { elements } = details;
    const chosen = (found, field) => (found.sets.length > 1 ? elements[field]?.value ?? '' : found.sets[0].name);
    if (follow.value && !(next && usable(next.sets).length)) return status(`The follow-up script ${follow.value} has not been read yet or cannot be used`, true);
    const body = { script: choose.value, name: elements.name.value, set: chosen(read, 'set'),
      ...(next ? { follow: follow.value, follow_set: chosen(next, 'follow_set') } : {}) };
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

const usable = (sets) => sets.filter((set) => !set.refused);

/** Notes and the choice of the parameter set for a script that was read; field: name of the choice in the form. */
function describe({ sets, prompts }, field) {
  const notes = sets.flatMap((set) => {
    const prefix = sets.length > 1 ? `${set.name}: ` : '';
    return set.refused ? [`${prefix}not possible, ${set.refused}`]
      : set.omitted.length ? [`${prefix}left out, there is no field for the type: ${set.omitted.join(', ')}`] : [];
  });
  if (prompts.length) notes.push(`The script asks for input, which a window cannot answer: ${prompts.join(', ')}`);
  return [
    ...(notes.length ? [h('ul', { className: 'notes' }, ...notes.map((note) => h('li', {}, note)))] : []),
    ...(sets.length > 1 && usable(sets).length ? [h('fieldset', {}, h('legend', {}, 'Parameter set'), ...sets.map((set) => h('label', {},
      h('input', { type: 'radio', name: field, value: set.name, disabled: !!set.refused, defaultChecked: set === usable(sets)[0] }), ` ${set.name}`)))] : []),
  ];
}
