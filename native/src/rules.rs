//! Renderer rules without any window (docs/protocol.md, "Resolving texts and bindings").
//! Must behave like web/core.js; the tests below mirror tests/test_core.mjs.
use serde_json::Value as J;

static NULL: J = J::Null;

/// Value at a dot path, None if it does not exist.
pub fn get<'a>(state: &'a J, path: &str) -> Option<&'a J> {
    let mut cur = state;
    for seg in path.split('.') {
        cur = match cur {
            J::Object(map) => map.get(seg)?,
            J::Array(list) => list.get(seg.parse::<usize>().ok()?)?,
            _ => return None,
        };
    }
    Some(cur)
}

// One step down for writing: an existing list position, else an object member (created if missing).
fn child<'a>(cur: &'a mut J, seg: &str) -> &'a mut J {
    let index = match &*cur {
        J::Array(list) => seg.parse::<usize>().ok().filter(|i| *i < list.len()),
        _ => None,
    };
    if let Some(i) = index {
        &mut cur[i]
    } else {
        if !cur.is_object() {
            *cur = J::Object(Default::default());
        }
        cur.as_object_mut().unwrap().entry(seg.to_string()).or_insert(J::Null)
    }
}

/// Applies patch operations ({path, value} or {path, remove: true}) in place.
pub fn apply_patch(state: &mut J, ops: &[J]) {
    for op in ops {
        let Some(path) = op["path"].as_str() else { continue };
        let mut segs: Vec<&str> = path.split('.').collect();
        let last = segs.pop().unwrap_or("");
        let mut cur = &mut *state;
        for seg in segs {
            cur = child(cur, seg);
            if !cur.is_object() && !cur.is_array() {
                *cur = J::Object(Default::default());
            }
        }
        if op["remove"] == true {
            match cur {
                J::Array(list) => {
                    if let Some(i) = last.parse::<usize>().ok().filter(|i| *i < list.len()) {
                        list.remove(i);
                    }
                }
                J::Object(map) => {
                    map.remove(last);
                }
                _ => {}
            }
        } else {
            *child(cur, last) = op["value"].clone();
        }
    }
}

/// "{a.b}" -> "a.b"; None if the property is missing or not a binding.
pub fn binding(el: &J, key: &str) -> Option<String> {
    let s = el[key].as_str()?;
    (s.len() > 2 && s.starts_with('{') && s.ends_with('}')).then(|| s[1..s.len() - 1].to_string())
}

/// What JavaScript's String(v) shows; nothing for a missing value.
pub fn show(v: Option<&J>) -> String {
    match v {
        None | Some(J::Null) => String::new(),
        Some(J::String(s)) => s.clone(),
        Some(other) => other.to_string(),
    }
}

fn is_path(s: &str) -> bool {
    let mut chars = s.chars();
    chars.next().is_some_and(|c| c.is_ascii_alphabetic() || c == '_')
        && chars.all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '.')
}

/// Text property -> shown string: "@key" is translated, then {path} placeholders are filled.
pub fn text(s: &str, i18n: &J, state: &J) -> String {
    let translated = match s.strip_prefix('@') {
        Some(key) => i18n[key].as_str().unwrap_or(key),
        None => s,
    };
    let mut out = String::new();
    let mut rest = translated;
    while let Some(start) = rest.find('{') {
        out.push_str(&rest[..start]);
        let after = &rest[start + 1..];
        let name = after.find('}').map(|end| (end, after[..end].strip_prefix('!').unwrap_or(&after[..end])));
        match name {
            Some((end, path)) if is_path(path) => {
                out.push_str(&show(get(state, path)));
                rest = &after[end + 1..];
            }
            _ => {
                out.push('{');
                rest = after;
            }
        }
    }
    out.push_str(rest);
    out
}

pub fn truthy(v: Option<&J>) -> bool {
    match v {
        None | Some(J::Null) => false,
        Some(J::Bool(b)) => *b,
        Some(J::Number(n)) => n.as_f64() != Some(0.0),
        Some(J::String(s)) => !s.is_empty(),
        Some(J::Array(list)) => !list.is_empty(),
        Some(J::Object(_)) => true,
    }
}

