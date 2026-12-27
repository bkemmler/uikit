//! Renderer rules without any window (docs/protocol.md, "Resolving texts and bindings").
//! Must behave like web/core.js; the tests below mirror tests/test_core.mjs.
use serde_json::Value as J;
use std::sync::LazyLock;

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

/// How each region writes dates and numbers (R14.52), from the file of the web renderer.
static REGIONS: LazyLock<J> = LazyLock::new(|| {
    let file = include_str!("../../web/regions.js");
    let (_, json) = file.rsplit_once("export default").expect("web/regions.js exports the regions");
    serde_json::from_str(json).expect("web/regions.js holds JSON")
});

/// Region code -> its entry in web/regions.js, as `region` in web/core.js. The country counts: en-DE is Germany.
/// "de" alone is Germany too, "en" alone and every country that is not listed are ISO.
pub fn region(code: &str) -> &'static J {
    let all: &'static J = &REGIONS;
    let country = code.rsplit_once('-').map_or_else(|| code.to_uppercase(), |(_, c)| c.to_string());
    let same = || all.as_object()?.iter().find(|(k, _)| k.ends_with(&format!("-{country}"))).map(|(_, r)| r);
    all.get(code).or_else(same).unwrap_or(&all["iso"])
}

type Moment = (Option<(i16, i8, i8)>, Option<(i8, i8)>);

/// Text -> the date and the time it has; None if it is neither. With a time zone: local time (`zone`).
fn moment(raw: &str, zone: impl Fn() -> jiff::tz::TimeZone) -> Option<Moment> {
    static FORM: LazyLock<regex::Regex> = LazyLock::new(|| {
        let clock = r"([01][0-9]|2[0-3]):([0-5][0-9])(?::[0-5][0-9](?:\.[0-9]+)?)?";
        let zone = "(Z|[+-](?:[01][0-9]|2[0-3]):?[0-5][0-9])";
        regex::Regex::new(&format!(r"^(?:{clock}|([0-9]{{4}})-([0-9]{{2}})-([0-9]{{2}})(?:[T ]{clock} ?{zone}?)?)$")).expect("fixed pattern")
    });
    let c = FORM.captures(raw)?;
    let digits = |i: usize| c.get(i).and_then(|m| m.as_str().parse::<i8>().ok());
    if let (Some(h), Some(m)) = (digits(1), digits(2)) {
        return Some((None, Some((h, m))));
    }
    let date = jiff::civil::Date::new(c[3].parse().ok()?, digits(4)?, digits(5)?).ok()?;
    if let Some(offset) = c.get(8) {
        let mut offset = offset.as_str().to_string();
        if offset.len() == 5 {
            offset.insert(3, ':');
        }
        let at: jiff::Timestamp = format!("{}-{}-{}T{}:{}:00{offset}", &c[3], &c[4], &c[5], &c[6], &c[7]).parse().ok()?;
        let at = at.to_zoned_datetime(zone());
        return Some((Some((at.year(), at.month(), at.day())), Some((at.hour(), at.minute()))));
    }
    Some((Some((date.year(), date.month(), date.day())), digits(6).zip(digits(7))))
}

/// Rounds the written digits, not the binary number, so that web and native agree and 1.005 becomes 1.01.
fn number(v: Option<&J>, digits: Option<usize>, region: &J, grouped: bool) -> String {
    static FORM: LazyLock<regex::Regex> = LazyLock::new(|| regex::Regex::new(r"^(-?)0*([0-9]+)(?:\.([0-9]*))?$").expect("fixed pattern"));
    let raw = match v.filter(|v| v.is_f64()).and_then(J::as_f64) {
        Some(f) if f != 0.0 && f.abs() < 1e-6 => format!("{f:.20}").trim_end_matches('0').to_string(),
        Some(f) if f.abs() < 1e21 => f.to_string(),
        _ => show(v),
    };
    let Some(c) = FORM.captures(&raw) else { return raw };
    let (mut whole, mut part) = (c[2].to_string(), c.get(3).map_or("", |m| m.as_str()).to_string());
    if let Some(d) = digits {
        let up = part.as_bytes().get(d).is_some_and(|b| *b >= b'5');
        let kept: String = part.chars().chain(std::iter::repeat('0')).take(d).collect();
        let Ok(n) = format!("{whole}{kept}").parse::<u128>() else { return raw };
        let all = format!("{:0>1$}", n + u128::from(up), d + 1);
        let (w, p) = all.split_at(all.len() - d);
        (whole, part) = (w.to_string(), p.to_string());
    }
    let zero = whole.chars().chain(part.chars()).all(|c| c == '0');
    let mut out = if zero { String::new() } else { c[1].to_string() };
    for (i, digit) in whole.chars().enumerate() {
        if grouped && i > 0 && (whole.len() - i) % 3 == 0 {
            out.push_str(region["group"].as_str().unwrap_or(""));
        }
        out.push(digit);
    }
    if !part.is_empty() {
        out.push_str(region["decimal"].as_str().unwrap_or("."));
        out.push_str(&part);
    }
    out
}

