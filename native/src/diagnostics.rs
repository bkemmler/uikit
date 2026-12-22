//! Diagnostics recording (R14.17), the same file as `web/diagnostics.js` writes: how fast the
//! renderer is and which errors it has. Nothing of the application may get into that file. So
//! nothing is copied here: only numbers and words from the lists below are written, and whatever
//! is not in a list becomes "other".
use serde_json::{json, Value as J};
use std::cell::{Cell, RefCell};
use std::collections::BTreeMap;
use std::time::{Duration, Instant};

/// "entry" is one of a menu, "submit" is Enter in an input.
const TYPES: &[&str] = &[
    "window", "row", "column", "grid", "tabs", "tab", "split", "text", "input", "select", "checkbox", "switch",
    "button", "stat", "progress", "table", "tree", "menu", "toolbar", "dialog", "statusbar", "image", "tray",
    "repeat", "richtext", "chart", "embed", "entry", "submit",
];
const MESSAGES:&[&str] = &["init", "patch", "rows", "notify", "focus", "download", "message", "choose_file", "window", "close", "error"];
const CODES: &[&str] = &["protocol_mismatch", "bad_token", "logged_out", "bad_message", "unknown_type", "web_only", "template_invalid"];
const INPUTS: &[&str] = &["input", "select", "checkbox", "switch"];
const MAX_TIME: Duration = Duration::from_secs(600);
const MAX_ENTRIES: usize = 20_000;
/// A message later than this is no answer to a click.
const MAX_WAIT: Duration = Duration::from_secs(10);