/// JSON equality; 1 and 1.0 are the same number, as in the web renderer.
pub fn same(a: &J, b: &J) -> bool {
    match (a.as_f64(), b.as_f64()) {
        (Some(x), Some(y)) => x == y,
        _ => a == b,
    }
}

/// Condition (visible/enabled) -> bool. A missing condition is true.
pub fn cond(c: Option<&J>, state: &J) -> bool {
    match c {
        Some(J::Bool(b)) => *b,
        Some(J::String(s)) => {
            let inner = s.trim_start_matches('{').trim_end_matches('}');
            match inner.strip_prefix('!') {
                Some(path) => !truthy(get(state, path)),
                None => truthy(get(state, inner)),
            }
        }
        Some(J::Object(o)) => {
            let v = o.get("path").and_then(J::as_str).and_then(|p| get(state, p)).unwrap_or(&NULL);
            if let Some(eq) = o.get("eq") {
                same(v, eq)
            } else if let Some(ne) = o.get("ne") {
                !same(v, ne)
            } else {
                truthy(Some(v))
            }
        }
        _ => true,
    }
}

/// Text of an input field -> its value; numbers with a decimal point or comma. A number field that
/// does not hold a number gives the text itself, which `valid` refuses and which is never sent.
pub fn typed(el: &J, s: &str) -> J {
    if el["kind"] != "number" {
        return J::String(s.to_string());
    }
    let t = s.trim();
    if t.is_empty() {
        J::Null
    } else if let Ok(i) = t.parse::<i64>() {
        J::from(i)
    } else {
        match t.replace(',', ".").parse::<f64>() {
            Ok(f) if f.is_finite() => J::from(f),
            _ => J::String(s.to_string()),
        }
    }
}

/// Validation of an input element. True if the value passes.
// shortcut: `pattern` uses Rust regex syntax (no look-around, no back-references); such a
// pattern counts as broken and refuses every value. Upgrade if a template needs them.
pub fn valid(el: &J, value: &J) -> bool {
    if value.is_null() || value == "" {
        return el["required"] != true;
    }
    if el["kind"] == "number" {
        let Some(n) = value.as_f64() else { return false };
        return el["min"].as_f64().is_none_or(|min| n >= min) && el["max"].as_f64().is_none_or(|max| n <= max);
    }
    let s = show(Some(value));
    let len = s.encode_utf16().count() as u64; // same count as JavaScript's length
    if el["min_length"].as_u64().is_some_and(|min| len < min) || el["max_length"].as_u64().is_some_and(|max| len > max) {
        return false;
    }
    match el["pattern"].as_str() {
        Some(p) => regex::Regex::new(p).map(|re| re.is_match(&s)).unwrap_or(false),
        None => true,
    }
}

/// One entry of a `repeat` (R3.49), as `expand` in web/core.js: `{.x}`, `{!.x}`, `{.}` and a
/// condition `path` ".x" become absolute (`list.2.x`); every element gets `_index` and
/// `_indexes` (`outer` plus `index`) for its events. The pattern of an inner repeat stays as it
/// is and is expanded per inner entry (R3.52).
pub fn expand(node: &J, list: &str, index: usize, outer: &[J]) -> J {
    let abs = |p: &str| format!("{list}.{index}{}", if p == "." { "" } else { p });
    match node {
        J::String(s) => {
            let re = regex::Regex::new(r"\{(!?)(\.[A-Za-z0-9_.]*)\}").expect("fixed pattern");
            J::String(re.replace_all(s, |c: &regex::Captures| format!("{{{}{}}}", &c[1], abs(&c[2]))).into_owned())
        }
        J::Array(a) => J::Array(a.iter().map(|v| expand(v, list, index, outer)).collect()),
        J::Object(o) => {
            let inner = o.get("type").is_some_and(|t| t == "repeat");
            let mut out: serde_json::Map<String, J> = o
                .iter()
                .map(|(k, v)| match v.as_str() {
                    Some(p) if k == "path" && p.starts_with('.') => (k.clone(), J::String(abs(p))),
                    _ if k == "children" && inner => (k.clone(), v.clone()),
                    _ => (k.clone(), expand(v, list, index, outer)),
                })
                .collect();
            if o.get("type").is_some_and(J::is_string) {
                out.insert("_index".into(), J::from(index));
                out.insert("_indexes".into(), J::Array(outer.iter().cloned().chain([J::from(index)]).collect()));
            }
            J::Object(out)
        }
        other => other.clone(),
    }
}