fn is_format(s: &str) -> bool {
    matches!(s, "date" | "time" | "datetime" | "number")
        || s.strip_prefix("number:").is_some_and(|d| matches!(d.as_bytes(), [b'0'..=b'6']))
}

/// Value -> text as the region writes it, as `format` in web/core.js. `kind`: date, time, datetime, number, number:0 to
/// number:6; without it, and for a value that is no date or number, the value as it is. `grouped`: with
/// separators for thousands.
pub fn format(v: Option<&J>, kind: Option<&str>, region: &J, grouped: bool) -> String {
    format_in(v, kind, region, grouped, jiff::tz::TimeZone::system)
}

fn format_in(v: Option<&J>, kind: Option<&str>, region: &J, grouped: bool, zone: impl Fn() -> jiff::tz::TimeZone) -> String {
    let Some(kind) = kind else { return show(v) };
    if let Some(rest) = kind.strip_prefix("number") {
        return number(v, rest.strip_prefix(':').and_then(|d| d.parse().ok()), region, grouped);
    }
    let raw = show(v);
    let Some((date, time)) = moment(&raw, zone) else { return raw };
    let form = |key: &str| region[key].as_str().unwrap_or("").to_string();
    let date = date.filter(|_| kind != "time").map(|(y, m, d)| {
        form("date").replace("YYYY", &format!("{y:04}")).replace("MM", &format!("{m:02}")).replace("DD", &format!("{d:02}"))
    });
    let time = time.filter(|_| kind != "date").map(|(h, m)| {
        let twelve = if h % 12 == 0 { 12 } else { h % 12 };
        let time = form("time").replace("HH", &format!("{h:02}")).replace('h', &twelve.to_string()).replace("mm", &format!("{m:02}"));
        time.replace('A', if h < 12 { "AM" } else { "PM" })
    });
    match (date, time) {
        (Some(date), Some(time)) => format!("{date} {time}"),
        (Some(date), None) => date,
        (None, Some(time)) if kind == "time" => time,
        _ => raw,
    }
}

