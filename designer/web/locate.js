// Find where a checker path such as "root.children[2].text" sits in a JSON text.
// Returns [start, end] character offsets of that value, or null (unknown path, broken JSON).
export function locate(text, path) {
  const want = path.match(/[^.[\]]+/g) ?? [];
  let i = 0;
  const fail = () => { throw new Error('unexpected end'); };
  const ws = () => { while (/\s/.test(text[i] ?? '')) i++; };
  const str = () => {
    const start = i++;
    while (text[i] !== '"') { if (i >= text.length) fail(); i += text[i] === '\\' ? 2 : 1; }
    return JSON.parse(text.slice(start, ++i));
  };
  // Consumes the value at i. rest: remaining path below this value, [] = this value, null = skip.
  const value = (rest) => {
    ws();
    const start = i;
    const open = text[i];
    let found = null;
    if (open === '{' || open === '[') {
      const close = open === '{' ? '}' : ']';
      i++;
      for (let n = 0; ws(), text[i] !== close; n++) {
        if (i >= text.length) fail();
        let key = String(n);
        if (open === '{') { key = str(); ws(); i++; } // skip the colon
        found = value(rest?.length && key === rest[0] ? rest.slice(1) : null) ?? found;
        ws();
        if (text[i] === ',') i++;
      }
      i++;
    } else if (open === '"') {
      str();
    } else {
      while (i < text.length && !/[\s,\]}]/.test(text[i])) i++;
      if (i === start) fail();
    }
    return rest && !rest.length ? [start, i] : found;
  };
  try {
    return value(want);
  } catch {
    return null;
  }
}