/// Text of a table cell as the filter and the CSV file see it.
fn cell_text(column: &J, v: Option<&J>) -> String {
    if column["badges"].is_null() {
        return show(v);
    }
    crate::badges(v, &J::Null).into_iter().map(|(text, _)| text).collect::<Vec<_>>().join(", ")
}

fn cell_value<'a>(column: &J, row: &'a J) -> Option<&'a J> {
    row.get(column["key"].as_str()?)
}

/// The words a table's `filter` looks for (R14.12); none: nothing is filtered.
pub fn words(query: &str) -> Vec<String> {
    query.to_lowercase().split_whitespace().map(String::from).collect()
}

/// Rows in which every word occurs in some of the (visible) columns; in a tree also the rows above
/// them, as `filterRows` in web/core.js.
pub fn filter_rows(rows: Vec<J>, columns: &[&J], words: &[String], tree: bool) -> Vec<J> {
    if words.is_empty() {
        return rows;
    }
    let keep = |mut row: J| {
        let kids = match row.as_object_mut().filter(|_| tree).and_then(|o| o.remove("children")) {
            Some(J::Array(kids)) => filter_rows(kids, columns, words, tree),
            _ => Vec::new(),
        };
        let texts: Vec<String> = columns.iter().filter(|c| c["edit"] != "checkbox").map(|c| cell_text(c, cell_value(c, &row))).collect();
        let shown = texts.join("\n").to_lowercase(); // no word contains a line break
        if kids.is_empty() && !words.iter().all(|w| shown.contains(w.as_str())) {
            return None;
        }
        if !kids.is_empty() {
            row["children"] = J::Array(kids);
        }
        Some(row)
    };
    rows.into_iter().filter_map(keep).collect()
}

/// CSV file for Excel (R14.13): semicolon, BOM, CRLF, as `csv` in web/core.js. `rows`: flat, as shown.
pub fn csv(rows: &[J], columns: &[&J], titles: &[String]) -> String {
    let number = regex::Regex::new(r"^-[0-9]+([.,][0-9]+)?$").expect("fixed pattern");
    let cell = |mut s: String| {
        // text that a spreadsheet would run as a formula; numbers like -5 stay numbers
        if s.starts_with(['=', '+', '-', '@']) && !number.is_match(&s) {
            s.insert(0, '\'');
        }
        if s.contains([';', '"', '\r', '\n']) { format!("\"{}\"", s.replace('"', "\"\"")) } else { s }
    };
    let mut lines = vec![titles.iter().cloned().map(&cell).collect::<Vec<String>>()];
    for row in rows {
        lines.push(
            columns
                .iter()
                .map(|c| match cell_value(c, row) {
                    v if c["edit"] == "checkbox" => (if truthy(v) { "1" } else { "0" }).to_string(),
                    Some(v) if v.is_number() => v.to_string(),
                    v => cell(cell_text(c, v)),
                })
                .collect(),
        );
    }
    let body: String = lines.iter().map(|l| format!("{}\r\n", l.join(";"))).collect();
    format!("\u{feff}{body}")
}

/// A piece of inline text of `richtext`: bold, italic, code or a link (http/https only).
#[derive(Debug, PartialEq, Default)]
pub struct Part {
    pub t: String,
    pub b: bool,
    pub i: bool,
    pub code: bool,
    pub href: Option<String>,
}

/// A block of `richtext`: kind "h1".."h3" or "p" with `parts`, or "ul" with `items`.
#[derive(Debug, PartialEq)]
pub struct Block {
    pub kind: String,
    pub parts: Vec<Part>,
    pub items: Vec<Vec<Part>>,
}

