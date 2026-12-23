// "root.children[2].text" -> ["root", "children", "2", "text"]
export const split = (path) => path.match(/[^.[\]]+/g) ?? [];

// Parse a JSON text into {start, end, entries?, object?} with character offsets; an entry of an
// object or array is {key, start, end, node}, start being that of the quoted key in objects.
// Throws on broken JSON.
export function tree(text) {
  let i = 0;
  const fail = () => { throw new Error('unexpected end'); };
  const ws = () => { while (/\s/.test(text[i] ?? '')) i++; };
  const str = () => {
    const start = i++;
    while (text[i] !== '"') { if (i >= text.length) fail(); i += text[i] === '\\' ? 2 : 1; }
    return JSON.parse(text.slice(start, ++i));
  };
  const value = () => {
    ws();
    const start = i;
    const open = text[i];
    if (open === '{' || open === '[') {
      const object = open === '{';
      const close = object ? '}' : ']';
      const entries = [];
      i++;
      for (let n = 0; ws(), text[i] !== close; n++) {
        if (i >= text.length) fail();
        const from = i;
        let key = String(n);
        if (object) { key = str(); ws(); i++; } // skip the colon
        const node = value();
        entries.push({ key, start: from, end: node.end, node });
        ws();
        if (text[i] === ',') i++;
      }
      return { start, end: ++i, entries, object };
    }
    if (open === '"') {
      str();
    } else {
      while (i < text.length && !/[\s,\]}]/.test(text[i])) i++;
      if (i === start) fail();
    }
    return { start, end: i };
  };
  return value();
}

// The entry for a key; with duplicate keys the last one counts, as in JSON.parse.
export const entry = (node, key) => node?.entries?.findLast((e) => e.key === String(key));

// Find where a checker path sits in a JSON text.
// Returns [start, end] character offsets of that value, or null (unknown path, broken JSON).
export function locate(text, path) {
  try {
    const node = split(path).reduce((n, key) => entry(n, key)?.node, tree(text));
    return node ? [node.start, node.end] : null;
  } catch {
    return null;
  }
}
