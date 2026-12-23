// The properties panel: its fields come from the schema, so a new property needs no code here.
import { addItem, bindings, change, events, moveItem, removeItem, tables } from './build.js';
import { get } from './edit.js';

// Shown first, in this order, together with everything required; the rest is under "More".
const FIRST = ['title', 'text', 'label', 'value', 'kind', 'options', 'items', 'rows', 'nodes', 'data', 'columns', 'x', 'y',
  'src', 'alt', 'icon', 'open', 'orientation', 'ratio', 'gap', 'style', 'variant', 'on_click'];
const NAME = /^!?(\.|\.?[A-Za-z_][A-Za-z0-9_.]*)$/;
const PURE = /^\{!?(\.|\.?[A-Za-z_][A-Za-z0-9_.]*)\}$/;

export function h(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key in node) node[key] = value;
    else node.setAttribute(key, value);
  }
  node.append(...children.filter((c) => c !== undefined && c !== null));
  return node;
}

// run(operation, message?) applies a change from build.js; toText(path) shows a place in the text.
export function createPanel(host, schema, run, toText) {
  const defs = schema.$defs;
  const open = new Set(); // what the user unfolded, by path
  let ids = 0;

  // {ref, ...schema} with the reference followed
  const follow = (prop) => {
    const ref = prop.$ref?.split('/').pop();
    const target = ref ? follow(defs[ref]) : {};
    return { ...target, ...prop, ref: target.ref === 'text' ? 'text' : ref };
  };

  function field(doc, path, name, prop, required) {
    const at = [...path, name];
    const value = get(doc, at);
    const p = follow(prop);
    const options = p.anyOf?.map(follow) ?? [];
    const either = options.find((o) => o.ref === 'binding'); // a binding or something else
    const items = p.type === 'array' ? p.items : options.find((o) => o.type === 'array')?.items;
    if (items && !(either && typeof value === 'string')) {
      const item = follow(items);
      if (item.properties || item.ref === 'menu_item') return list(doc, at, item, required);
    }
    const id = `f${ids++}`;
    const box = (control, extra) => h('div', { className: 'field' },
      h('label', { htmlFor: id, title: p.description ?? '' }, name + (required ? ' *' : '')), control, extra);
    const known = { id, 'data-key': at.join('.'), title: p.description ?? '' };

    if (value !== null && typeof value === 'object') {
      return box(h('code', { id }, JSON.stringify(value).slice(0, 120)),
        h('button', { type: 'button', onclick: () => toText(at) }, 'Edit in text'));
    }
    const set = (v, kind) => run((t) => change(t, at, v, kind));

    if (p.type === 'boolean' || p.const === true) {
      const input = h('input', { ...known, type: 'checkbox', checked: value === true, onchange: () => set(input.checked || undefined) });
      return h('div', { className: 'field check' }, h('label', { title: p.description ?? '' }, input, ` ${name}`));
    }
    const choices = p.enum ?? (p.ref === 'id' && name !== 'id' ? tables(doc) : null);
    if (choices) {
      const select = h('select', { ...known, onchange: () => set(select.value || undefined) },
        ...(required ? [] : [h('option', { value: '' }, '–')]),
        ...[...new Set([...choices, ...(value === undefined ? [] : [value])])].map((c) => h('option', { value: c }, String(c))));
      select.value = value ?? '';
      return box(select);
    }

    // everything else is typed
    const number = p.type === 'number' || p.type === 'integer';
    const binding = p.ref === 'binding' || (either && !options.some((o) => o.enum || o.pattern?.startsWith('^data')));
    const condition = p.ref === 'condition';
    const names = binding || condition || either;
    const suggestions = names
      ? [...options.flatMap((o) => o.enum ?? []), ...bindings(doc).map((b) => (binding ? b : `{${b}}`))]
      : p.ref === 'event' ? events(doc) : [];
    const shown = value === undefined ? '' : binding ? String(value).replace(/^\{(.*)\}$/, '$1') : String(value);
    const error = h('p', { className: 'error', id: `${id}e`, hidden: true });
    const input = h(p.ref === 'text' && name === 'text' ? 'textarea' : 'input', { ...known, defaultValue: shown });
    if (input.localName === 'textarea') input.rows = Math.min(8, shown.split('\n').length);
    else if (number) Object.assign(input, { type: 'number', step: p.type === 'integer' ? '1' : 'any', min: p.minimum ?? '', max: p.maximum ?? '' });
    input.spellcheck = false;
    input.setAttribute('autocomplete', 'off');
    input.setAttribute('aria-describedby', error.id);
    if (suggestions.length) input.setAttribute('list', `${id}l`);

    // [value to write, problem]
    const read = () => {
      const typed = input.value;
      if (number && input.validity.badInput) return [0, 'This is not a number'];
      if (typed === '') return required && (number || p.ref !== 'text') ? [0, 'This is needed'] : [required ? '' : undefined];
      if (number) {
        const n = Number(typed);
        if (p.type === 'integer' && !Number.isInteger(n)) return [0, 'Whole numbers only'];
        if (n < p.minimum || n > p.maximum) return [0, `Allowed: ${p.minimum ?? '…'} to ${p.maximum ?? '…'}`];
        return [n];
      }
      if (condition && (typed === 'true' || typed === 'false')) return [typed === 'true'];
      if (binding || (condition && NAME.test(typed))) {
        const pure = `{${typed.replace(/^\{(.*)\}$/, '$1')}}`;
        return PURE.test(pure) && (condition || !pure.startsWith('{!')) ? [pure] : [0, 'A name of letters, digits, _ and dots, for example customer.name'];
      }
      if (condition && !PURE.test(typed)) return [0, 'true, false, a name, or !name for "not"'];
      const patterns = [p, ...options].map((o) => o.pattern).filter(Boolean);
      const fits = !options.length || condition || options.some((o) => o.enum?.includes(typed));
      if ((patterns.length || !fits) && !(options.length && fits) && !patterns.some((r) => new RegExp(r).test(typed))) {
        return [0, p.ref === 'id' || p.ref === 'event' ? 'Lower case letters, digits and _, starting with a letter' : `Not possible here${p.description ? `: ${p.description}` : ''}`];
      }
      return [typeof value === 'number' && String(Number(typed)) === typed ? Number(typed) : typed];
    };
    input.onchange = () => {
      const [result, problem] = read();
      error.textContent = problem ?? '';
      error.hidden = !problem;
      input.setAttribute('aria-invalid', String(!!problem));
      if (problem) return;
      const kind = binding ? 'bind' : p.ref === 'event' || p.ref === 'id' ? p.ref : name === 'key' && path.at(-2) === 'columns' ? 'key' : undefined;
      set(result, kind);
    };
    const extra = h('span', {}, error);
    if (suggestions.length) extra.append(h('datalist', { id: `${id}l` }, ...suggestions.map((s) => h('option', { value: s }))));
    return box(input, extra);
  }

  const fold = (key, start, summary, ...children) => {
    const node = h('details', { open: open.has(key) || start }, h('summary', { 'data-key': `${key}#` }, summary), ...children);
    node.addEventListener('toggle', () => (node.open ? open.add(key) : open.delete(key)));
    return node;
  };

  // Columns, options, menu entries, keys: entries with their own fields, in an order.
  function list(doc, at, item, required) {
    const entries = get(doc, at) ?? [];
    const name = at.at(-1);
    const button = (text, key, onclick, props = {}) => h('button', { type: 'button', 'data-key': `${at.join('.')}.${key}`, onclick, ...props }, text);
    const rows = entries.map((entry, i) => {
      const path = [...at, i];
      const def = item.ref === 'menu_item' ? follow(item.anyOf[entry.separator ? 0 : 1]) : item;
      const title = entry.separator ? '(separator)' : entry.title ?? entry.label ?? entry.text ?? entry.key ?? `${i + 1}`;
      const props = Object.entries(def.properties).filter(([key]) => key !== 'separator');
      return fold(path.join('.'), false, String(title),
        ...props.map(([key, prop]) => field(doc, path, key, prop, def.required?.includes(key))),
        h('div', { className: 'buttons' },
          button('Up', `${i}up`, () => run((t) => moveItem(t, path, -1)), { disabled: i === 0, ariaLabel: `Move ${title} up` }),
          button('Down', `${i}down`, () => run((t) => moveItem(t, path, 1)), { disabled: i === entries.length - 1, ariaLabel: `Move ${title} down` }),
          button('Remove', `${i}remove`, () => run((t) => removeItem(t, path, required)), { ariaLabel: `Remove ${title}` })));
    });
    const add = (text, separator) => button(text, `add${separator ? 's' : ''}`, () => {
      if (run((t) => addItem(t, at, separator)) && !separator) open.add([...at, entries.length].join('.'));
    });
    return h('fieldset', {}, h('legend', { title: item.description ?? '' }, name + (required ? ' *' : '')), ...rows,
      h('div', { className: 'buttons' }, add('Add'), item.ref === 'menu_item' ? add('Add separator', true) : null));
  }

  return function render(doc, path) {
    const active = document.activeElement;
    const focus = host.contains(active) ? active.dataset.key : null;
    const range = focus && active.selectionStart != null ? [active.selectionStart, active.selectionEnd] : null;
    const scroll = host.scrollTop;
    ids = 0;
    const el = get(doc, path);
    const def = defs[`el_${el?.type}`];
    host.replaceChildren();
    if (!def) {
      host.append(h('p', {}, `Unknown element ${JSON.stringify(el?.type)}: change it in the text.`));
      return;
    }
    const all = Object.entries(def.properties).filter(([name]) => name !== 'type' && name !== 'children');
    const rank = ([name]) => (FIRST.indexOf(name) + 1 || 99);
    const first = all.filter(([name]) => def.required.includes(name) || FIRST.includes(name)).sort((a, b) => rank(a) - rank(b));
    const more = all.filter((entry) => !first.includes(entry));
    const fields = (list_) => list_.map(([name, prop]) => field(doc, path, name, prop, def.required.includes(name)));
    const count = more.filter(([name]) => el[name] !== undefined).length;
    host.append(
      h('h2', {}, el.type),
      h('p', {}, [def.description, def['x-target'] === 'web' && 'Web only: the native program refuses it.'].filter(Boolean).join(' ')),
      ...fields(first));
    if (more.length) host.append(fold('more', false, `More (${count} set)`, ...fields(more)));
    host.scrollTop = scroll;
    const next = focus && [...host.querySelectorAll('[data-key]')].find((n) => n.dataset.key === focus);
    next?.focus();
    if (range && next?.selectionStart != null) next.setSelectionRange(...range);
  };
}