fn pick(list: &[&'static str], word: &str) -> &'static str {
    list.iter().find(|w| **w == word).copied().unwrap_or("other")
}

fn ms(d: Duration) -> f64 {
    (d.as_secs_f64() * 10_000.0).round() / 10.0
}

/// Gives elements and entries running numbers: the only way to name them without their id or
/// text. An entry of a `repeat` keeps the number from its pattern, `rules::expand` copies it.
/// Returns the number of elements.
pub fn number(root: &mut J) -> u64 {
    fn list(items: &mut J, entries: &mut u64) {
        for it in items.as_array_mut().into_iter().flatten() {
            it["_no"] = json!(*entries);
            *entries += 1;
            if it["items"].is_array() {
                list(&mut it["items"], entries);
            }
        }
    }
    fn walk(el: &mut J, elements: &mut u64, entries: &mut u64) {
        el["_no"] = json!(*elements);
        *elements += 1;
        for key in ["items", "context_menu"] {
            if el[key].is_array() {
                list(&mut el[key], entries);
            }
        }
        if let Some(children) = el.get_mut("children").and_then(J::as_array_mut) {
            for child in children {
                walk(child, elements, entries);
            }
        }
    }
    let mut elements = 0;
    walk(root, &mut elements, &mut 0);
    elements
}

/// What waits for being drawn.
enum Waiting {
    Entry(usize),
    Input(u64),
}

struct Typing {
    no: u64,
    at: Instant,
    answered: bool,
}

struct Run {
    start: Instant,
    entries: Vec<J>,
    /// Type and longest reaction of each input used.
    inputs: BTreeMap<u64, (&'static str, f64)>,
    typing: Option<Typing>,
    action: Option<(usize, Instant)>,
    /// With the number of frames to go: a click changes what the next frame draws.
    waiting: Vec<(u8, Instant, Waiting)>,
    longest_frame: f64,
}

impl Run {
    fn full(&self) -> bool {
        self.entries.len() >= MAX_ENTRIES || self.start.elapsed() >= MAX_TIME
    }

    fn add(&mut self, mut entry: J) -> usize {
        entry["t"] = json!(ms(self.start.elapsed()));
        self.entries.push(entry);
        self.entries.len() - 1
    }

    /// What belongs to entering a value is not listed: up to the first answer and for one second.
    fn typing(&self) -> bool {
        self.typing.as_ref().is_some_and(|t| !t.answered || t.at.elapsed() < Duration::from_secs(1))
    }
}

/// A message being handled.
pub struct Arrived {
    start: Instant,
    entry: J,
}

pub struct Recorder {
    /// Start of the program, and the times of the last window build since then, always kept.
    pub origin: Cell<Instant>,
    times: RefCell<J>,
    pub elements: Cell<u64>,
    size: Cell<[f32; 2]>,
    run: RefCell<Option<Run>>,
}

impl Recorder {
    pub fn new() -> Self {
        Recorder {
            origin: Cell::new(Instant::now()),
            times: RefCell::new(json!({})),
            elements: Cell::new(0),
            size: Cell::new([0.0; 2]),
            run: RefCell::new(None),
        }
    }

    /// Notes a time of the window build.
    pub fn mark(&self, what: &'static str, at: Instant) {
        let mut times = self.times.borrow_mut();
        times[what] = json!(ms(at.saturating_duration_since(self.origin.get())));
        if what == "built" {
            times["shown"] = J::Null; // comes with the next frame
        }
    }

    /// None: nothing is recorded; otherwise whether a limit was reached.
    pub fn running(&self) -> Option<bool> {
        self.run.borrow().as_ref().map(Run::full)
    }

    pub fn start(&self) {
        *self.run.borrow_mut() = Some(Run {
            start: Instant::now(),
            entries: Vec::new(),
            inputs: BTreeMap::new(),
            typing: None,
            action: None,
            waiting: Vec::new(),
            longest_frame: 0.0,
        });
    }

    pub fn stop(&self) {
        *self.run.borrow_mut() = None;
    }

    /// The user did something. `edit`: a value was entered. Of that only the element and its longest
    /// reaction are kept, no single times and no count: they would tell how somebody types a password.
    pub fn used(&self, what: &str, no: &J, edit: bool) {
        let mut run = self.run.borrow_mut();
        let Some(run) = run.as_mut().filter(|r| !r.full()) else { return };
        let (what, no, at) = (pick(TYPES, what), no.as_u64().unwrap_or(0), Instant::now());
        if edit || INPUTS.contains(&what) {
            run.inputs.entry(no).or_insert((what, 0.0));
            if !run.typing.as_ref().is_some_and(|t| !t.answered && t.no == no && t.at.elapsed() < MAX_WAIT) {
                run.typing = Some(Typing { no, at, answered: false });
            }
            run.action = None;
            return;
        }
        run.typing = None;
        let i = run.add(json!({"kind": "action", "element": what, "no": no}));
        run.action = Some((i, at));
        run.waiting.push((2, at, Waiting::Entry(i)));
    }

    /// A message arrived; hand the result to `handled` afterwards. "own" are the window's own
    /// values that `Rt::change` puts behind held messages.
    pub fn arrived(&self, msg: &J, size: usize) -> Option<Arrived> {
        if self.running() != Some(false) || msg["own"] == true {
            return None;
        }
        let what = pick(MESSAGES, msg["type"].as_str().unwrap_or(""));
        // whole kilobytes: the exact size would tell the length of a value just entered
        let mut entry = json!({"kind": "message", "type": what, "kb": size.div_ceil(1024)});
        if let Some(rows) = msg["rows"].as_array() {
            entry["rows"] = json!(rows.len());
        }
        if what == "error" {
            entry["code"] = json!(pick(CODES, msg["code"].as_str().unwrap_or("")));
        }
        Some(Arrived { start: Instant::now(), entry })
    }

    pub fn handled(&self, arrived: Option<Arrived>) {
        let mut run = self.run.borrow_mut();
        let (Some(run), Some(Arrived { start, mut entry })) = (run.as_mut(), arrived) else { return };
        if run.typing() {
            if let Some(t) = run.typing.as_mut().filter(|t| !t.answered) {
                t.answered = true;
                if start.saturating_duration_since(t.at) < MAX_WAIT {
                    run.waiting.push((1, t.at, Waiting::Input(t.no)));
                }
            }
            return;
        }
        entry["ms"] = json!(ms(start.elapsed()));
        let i = run.add(entry);
        run.waiting.push((1, start, Waiting::Entry(i)));
        if let Some((action, at)) = run.action.take() {
            let wait = start.saturating_duration_since(at);
            if wait < MAX_WAIT {
                run.entries[action]["answer_ms"] = json!(ms(wait));
            }
        }
    }

    pub fn requested(&self) {
        if let Some(run) = self.run.borrow_mut().as_mut().filter(|r| !r.full() && !r.typing()) {
            run.add(json!({"kind": "rows_request"}));
        }
    }

    /// A frame begun at `start` is drawn; true: another one is needed to measure a reaction.
    pub fn drawn(&self, start: Instant, size: [f32; 2]) -> bool {
        self.size.set(size);
        let fresh = self.times.borrow()["shown"].is_null();
        if fresh {
            self.mark("shown", Instant::now());
        }
        let mut run = self.run.borrow_mut();
        let Some(run) = run.as_mut() else { return false };
        // shortcut: a save dialog opened in the frame counts too; leave it out when that ever misleads
        run.longest_frame = run.longest_frame.max(ms(start.elapsed()));
        for (frames, at, what) in std::mem::take(&mut run.waiting) {
            if frames > 1 {
                run.waiting.push((frames - 1, at, what));
                continue;
            }
            let time = ms(at.elapsed());
            match what {
                Waiting::Entry(i) => run.entries[i]["drawn_ms"] = json!(time),
                Waiting::Input(no) => {
                    if let Some(input) = run.inputs.get_mut(&no) {
                        input.1 = input.1.max(time);
                    }
                }
            }
        }
        !run.waiting.is_empty()
    }

    /// The text of the file; `tables`: (number, rows, columns).
    pub fn file(&self, tables: &[(u64, usize, usize)]) -> Option<String> {
        let run = self.run.borrow();
        let run = run.as_ref()?;
        let os = match std::env::consts::OS {
            "linux" => "Linux",
            "windows" => "Windows",
            "macos" => "macOS",
            _ => "other",
        };
        let [w, h] = self.size.get();
        let mut times = self.times.borrow().clone();
        times["elements"] = json!(self.elements.get());
        let head = [
            ("uikit", json!(env!("CARGO_PKG_VERSION"))),
            ("renderer", json!("native")),
            ("os", json!(os)),
            ("window", json!([w.round() as i64, h.round() as i64])),
            ("build", times),
            ("longest_frame_ms", json!(run.longest_frame)),
            ("tables", tables.iter().map(|(table, rows, columns)| json!({"table": table, "rows": rows, "columns": columns})).collect()),
            ("inputs", run.inputs.iter().map(|(no, (what, longest))| json!({"input": no, "type": what, "longest_ms": longest})).collect()),
        ];
        let head: Vec<String> = head.iter().map(|(k, v)| format!("\"{k}\": {v}")).collect();
        let entries: Vec<String> = run.entries.iter().map(J::to_string).collect();
        Some(format!("{{\n{},\n\"entries\": [\n{}\n]}}\n", head.join(",\n"), entries.join(",\n")))
    }
}