/// The Markdown subset of `markdown` in web/core.js (R3.54), with the same results.
// shortcut: headings, paragraphs, lists, bold, italic, code, links only, as in the web.
pub fn markdown(src: &str) -> Vec<Block> {
    let head = regex::Regex::new(r"^(#{1,3})\s+(.*)$").expect("fixed pattern");
    let item = regex::Regex::new(r"^\s*[-*]\s+(.*)$").expect("fixed pattern");
    let mut blocks: Vec<Block> = Vec::new();
    let mut para: Vec<&str> = Vec::new();
    fn flush(para: &mut Vec<&str>, blocks: &mut Vec<Block>) {
        if !para.is_empty() {
            blocks.push(Block { kind: "p".into(), parts: inline(&para.join(" ")), items: Vec::new() });
        }
        para.clear();
    }
    for line in src.split('\n') {
        if let Some(h) = head.captures(line) {
            flush(&mut para, &mut blocks);
            blocks.push(Block { kind: format!("h{}", h[1].len()), parts: inline(&h[2]), items: Vec::new() });
        } else if let Some(li) = item.captures(line) {
            flush(&mut para, &mut blocks);
            match blocks.last_mut() {
                Some(last) if last.kind == "ul" => last.items.push(inline(&li[1])),
                _ => blocks.push(Block { kind: "ul".into(), parts: Vec::new(), items: vec![inline(&li[1])] }),
            }
        } else if line.trim().is_empty() {
            flush(&mut para, &mut blocks);
        } else {
            para.push(line.trim());
        }
    }
    flush(&mut para, &mut blocks);
    blocks
}