/// Text property -> shown string: "@key" is translated, then {path} and {path|format} placeholders are filled.
pub fn text(s: &str, i18n: &J, state: &J, region: &J) -> String {
    let translated = match s.strip_prefix('@') {
        Some(key) => i18n[key].as_str().unwrap_or(key),
        None => s,
    };
    let mut out = String::new();
    let mut rest = translated;
    while let Some(start) = rest.find('{') {
        out.push_str(&rest[..start]);
        let after = &rest[start + 1..];
        let name = after.find('}').map(|end| {
            let inner = after[..end].strip_prefix('!').unwrap_or(&after[..end]);
            let (path, kind) = inner.split_once('|').map_or((inner, None), |(path, kind)| (path, Some(kind)));
            (end, path, kind)
        });
        match name {
            Some((end, path, kind)) if is_path(path) && kind.is_none_or(is_format) => {
                out.push_str(&format(get(state, path), kind, region, true));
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

/// The kind of an input whose text follows the region (R14.53): date, time, datetime or number.
pub fn regional(el: &J) -> Option<&str> {
    el["kind"].as_str().filter(|k| matches!(*k, "date" | "time" | "datetime" | "number"))
}

/// Value -> text of an input field, for those kinds as the region writes it, without separators for thousands.
pub fn entry(el: &J, value: Option<&J>, region: &J) -> String {
    format(value, regional(el), region, false)
}

/// As `typedDate` in web/core.js: day and month also with one digit, the year with two (50 to 99: 19xx), or ISO.
fn typed_date(s: &str, region: &J) -> Option<String> {
    let iso = s.len() > 4 && s.as_bytes()[..4].iter().all(u8::is_ascii_digit) && s.as_bytes()[4] == b'-';
    let form = if iso { "YYYY-MM-DD" } else { region["date"].as_str()? };
    let sep = form.chars().find(|c| !c.is_ascii_alphabetic())?;
    let parts: Vec<&str> = s.split(sep).collect();
    if parts.len() != 3 || !parts.iter().all(|p| p.bytes().all(|b| b.is_ascii_digit())) {
        return None;
    }
    let at = |letter: char| form.split(sep).position(|p| p.starts_with(letter)).map(|i| parts[i]);
    let (y, m, d) = (at('Y')?, at('M')?, at('D')?);
    if !(1..=2).contains(&m.len()) || !(1..=2).contains(&d.len()) {
        return None;
    }
    let year = match y.len() {
        4 => y.to_string(),
        // 26-12-26: which one is the year?
        2 if !form.starts_with('Y') => format!("{}{y}", if y < "50" { "20" } else { "19" }),
        _ => return None,
    };
    let date = format!("{year}-{m:0>2}-{d:0>2}");
    moment(&date, jiff::tz::TimeZone::system).map(|_| date)
}

fn typed_time(s: &str, region: &J) -> Option<String> {
    static FORM: LazyLock<regex::Regex> =
        LazyLock::new(|| regex::Regex::new(r"^([0-9]{1,2}):([0-5][0-9])(:[0-5][0-9])?(?: ?([aApP])[mM])?$").expect("fixed pattern"));
    let c = FORM.captures(s)?;
    let mut hour: u8 = c[1].parse().ok()?;
    if let Some(half) = c.get(4) {
        if !region["time"].as_str()?.contains('A') || !(1..=12).contains(&hour) {
            return None;
        }
        hour = hour % 12 + if half.as_str().eq_ignore_ascii_case("p") { 12 } else { 0 };
    }
    (hour < 24).then(|| format!("{hour:02}:{}{}", &c[2], c.get(3).map_or("", |m| m.as_str())))
}

fn typed_number(s: &str, region: &J) -> Option<J> {
    let same: &[char] = match region["group"].as_str().unwrap_or("") {
        "" => &[],
        "." => &['.'],
        "," => &[','],
        "\u{2019}" => &['\'', '\u{2019}'],
        _ => &[' ', '\u{a0}', '\u{202f}'],
    };
    let (sign, rest) = s.strip_prefix('-').map_or(("", s), |rest| ("-", rest));
    let decimal = region["decimal"].as_str().unwrap_or(".");
    let (whole, part) = rest.split_once(decimal).map_or((rest, None), |(w, p)| (w, Some(p)));
    let groups: Vec<&str> = whole.split(|c: char| same.contains(&c)).collect();
    let digits = |t: &str| t.bytes().all(|b| b.is_ascii_digit());
    // 0.125 has no separator for thousands but the wrong decimal sign
    let first = (1..=3).contains(&groups[0].len()) && !groups[0].starts_with('0');
    let fits = groups.len() == 1 || (first && groups[1..].iter().all(|g| g.len() == 3));
    if !fits || !groups.iter().all(|g| digits(g)) || !digits(part.unwrap_or("")) || (whole.is_empty() && part.unwrap_or("").is_empty()) {
        return None;
    }
    let whole = groups.concat();
    match (part.unwrap_or(""), format!("{sign}{whole}").parse::<i64>()) {
        ("", Ok(i)) => Some(J::from(i)),
        (part, _) => format!("{sign}{whole}.{part}0").parse::<f64>().ok().filter(|f| f.is_finite()).map(J::from),
    }
}

/// Text of an input field -> its neutral value, as `typed` in web/core.js; None: that is no date, time or number.
/// `old`: the value in the state. As long as its text stands there it stays as it is, with its seconds and time zone.
pub fn typed(el: &J, s: &str, region: &J, old: Option<&J>) -> Option<J> {
    let Some(kind) = regional(el) else { return Some(J::String(s.to_string())) };
    let s = s.trim();
    if s.is_empty() {
        return Some(if kind == "number" { J::Null } else { J::String(String::new()) });
    }
    if let Some(old) = old.filter(|old| entry(el, Some(old), region) == s) {
        let fits = match (kind, moment(&show(Some(old)), jiff::tz::TimeZone::system)) {
            ("number", _) => old.is_number(),
            ("date", Some((Some(_), _))) | ("time", Some((_, Some(_)))) | ("datetime", Some((Some(_), Some(_)))) => true,
            _ => false,
        };
        if fits {
            return Some(old.clone());
        }
    }
    match kind {
        "number" => typed_number(s, region),
        "date" => typed_date(s, region).map(J::String),
        "time" => typed_time(s, region).map(J::String),
        _ => {
            let (date, time) = s.split_once(|c: char| c == 'T' || c.is_whitespace())?;
            Some(J::String(format!("{}T{}", typed_date(date, region)?, typed_time(time.trim_start(), region)?)))
        }
    }
}

/// What the user should type, e.g. DD.MM.YYYY, as `hint` in web/core.js; `german`: TT.MM.JJJJ.
pub fn hint(kind: &str, region: &J, german: bool) -> String {
    let date = region["date"].as_str().unwrap_or("");
    let date = if german { date.replace('D', "T").replace('Y', "J") } else { date.to_string() };
    let time = if region["time"].as_str().is_some_and(|t| t.contains('A')) { "HH:MM AM" } else { "HH:MM" };
    match kind {
        "date" => date,
        "time" => time.to_string(),
        "datetime" => format!("{date} {time}"),
        _ => number(Some(&J::from(1234.5)), None, region, false),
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
            let re = regex::Regex::new(r"\{(!?)(\.[A-Za-z0-9_.]*)(\|[a-z0-6:]+)?\}").expect("fixed pattern");
            let full = |c: &regex::Captures| format!("{{{}{}{}}}", &c[1], abs(&c[2]), c.get(3).map_or("", |m| m.as_str()));
            J::String(re.replace_all(s, full).into_owned())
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
fn cell_text(column: &J, v: Option<&J>, region: &J, grouped: bool) -> String {
    if column["badges"].is_null() {
        return format(v, column["format"].as_str(), region, grouped);
    }
    crate::badges(v, &J::Null).into_iter().map(|(text, _)| text).collect::<Vec<_>>().join(", ")
}

/// A column with edit select brings its options as `names` ([{value, label}], labels resolved): the label counts.
fn cell_value<'a>(column: &'a J, row: &'a J) -> Option<&'a J> {
    let v = row.get(column["key"].as_str()?)?;
    let name = column["names"].as_array().and_then(|all| all.iter().find(|o| same(&o["value"], v)));
    Some(name.map_or(v, |o| &o["label"]))
}

/// The words a table's `filter` looks for (R14.12); none: nothing is filtered.
pub fn words(query: &str) -> Vec<String> {
    query.to_lowercase().split_whitespace().map(String::from).collect()
}

/// Rows in which every word occurs in some of the (visible) columns; in a tree also the rows above
/// them, as `filterRows` in web/core.js.
pub fn filter_rows(rows: Vec<J>, columns: &[&J], words: &[String], tree: bool, region: &J) -> Vec<J> {
    if words.is_empty() {
        return rows;
    }
    let keep = |mut row: J| {
        let kids = match row.as_object_mut().filter(|_| tree).and_then(|o| o.remove("children")) {
            Some(J::Array(kids)) => filter_rows(kids, columns, words, tree, region),
            _ => Vec::new(),
        };
        let searched = columns.iter().filter(|c| c["edit"] != "checkbox");
        let texts: Vec<String> = searched.map(|c| cell_text(c, cell_value(c, &row), region, true)).collect();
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
/// Columns with a format are written as the region does, but without separators for thousands, which Excel would take for text.
pub fn csv(rows: &[J], columns: &[&J], titles: &[String], region: &J) -> String {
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
                    Some(v) if v.is_number() => format(Some(v), c["format"].as_str(), region, false),
                    v => cell(cell_text(c, v, region, false)),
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
        let text = |t: &str| text(t, &i18n, &s, region("de-DE"));
        assert_eq!(text("@hi"), "Hallo Bernd!");
        assert_eq!(text("@missing"), "missing");
        assert_eq!(text("{n} of {nothing}, {f}"), "3 of , false");
        assert_eq!(text("a {not a path} {"), "a {not a path} {");
        assert_eq!(text("ä{n}ö"), "ä3ö");
    }

    #[test]
    fn format_as_in_the_web() {
        // the same examples as in tests/test_core.mjs
        let berlin = jiff::tz::TimeZone::get("Europe/Berlin").unwrap();
        let all: Vec<(J, String, String, String)> = serde_json::from_str(include_str!("../../tests/regions.json")).unwrap();
        for (value, kind, code, expected) in all {
            let shown = format_in(Some(&value), Some(&kind), region(&code), true, || berlin.clone());
            assert_eq!(shown, expected, "{value} {kind} {code}");
        }
        assert_eq!(format(Some(&json!(1234.5)), None, region("de-DE"), true), "1234.5");
    }

    #[test]
    fn formats_in_texts_entries_filter_and_csv() {
        let de = region("de-DE");
        let s = json!({"due": "2026-12-26", "price": 1234.5});
        let i18n = json!({"k": "Due {due|date}: {price|number:2} ({due})"});
        assert_eq!(text("@k", &i18n, &s, de), "Due 26.12.2026: 1.234,50 (2026-12-26)");
        assert_eq!(text("{due|day} {price|number:7}", &i18n, &s, de), "{due|day} {price|number:7}");
        let entry = expand(&json!({"type": "text", "text": "{.due|date} {.|number:2}"}), "list", 0, &[]);
        assert_eq!(entry["text"], "{list.0.due|date} {list.0|number:2}");
        let cols = json!([{"key": "due", "format": "date"}, {"key": "price", "format": "number:2"}]);
        let cols: Vec<&J> = cols.as_array().unwrap().iter().collect();
        assert_eq!(filter_rows(vec![s.clone()], &cols, &words("26.12. 1.234"), false, de).len(), 1);
        assert!(filter_rows(vec![s.clone()], &cols, &words("2026-12"), false, de).is_empty());
        let rows = [s, json!({"due": null, "price": -1234.5})];
        assert_eq!(csv(&rows, &cols, &["D".into(), "P".into()], de), "\u{feff}D;P\r\n26.12.2026;1234,50\r\n;-1234,50\r\n");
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
        let all: Vec<(String, String, String, J)> = serde_json::from_str(include_str!("../../tests/fields.json")).unwrap();
        for (text, kind, code, expected) in all {
            let value = typed(&json!({"kind": kind}), &text, region(&code), None);
            let same = value.as_ref().map_or(expected == false, |v| same(v, &expected));
            assert!(same, "{text} {kind} {code}: {value:?}");
        }
        // untouched, the value keeps what the field does not show; what is no date is not valid
        let de = region("de-DE");
        for (kind, old) in [("time", json!("08:05:30")), ("datetime", json!("2026-12-26 08:05:30.5")), ("date", json!("2026-12-26T00:00")), ("number", json!(1.25))] {
            let el = json!({"kind": kind});
            assert_eq!(typed(&el, &entry(&el, Some(&old), de), de, Some(&old)), Some(old.clone()));
        }
        assert_eq!(typed(&json!({"kind": "date"}), "soon", de, Some(&json!("soon"))), None);
        assert_eq!(typed(&json!({"kind": "datetime"}), "26.12.2026", de, Some(&json!("2026-12-26"))), None);
        assert_eq!(hint("date", de, true), "TT.MM.JJJJ");
        assert_eq!(hint("datetime", region("en-US"), false), "MM/DD/YYYY HH:MM AM");
        assert_eq!(hint("number", de, true), "1234,5");
        assert!(valid(&number, &json!(7)));
        assert!(!valid(&number, &json!(11)));
        assert!(!valid(&number, &J::Null));
        assert!(!valid(&number, &json!("abc")));

        let name = json!({"min_length": 2, "max_length": 4, "pattern": "^[a-z]+$"});
        assert_eq!(typed(&name, "7", de, None), Some(json!("7")));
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
        let ids = |query: &str| filter_rows(rows.clone(), &cols, &words(query), false, region("")).iter().map(|r| r["id"].as_i64().unwrap()).collect::<Vec<_>>();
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
        assert_eq!(filter_rows(tree, &cols, &words("hit"), true, region("")), [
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
        assert_eq!(csv(&rows, &cols, &["A".into(), "-B".into(), "C;D".into()], region("")), want.join("\r\n"));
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