fn inline(s: &str) -> Vec<Part> {
    let re = regex::Regex::new(r"\*\*(.+?)\*\*|\*(.+?)\*|`(.+?)`|\[(.+?)\]\((https?://[^\s)]+)\)").expect("fixed pattern");
    let mut parts = Vec::new();
    let mut pos = 0;
    for m in re.captures_iter(s) {
        let all = m.get(0).expect("whole match");
        if all.start() > pos {
            parts.push(Part { t: s[pos..all.start()].into(), ..Default::default() });
        }
        parts.push(match (m.get(1), m.get(2), m.get(3)) {
            (Some(t), _, _) => Part { t: t.as_str().into(), b: true, ..Default::default() },
            (_, Some(t), _) => Part { t: t.as_str().into(), i: true, ..Default::default() },
            (_, _, Some(t)) => Part { t: t.as_str().into(), code: true, ..Default::default() },
            _ => Part { t: m[4].into(), href: Some(m[5].into()), ..Default::default() },
        });
        pos = all.end();
    }
    if pos < s.len() {
        parts.push(Part { t: s[pos..].into(), ..Default::default() });
    }
    parts
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn get_walks_objects_and_lists() {
        let s = json!({"a": {"b": [10, {"c": 3}]}, "n": null});
        assert_eq!(get(&s, "a.b.1.c"), Some(&json!(3)));
        assert_eq!(get(&s, "n"), Some(&J::Null));
        assert_eq!(get(&s, "a.x"), None);
        assert_eq!(get(&s, "a.b.7"), None);
        assert_eq!(get(&s, "a.b.0.c"), None);
    }

    #[test]
    fn patch_sets_creates_and_removes() {
        let mut s = json!({"list": [1, 2, 3], "o": {"k": 1}, "x": 5});
        apply_patch(&mut s, &[
            json!({"path": "a.b.c", "value": 1}),
            json!({"path": "x.y", "value": true}),
            json!({"path": "list.1", "value": 20}),
            json!({"path": "list.0", "remove": true}),
            json!({"path": "o.k", "remove": true}),
            json!({"path": "gone.k", "remove": true}),
        ]);
        assert_eq!(s, json!({"list": [20, 3], "o": {}, "x": {"y": true}, "a": {"b": {"c": 1}}, "gone": {}}));
    }

    #[test]
    fn text_translates_then_fills_placeholders() {
        let i18n = json!({"hi": "Hallo {user.name}!"});
        let s = json!({"user": {"name": "Bernd"}, "n": 3, "f": false});
        assert_eq!(text("@hi", &i18n, &s), "Hallo Bernd!");
        assert_eq!(text("@missing", &i18n, &s), "missing");
        assert_eq!(text("{n} of {nothing}, {f}", &i18n, &s), "3 of , false");
        assert_eq!(text("a {not a path} {", &i18n, &s), "a {not a path} {");
        assert_eq!(text("ä{n}ö", &i18n, &s), "ä3ö");
    }

    #[test]
    fn conditions() {
        let s = json!({"on": true, "zero": 0, "empty": [], "name": "x", "kind": "server", "n": 1.0});
        assert!(cond(None, &s));
        assert!(!cond(Some(&json!(false)), &s));
        assert!(cond(Some(&json!("{on}")), &s));
        assert!(cond(Some(&json!("{!zero}")), &s));
        assert!(!cond(Some(&json!("{empty}")), &s));
        assert!(!cond(Some(&json!("{missing}")), &s));
        assert!(cond(Some(&json!({"path": "kind", "eq": "server"})), &s));
        assert!(!cond(Some(&json!({"path": "kind", "ne": "server"})), &s));
        assert!(cond(Some(&json!({"path": "missing", "eq": null})), &s));
        assert!(cond(Some(&json!({"path": "n", "eq": 1})), &s));
        assert!(cond(Some(&json!({"path": "name"})), &s));
    }

    #[test]
    fn input_values_and_validation() {
        let number = json!({"kind": "number", "min": 1, "max": 10, "required": true});
        assert_eq!(typed(&number, "7"), json!(7));
        assert_eq!(typed(&number, "2.5"), json!(2.5));
        assert_eq!(typed(&number, "2,5"), json!(2.5));
        assert_eq!(typed(&number, "1.240,50"), json!("1.240,50"));
        assert_eq!(typed(&number, ""), J::Null);
        assert_eq!(typed(&number, "abc"), json!("abc"));
        assert!(valid(&number, &json!(7)));
        assert!(!valid(&number, &json!(11)));
        assert!(!valid(&number, &J::Null));
        assert!(!valid(&number, &json!("abc")));

        let name = json!({"min_length": 2, "max_length": 4, "pattern": "^[a-z]+$"});
        assert_eq!(typed(&name, "7"), json!("7"));
        assert!(valid(&name, &json!("")));
        assert!(valid(&name, &json!("abc")));
        assert!(!valid(&name, &json!("a")));
        assert!(!valid(&name, &json!("abcde")));
        assert!(!valid(&name, &json!("ab1")));
        assert!(!valid(&json!({"pattern": "("}), &json!("x")));
        assert!(valid(&json!({"max_length": 1}), &json!("ä")));
    }

    #[test]
    fn expand_makes_entry_paths_absolute() {
        let el = json!({"type": "row", "visible": {"path": ".paid", "eq": true}, "children": [
            {"type": "input", "value": "{.name}", "label": "Name {q}"},
            {"type": "checkbox", "value": "{.}", "enabled": "{!.paid}"}]});
        let out = expand(&el, "rows", 2, &[]);
        assert_eq!(out["visible"], json!({"path": "rows.2.paid", "eq": true}));
        assert_eq!(out["children"][0]["value"], "{rows.2.name}");
        assert_eq!(out["children"][0]["label"], "Name {q}");
        assert_eq!(out["children"][1]["value"], "{rows.2}");
        assert_eq!(out["children"][1]["enabled"], "{!rows.2.paid}");
        assert_eq!(out["_index"], 2);
        assert_eq!(out["children"][1]["_index"], 2);
        assert_eq!(out["_indexes"], json!([2]));
    }

    #[test]
    fn filter_as_in_the_web() {
        // same rows and expectations as the filterRows test in tests/test_core.mjs
        let cols = json!([{"key": "name"}, {"key": "tags", "badges": {"lab": "primary"}}, {"key": "on", "edit": "checkbox"}]);
        let cols: Vec<&J> = cols.as_array().unwrap().iter().collect();
        let rows = vec![
            json!({"id": 1, "name": "Größe A", "tags": ["lab", "old"], "on": true}),
            json!({"id": 2, "name": "b 12", "tags": null, "on": true, "note": "lab"}),
        ];
        let ids = |query: &str| filter_rows(rows.clone(), &cols, &words(query), false).iter().map(|r| r["id"].as_i64().unwrap()).collect::<Vec<_>>();
        assert_eq!(ids("LAB  GRÖß"), [1]);
        assert_eq!(ids("lab"), [1]);
        assert_eq!(ids("12"), [2]);
        assert!(ids("true").is_empty());
        assert_eq!(ids("a b"), [1]);
        assert_eq!(ids("  "), [1, 2]);
        let tree = vec![
            json!({"id": 1, "name": "x", "children": [{"id": 2, "name": "hit"}, {"id": 3, "name": "y"}]}),
            json!({"id": 4, "name": "hit", "children": [{"id": 5, "name": "y"}]}),
        ];
        assert_eq!(filter_rows(tree, &cols, &words("hit"), true), [
            json!({"id": 1, "name": "x", "children": [{"id": 2, "name": "hit"}]}),
            json!({"id": 4, "name": "hit"}),
        ]);
    }

    #[test]
    fn csv_as_in_the_web() {
        // as the csv test in tests/test_core.mjs; the tree is flat already here
        let cols = json!([{"key": "a"}, {"key": "on", "edit": "checkbox"}, {"key": "tags", "badges": "{colors}"}]);
        let cols: Vec<&J> = cols.as_array().unwrap().iter().collect();
        let rows = [
            json!({"a": "x;\"y\"", "on": true, "tags": ["p", "q"]}), json!({"a": "=1+1", "on": false}), json!({"a": -5, "tags": "@me"}),
            json!({"a": "-5,2"}), json!({"a": "-5+cmd"}), json!({"a": "+49 1"}), json!({"a": "l1\nl2"}), json!({"a": null}),
        ];
        let want = ["\u{feff}A;'-B;\"C;D\"", "\"x;\"\"y\"\"\";1;p, q", "'=1+1;0;", "-5;0;'@me", "-5,2;0;", "'-5+cmd;0;", "'+49 1;0;", "\"l1\nl2\";0;", ";0;", ""];
        assert_eq!(csv(&rows, &cols, &["A".into(), "-B".into(), "C;D".into()]), want.join("\r\n"));
    }

    #[test]
    fn markdown_as_in_the_web() {
        // same input and expectations as the markdown test in tests/test_core.mjs
        let blocks = markdown("# Title\n\nSome **bold** and *it* and `code`.\nsame paragraph\n\n- one\n- [two](https://example.org)\n");
        assert_eq!(blocks.iter().map(|b| b.kind.as_str()).collect::<Vec<_>>(), ["h1", "p", "ul"]);
        let p = |t: &str| Part { t: t.into(), ..Default::default() };
        assert_eq!(blocks[1].parts, [
            p("Some "), Part { b: true, ..p("bold") }, p(" and "), Part { i: true, ..p("it") }, p(" and "),
            Part { code: true, ..p("code") }, p(". same paragraph"),
        ]);
        assert_eq!(blocks[2].items, [vec![p("one")], vec![Part { href: Some("https://example.org".into()), ..p("two") }]]);
        let evil = markdown("[x](javascript:alert(1)) <img src=x onerror=alert(1)>");
        assert!(evil.iter().all(|b| b.parts.iter().all(|p| p.href.is_none()))); // stays plain text
        assert_eq!(markdown("ä *ö*")[0].parts[1], Part { i: true, ..p("ö") });
    }

    #[test]
    fn expand_leaves_an_inner_repeat_pattern_alone() {
        let el = json!({"type": "column", "children": [
            {"type": "repeat", "items": "{.phones}", "children": [{"type": "input", "value": "{.number}"}]}]});
        let out = expand(&el, "contacts", 1, &[]);
        let inner = &out["children"][0];
        assert_eq!(inner["items"], "{contacts.1.phones}");
        assert_eq!(inner["children"][0]["value"], "{.number}");
        let entry = expand(&inner["children"][0], "contacts.1.phones", 0, inner["_indexes"].as_array().unwrap());
        assert_eq!(entry["value"], "{contacts.1.phones.0.number}");
        assert_eq!(entry["_indexes"], json!([1, 0]));
    }
}
