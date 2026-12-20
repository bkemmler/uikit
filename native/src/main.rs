//! uikit native display program: shows the template of a uikit application in a Slint window.
//!
//! The application starts this program and passes its address and access token in the
//! environment (UIKIT_URL, UIKIT_TOKEN). All logic stays in the application; this program
//! only shows the template, sends changes and events and applies patches (docs/protocol.md).
//!
//! Threads: the main thread owns the window and the state (`RT`); one more thread owns the
//! socket. They talk through a channel (outgoing) and `invoke_from_event_loop` (incoming).
mod markup;
mod rules;

use markup::{Bind, Node, Src};
use serde_json::{json, Value as J};
use slint::{Model, ModelNotify, ModelRc, ModelTracker, VecModel};
use slint_interpreter::{ComponentHandle, ComponentInstance, Compiler, Struct, Value};
use std::cell::{Cell, RefCell};
use std::collections::{HashMap, HashSet};
use std::net::TcpStream;
use std::rc::Rc;
use std::sync::mpsc::{channel, Receiver, Sender, TryRecvError};
use std::time::{Duration, Instant};
use tungstenite::{Message, WebSocket};

const USAGE: &str = "uikit-native: native display program of the uikit framework.

It is started by a uikit application, not by hand. Environment:
  UIKIT_URL    address of the application, e.g. http://127.0.0.1:8123/   (required)
  UIKIT_TOKEN  access token of the application
  UIKIT_DUMP   write the generated Slint markup to this file (for error reports)

Exit codes: 0 window or application closed, 1 connection or protocol error,
2 the template cannot be shown (invalid, or it uses web-only elements).";

const PAGE: usize = 100;
/// Errors after which the program ends (docs/protocol.md).
const FATAL: &[&str] = &["protocol_mismatch", "bad_token", "template_invalid", "web_only"];

thread_local! {
    static RT: RefCell<Option<Rt>> = const { RefCell::new(None) };
}

/// Runs `f` with the state. A call that arrives while the state is in use is an echo of a
/// property this program is setting itself and is dropped.
fn with_rt(f: impl FnOnce(&mut Rt)) {
    RT.with(|cell| {
        if let Ok(mut guard) = cell.try_borrow_mut() {
            if let Some(rt) = guard.as_mut() {
                f(rt);
            }
        }
    });
}

fn item(text: &str) -> Value {
    let mut s = Struct::default();
    s.set_field("text".into(), Value::String(text.into()));
    Value::Struct(s)
}

fn list(values: Vec<Value>) -> Value {
    Value::Model(ModelRc::new(VecModel::from(values)))
}

/// JSON -> Slint: text, bool, number, list of texts, list of table rows.
fn to_value(v: &J) -> Value {
    match v {
        J::String(s) => Value::String(s.as_str().into()),
        J::Bool(b) => Value::Bool(*b),
        J::Number(n) => Value::Number(n.as_f64().unwrap_or(0.0)),
        J::Array(a) => list(
            a.iter()
                .map(|x| match x {
                    J::Array(cells) => list(cells.iter().map(|c| item(c.as_str().unwrap_or(""))).collect()),
                    other => Value::String(other.as_str().unwrap_or("").into()),
                })
                .collect(),
        ),
        _ => Value::Void,
    }
}

/// A data URL (png or jpeg, base64) -> Slint image; anything else is an empty image.
fn image_value(v: &J) -> Value {
    let s = v.as_str().unwrap_or("");
    let data = s.strip_prefix("data:image/png;base64,").or_else(|| s.strip_prefix("data:image/jpeg;base64,"));
    let decoded = data.and_then(|d| data_encoding::BASE64.decode(d.trim().as_bytes()).ok());
    match decoded.and_then(|bytes| image::load_from_memory(&bytes).ok()) {
        Some(img) => {
            let rgba = img.to_rgba8();
            let buf = slint::SharedPixelBuffer::<slint::Rgba8Pixel>::clone_from_slice(rgba.as_raw(), rgba.width(), rgba.height());
            Value::Image(slint::Image::from_rgba8(buf))
        }
        None => {
            if !s.is_empty() {
                eprintln!("uikit-native: image ignored: not a png or jpeg data URL");
            }
            Value::Image(slint::Image::default())
        }
    }
}

/// File dialog filter "*.estcase; *.txt" -> ["estcase", "txt"].
fn extensions(patterns: &str) -> Vec<String> {
    patterns
        .split(|c: char| c == ';' || c == ',' || c.is_whitespace())
        .map(|p| p.trim_start_matches('*').trim_start_matches('.').to_string())
        .filter(|p| !p.is_empty() && p != "*")
        .collect()
}

fn column_keys(el: &J) -> Vec<String> {
    let columns = el["columns"].as_array().map(Vec::as_slice).unwrap_or(&[]);
    columns.iter().map(|c| c["key"].as_str().unwrap_or("").to_string()).collect()
}

fn row_key(el: &J) -> &str {
    el["row_key"].as_str().unwrap_or("id")
}

/// Rows of a paged table: fetched from the application in pages while the user scrolls.
struct Paged {
    tx: Sender<String>,
    id: String,
    keys: Vec<String>,
    // shortcut: pages that were scrolled past stay in memory; drop far-away pages when a
    // table with millions of rows is scrolled through completely.
    pages: RefCell<HashMap<usize, Vec<J>>>,
    asked: RefCell<HashSet<usize>>,
    total: Cell<usize>,
    sort: RefCell<J>,
    notify: ModelNotify,
}

impl Paged {
    fn request(&self, offset: usize) {
        if self.asked.borrow_mut().insert(offset) {
            let mut msg = json!({"type": "rows_request", "id": self.id, "offset": offset, "count": PAGE});
            if !self.sort.borrow().is_null() {
                msg["sort"] = self.sort.borrow().clone();
            }
            let _ = self.tx.send(msg.to_string());
        }
    }

    fn row(&self, row: usize) -> Option<J> {
        self.pages.borrow().get(&(row / PAGE * PAGE)).and_then(|p| p.get(row % PAGE)).cloned()
    }

    fn clear(&self) {
        self.pages.borrow_mut().clear();
        self.asked.borrow_mut().clear();
        self.request(0);
        self.notify.reset();
    }

    fn fill(&self, msg: &J) {
        if msg["reset"] == true {
            return self.clear();
        }
        let offset = msg["offset"].as_u64().unwrap_or(0) as usize;
        if offset % PAGE != 0 || !self.asked.borrow().contains(&offset) {
            return; // only what was asked for is taken
        }
        let rows = msg["rows"].as_array().cloned().unwrap_or_default();
        let count = rows.len();
        self.pages.borrow_mut().insert(offset, rows);
        let total = msg["total"].as_u64().unwrap_or(0) as usize;
        if total != self.total.get() {
            self.total.set(total);
            self.notify.reset();
        } else {
            for i in 0..count {
                self.notify.row_changed(offset + i);
            }
        }
    }
}

impl Model for Paged {
    type Data = Value;

    fn row_count(&self) -> usize {
        self.total.get()
    }

    fn row_data(&self, row: usize) -> Option<Value> {
        if row >= self.total.get() {
            return None;
        }
        let data = self.row(row);
        if data.is_none() {
            self.request(row / PAGE * PAGE); // shown empty until the page arrives
        }
        let data = data.unwrap_or(J::Null);
        Some(list(self.keys.iter().map(|k| item(&rules::show(data.get(k)))).collect()))
    }

    fn model_tracker(&self) -> &dyn ModelTracker {
        &self.notify
    }
}

/// One built window.
struct Ui {
    inst: ComponentInstance,
    nodes: Rc<Vec<Node>>,
    binds: Vec<Bind>,
    /// What each property was last set to, so that only changes reach the window.
    cache: HashMap<String, J>,
    tables: HashMap<usize, Rc<Paged>>,
}

struct Rt {
    tx: Sender<String>,
    state: J,
    i18n: J,
    lang: String,
    ui: Option<Ui>,
    /// Selected row key of tables whose selection is not bound to the state.
    sel: HashMap<usize, J>,
    /// Local sort order of tables that are not paged: column key, descending.
    sort: HashMap<usize, (String, bool)>,
    /// Last mouse press in a table, to recognise a double click.
    press: Option<(usize, String, Instant)>,
    toast: u64,
    /// Counter of keys typed in live inputs: only the last one within 150 ms is taken over.
    live: u64,
    code: i32,
}

impl Rt {
    fn send(&self, msg: J) {
        let _ = self.tx.send(msg.to_string());
    }

    fn fatal(&mut self, code: &str, message: &str) {
        eprintln!("uikit-native: {code}: {message}");
        self.send(json!({"type": "error", "code": code, "message": message}));
        self.code = 2;
        let _ = slint_interpreter::quit_event_loop();
    }

    /// Writes a value into the state and tells the application; false if nothing changed.
    fn change(&mut self, path: &str, value: J) -> bool {
        if rules::same(rules::get(&self.state, path).unwrap_or(&J::Null), &value) {
            return false;
        }
        rules::apply_patch(&mut self.state, &[json!({"path": path, "value": value})]);
        self.send(json!({"type": "change", "path": path, "value": value}));
        true
    }

    fn event(&self, name: &J, source: &J, data: Option<J>) {
        if let Some(name) = name.as_str() {
            let mut msg = json!({"type": "event", "name": name});
            if !source.is_null() {
                msg["source"] = source.clone();
            }
            if let Some(data) = data {
                msg["data"] = data;
            }
            self.send(msg);
        }
    }

    fn set(&self, prop: &str, value: Value) {
        if let Some(ui) = &self.ui {
            if let Err(e) = ui.inst.set_property(prop, value) {
                eprintln!("uikit-native: property {prop}: {e:?}");
            }
        }
    }

    fn prop(&self, name: &str) -> Value {
        self.ui.as_ref().and_then(|ui| ui.inst.get_property(name).ok()).unwrap_or(Value::Void)
    }

    /// The options of a select as (value, label).
    fn options(&self, el: &J) -> Vec<(J, String)> {
        let list = match rules::binding(el, "options") {
            Some(path) => rules::get(&self.state, &path).cloned().unwrap_or(J::Null),
            None => el["options"].clone(),
        };
        let list = list.as_array().cloned().unwrap_or_default();
        list.iter()
            .map(|o| {
                let label = if o["label"].is_null() { rules::show(o.get("value")) } else { rules::show(o.get("label")) };
                (o["value"].clone(), rules::text(&label, &self.i18n, &self.state))
            })
            .collect()
    }

    /// The rows of a table that is not paged, in the order they are shown.
    fn rows(&self, n: usize, el: &J) -> Vec<J> {
        let mut rows = rules::binding(el, "rows")
            .and_then(|p| rules::get(&self.state, &p).and_then(J::as_array).cloned())
            .unwrap_or_default();
        if let Some((key, descending)) = self.sort.get(&n) {
            rows.sort_by(|a, b| {
                let order = match (a[key].as_f64(), b[key].as_f64()) {
                    (Some(x), Some(y)) => x.total_cmp(&y),
                    _ => rules::show(a.get(key)).cmp(&rules::show(b.get(key))),
                };
                if *descending { order.reverse() } else { order }
            });
        }
        rows
    }

    /// The key of the row at this position of a table.
    fn key_at(&self, n: usize, el: &J, row: usize) -> Option<J> {
        let data = match self.ui.as_ref().and_then(|ui| ui.tables.get(&n)) {
            Some(paged) => paged.row(row),
            None => self.rows(n, el).get(row).cloned(),
        };
        data.and_then(|d| d.get(row_key(el)).cloned())
    }

    /// The value a property should have now. Null: leave the property alone.
    fn source(&self, src: &Src, nodes: &[Node]) -> J {
        let state = &self.state;
        match src {
            Src::Text(s) => J::String(rules::text(s, &self.i18n, state)),
            Src::Cond(c) => J::Bool(rules::cond(Some(c), state)),
            Src::Str(p) => J::String(rules::show(rules::get(state, p))),
            Src::Bool(p) => J::Bool(rules::truthy(rules::get(state, p))),
            Src::Int(p) => json!(rules::get(state, p).and_then(J::as_i64).unwrap_or(0)),
            Src::Num(p) => json!(rules::get(state, p).and_then(J::as_f64).unwrap_or(-1.0)),
            Src::Labels(n) => self.options(&nodes[*n].el).into_iter().map(|(_, label)| J::String(label)).collect(),
            Src::Index(n) => {
                let el = &nodes[*n].el;
                let Some(path) = rules::binding(el, "value") else { return J::Null };
                let value = rules::get(state, &path).unwrap_or(&J::Null);
                json!(self.options(el).iter().position(|(v, _)| rules::same(v, value)).map_or(-1, |i| i as i64))
            }
            // shortcut: all rows of a table that is not paged are rebuilt when anything in
            // the state changes; use a paged table from a few thousand rows on.
            Src::Rows(n) => {
                let el = &nodes[*n].el;
                let keys = column_keys(el);
                self.rows(*n, el).iter().map(|r| keys.iter().map(|k| J::String(rules::show(r.get(k)))).collect::<J>()).collect()
            }
            Src::Row(n) => {
                let el = &nodes[*n].el;
                let Some(path) = rules::binding(el, "selected") else { return J::Null };
                let wanted = rules::get(state, &path).unwrap_or(&J::Null);
                json!(self.rows(*n, el).iter().position(|r| rules::same(&r[row_key(el)], wanted)).map_or(-1, |i| i as i64))
            }
        }
    }

    /// Brings every property of the window in line with the state.
    fn refresh(&mut self) {
        let Some(ui) = self.ui.as_ref() else { return };
        let nodes = ui.nodes.clone();
        let mut todo = Vec::new();
        let mut closed = Vec::new();
        let mut force = String::new();
        for bind in &ui.binds {
            let value = self.source(&bind.src, &ui.nodes);
            if value.is_null() || (ui.cache.get(&bind.prop) == Some(&value) && bind.prop != force) {
                continue;
            }
            if let Some(n) = bind.prop.strip_prefix('m') {
                force = format!("v{n}"); // new options: the list forgets its position, set it again
            }
            if let Some(n) = bind.prop.strip_prefix('o').and_then(|n| n.parse::<usize>().ok()) {
                if value == J::Bool(false) {
                    closed.push(n); // a dialog that closes forgets what was typed in its secret fields
                }
            }
            todo.push((bind.prop.clone(), value));
        }
        for (prop, value) in todo {
            let shown = if prop.starts_with('i') { image_value(&value) } else { to_value(&value) };
            self.set(&prop, shown);
            if let Some(ui) = self.ui.as_mut() {
                ui.cache.insert(prop, value);
            }
        }
        for n in closed {
            self.take_secrets(&nodes, n);
        }
    }

    /// The secret inputs of a window or dialog as {"secrets": {id: text}}; empties them.
    fn take_secrets(&self, nodes: &[Node], scope: usize) -> Option<J> {
        let mut secrets = serde_json::Map::new();
        for (n, node) in nodes.iter().enumerate() {
            if node.scope == scope && node.el["type"] == "input" && node.el["secret"] == true {
                let name = format!("v{n}");
                if let Value::String(text) = self.prop(&name) {
                    secrets.insert(node.el["id"].as_str().unwrap_or("").to_string(), J::String(text.to_string()));
                }
                self.set(&name, Value::String("".into()));
            }
        }
        (!secrets.is_empty()).then(|| json!({"secrets": secrets}))
    }

    /// Checks one input and shows or clears its message.
    fn check(&mut self, n: usize, el: &J) -> bool {
        let Value::String(text) = self.prop(&format!("v{n}")) else { return true };
        let off = |key: &str| el.get(key).is_some_and(|c| !rules::cond(Some(c), &self.state));
        let ok = off("visible") || off("enabled") || rules::valid(el, &rules::typed(el, text.as_str()));
        let message = match (ok, el["message"].as_str()) {
            (true, _) => String::new(),
            (false, Some(m)) => rules::text(m, &self.i18n, &self.state),
            (false, None) if self.lang == "de" => "Ungültiger Wert".to_string(),
            (false, None) => "Invalid value".to_string(),
        };
        self.set(&format!("e{n}"), Value::String(message.as_str().into()));
        ok
    }

    /// Checks all inputs of a window or dialog; all of them, so that every message shows.
    fn validate(&mut self, nodes: &[Node], scope: usize) -> bool {
        let mut ok = true;
        for (n, node) in nodes.iter().enumerate() {
            if node.scope == scope && node.el["type"] == "input" {
                ok &= self.check(n, &node.el);
            }
        }
        ok
    }

    /// Takes over what the user typed: every input whose text differs from what was set.
    fn flush(&mut self, nodes: &[Node]) {
        for (n, node) in nodes.iter().enumerate() {
            let el = &node.el;
            if el["type"] != "input" {
                continue;
            }
            let Some(path) = rules::binding(el, "value") else { continue };
            let name = format!("v{n}");
            let Value::String(text) = self.prop(&name) else { continue };
            let text = J::String(text.to_string());
            let Some(ui) = self.ui.as_mut() else { return };
            if ui.cache.get(&name) == Some(&text) {
                continue;
            }
            let value = rules::typed(el, text.as_str().unwrap_or(""));
            ui.cache.insert(name, text);
            let changed = self.change(&path, value.clone());
            self.check(n, el);
            if changed {
                self.event(&el["on_change"], &node.source, Some(json!({"value": value})));
            }
        }
    }

    /// A callback of the window: element number, kind of event, argument.
    fn on_ev(&mut self, n: i32, kind: &str, arg: &str) {
        if kind == "toast" {
            self.toast += 1;
            return self.set("toast", Value::String("".into()));
        }
        if kind == "live" {
            self.live += 1;
            let id = self.live;
            slint::Timer::single_shot(Duration::from_millis(150), move || {
                with_rt(|rt| {
                    if rt.live == id {
                        rt.on_ev(n, "change", ""); // flush takes the typed text over
                    }
                })
            });
            return;
        }
        let Some(nodes) = self.ui.as_ref().map(|ui| ui.nodes.clone()) else { return };
        let Some(node) = nodes.get(n as usize) else { return };
        let (n, el) = (n as usize, &node.el);
        self.flush(&nodes);
        // bound: the event is only sent if the value really changed (also filters echoes)
        let changed = |rt: &mut Rt, key: &str, value: &J| match rules::binding(el, key) {
            Some(path) => rt.change(&path, value.clone()),
            None => true,
        };
        match (el["type"].as_str().unwrap_or("item"), kind) {
            ("input", "submit") => {
                // without on_submit, Enter clicks the default button of the window or dialog
                let default = nodes.iter().position(|b| b.scope == node.scope && b.el["type"] == "button" && b.el["default"] == true);
                match default.filter(|_| !el["on_submit"].is_string()) {
                    // shortcut: only the button's own visible/enabled count, not those of its parents
                    Some(k) => {
                        if ["c", "d"].iter().all(|p| self.prop(&format!("{p}{k}")) != Value::Bool(false)) {
                            return self.on_ev(k as i32, "click", "");
                        }
                    }
                    None => {
                        if self.validate(&nodes, node.scope) {
                            let secrets = self.take_secrets(&nodes, node.scope);
                            self.event(&el["on_submit"], &node.source, secrets);
                        }
                    }
                }
            }
            ("button" | "stat", "click") => {
                if el["validate"] != true || self.validate(&nodes, node.scope) {
                    let secrets = self.take_secrets(&nodes, node.scope);
                    self.event(&el["on_click"], &node.source, secrets);
                }
            }
            ("item", "click") => {
                // an entry of a table's context menu acts on the row selected by the right press
                let table = nodes.get(node.scope).filter(|t| t.el["type"] == "table");
                let data = table.map(|t| {
                    let key = match rules::binding(&t.el, "selected") {
                        Some(path) => rules::get(&self.state, &path).cloned(),
                        None => self.sel.get(&node.scope).cloned(),
                    };
                    json!({"row_key": key.unwrap_or(J::Null)})
                });
                self.event(&el["on_click"], &node.source, data)
            }
            ("input" | "select", "focus") => self.event(&el["on_focus"], &node.source, None),
            ("checkbox" | "switch", "change") => {
                let value = J::Bool(self.prop(&format!("v{n}")) == Value::Bool(true));
                if changed(&mut *self,"value", &value) {
                    self.event(&el["on_change"], &node.source, Some(json!({"value": value})));
                }
            }
            ("tabs", "change") => {
                if let Value::Number(index) = self.prop(&format!("v{n}")) {
                    let value = json!(index as i64);
                    if changed(&mut *self,"value", &value) {
                        self.event(&el["on_change"], &node.source, Some(json!({"value": value})));
                    }
                }
            }
            ("select", "change") => {
                if let Value::Number(index) = self.prop(&format!("v{n}")) {
                    if let Some((value, _)) = self.options(el).into_iter().nth(index.max(0.0) as usize) {
                        if changed(&mut *self,"value", &value) {
                            self.event(&el["on_change"], &node.source, Some(json!({"value": value})));
                        }
                    }
                }
            }
            ("dialog", "close") => {
                self.take_secrets(&nodes, n);
                if changed(&mut *self,"open", &J::Bool(false)) {
                    self.event(&el["on_close"], &node.source, None);
                }
            }
            ("table", "select") => {
                if let Some(key) = arg.parse().ok().and_then(|row| self.key_at(n, el, row)) {
                    let bound = rules::binding(el, "selected");
                    let current = match &bound {
                        Some(path) => rules::get(&self.state, path).cloned(),
                        None => self.sel.get(&n).cloned(),
                    };
                    if !rules::same(&current.unwrap_or(J::Null), &key) {
                        self.sel.insert(n, key.clone());
                        if let Some(path) = bound {
                            self.change(&path, key.clone());
                        }
                        self.event(&el["on_select"], &node.source, Some(json!({"row_key": key})));
                    }
                }
            }
            ("table", "press") => {
                let double = matches!(&self.press, Some((m, row, at)) if *m == n && row == arg && at.elapsed() < Duration::from_millis(400));
                self.press = if double { None } else { Some((n, arg.to_string(), Instant::now())) };
                if double {
                    if let Some(key) = arg.parse().ok().and_then(|row| self.key_at(n, el, row)) {
                        self.event(&el["on_activate"], &node.source, Some(json!({"row_key": key})));
                    }
                }
            }
            ("table", "sort") => {
                let (column, dir) = arg.split_once(':').unwrap_or(("", "asc"));
                let column = column.parse::<usize>().ok().and_then(|i| el["columns"].get(i));
                if let Some(column) = column.filter(|c| c["sortable"] == true) {
                    let key = column["key"].as_str().unwrap_or("").to_string();
                    match self.ui.as_ref().and_then(|ui| ui.tables.get(&n)) {
                        Some(paged) => {
                            *paged.sort.borrow_mut() = json!({"key": key, "dir": dir});
                            paged.clear();
                        }
                        None => {
                            self.sort.insert(n, (key.clone(), dir == "desc"));
                        }
                    }
                    self.event(&el["on_sort"], &node.source, Some(json!({"key": key, "dir": dir})));
                }
            }
            _ => {} // ("input", "change"): flush above did the work
        }
        self.refresh();
    }

    /// Builds the window for an init message and replaces the one shown so far.
    fn build(&mut self, init: &J) -> Result<(), (&'static str, String)> {
        if init["protocol"] != 1 {
            return Err(("protocol_mismatch", format!("this program speaks protocol 1, the application {}", init["protocol"])));
        }
        let template = &init["template"];
        if template["uikit"] != 1 || template["root"]["type"] != "window" {
            return Err(("template_invalid", "not a uikit template of format 1 with a window as root".into()));
        }
        let missing = markup::unsupported(&template["root"]);
        if !missing.is_empty() {
            return Err(("web_only", format!("the native renderer cannot show: {}", missing.join(", "))));
        }
        let plan = markup::generate(template, &init["theme"], init["mode"].as_str().unwrap_or("system"));
        if let Some(path) = std::env::var_os("UIKIT_DUMP") {
            if let Err(e) = std::fs::write(&path, &plan.markup) {
                eprintln!("uikit-native: UIKIT_DUMP: {e}");
            }
        }
        let mut compiler = Compiler::default();
        compiler.set_style("fluent".into());
        let result = spin_on::spin_on(compiler.build_from_source(plan.markup, "uikit.slint".into()));
        let Some(definition) = result.component("App") else {
            // a bug of the generator, not of the template: show everything Slint says
            let report: Vec<String> = result.diagnostics().map(|d| d.to_string()).collect();
            return Err(("template_invalid", format!("generated markup does not compile (set UIKIT_DUMP to see it):\n{}", report.join("\n"))));
        };
        let inst = definition.create().map_err(|e| ("template_invalid", format!("window cannot be created: {e}")))?;
        inst.set_callback("ev", |args| {
            if let [Value::Number(n), Value::String(kind), Value::String(arg)] = args {
                let (n, kind, arg) = (*n as i32, kind.to_string(), arg.to_string());
                with_rt(|rt| rt.on_ev(n, &kind, &arg));
            }
            Value::Void
        })
        .map_err(|e| ("template_invalid", format!("callback: {e:?}")))?;

        let mut tables = HashMap::new();
        for (n, node) in plan.nodes.iter().enumerate() {
            if node.el["type"] == "table" && node.el["paged"] == true {
                let paged = Rc::new(Paged {
                    tx: self.tx.clone(),
                    id: node.el["id"].as_str().unwrap_or("").to_string(),
                    keys: column_keys(&node.el),
                    pages: RefCell::default(),
                    asked: RefCell::default(),
                    total: Cell::new(0),
                    sort: RefCell::new(J::Null),
                    notify: ModelNotify::default(),
                });
                paged.request(0);
                let _ = inst.set_property(&format!("r{n}"), Value::Model(ModelRc::from(paged.clone())));
                tables.insert(n, paged);
            }
        }

        self.state = init["state"].clone();
        self.i18n = init["i18n"].clone();
        self.lang = init["lang"].as_str().unwrap_or("en").to_string();
        self.sel.clear();
        self.sort.clear();
        let old = self.ui.replace(Ui { inst, nodes: plan.nodes, binds: plan.binds, cache: HashMap::new(), tables });
        self.refresh();
        if let Some(ui) = &self.ui {
            // shortcut: a new init (language, light/dark) opens a new window in place of the
            // old one; open dialogs come back from the state, scroll positions do not.
            if let Some(old) = &old {
                ui.inst.window().set_size(old.inst.window().size());
                ui.inst.window().set_position(old.inst.window().position());
            }
            ui.inst.show().map_err(|e| ("template_invalid", format!("window cannot be shown: {e}")))?;
        }
        if let Some(old) = old {
            let _ = old.inst.hide();
        }
        Ok(())
    }

    /// A message of the application.
    fn on_message(&mut self, text: &str) {
        let Ok(msg) = serde_json::from_str::<J>(text) else {
            return self.send(json!({"type": "error", "code": "bad_message", "message": "not JSON"}));
        };
        match msg["type"].as_str().unwrap_or("") {
            "init" => {
                if let Err((code, message)) = self.build(&msg) {
                    self.fatal(code, &message);
                }
            }
            "patch" => {
                rules::apply_patch(&mut self.state, msg["ops"].as_array().map(Vec::as_slice).unwrap_or(&[]));
                self.refresh();
            }
            "rows" => {
                if let Some(ui) = &self.ui {
                    if let Some(paged) = ui.tables.values().find(|p| msg["id"] == p.id.as_str()) {
                        paged.fill(&msg);
                    }
                }
            }
            "notify" => {
                let level = msg["level"].as_str().unwrap_or("info");
                let text = rules::text(msg["text"].as_str().unwrap_or(""), &self.i18n, &self.state);
                let index = ["info", "success", "warning", "error"].iter().position(|l| *l == level).unwrap_or(0);
                // shortcut: one message at a time, a new one replaces the one shown
                self.set("toast-level", Value::Number(index as f64));
                self.set("toast", Value::String(text.as_str().into()));
                self.toast += 1;
                let id = self.toast;
                let seconds = msg["timeout"].as_f64().unwrap_or(if level == "error" { 0.0 } else { 4.0 });
                if seconds > 0.0 {
                    slint::Timer::single_shot(Duration::from_secs_f64(seconds), move || {
                        with_rt(|rt| {
                            if rt.toast == id {
                                rt.set("toast", Value::String("".into()));
                            }
                        })
                    });
                }
            }
            "focus" => {
                // shortcut: only input fields take the focus; others are ignored until a project needs it
                let target = self.ui.as_ref().and_then(|ui| {
                    ui.nodes.iter().position(|node| node.el["type"] == "input" && node.el["id"] == msg["id"])
                });
                if let Some(n) = target {
                    let seq = match self.prop("fseq") {
                        Value::Number(s) => s + 1.0,
                        _ => 1.0,
                    };
                    self.set("fq", Value::Number(n as f64));
                    self.set("fseq", Value::Number(seq));
                }
            }
            "choose_file" => {
                // shortcut: the dialog blocks the window until it closes; switch to rfd's
                // AsyncFileDialog with slint::spawn_local if live updates must go on meanwhile.
                let mut dialog = rfd::FileDialog::new();
                for (name, patterns) in msg["filters"].as_object().into_iter().flatten() {
                    let exts = extensions(patterns.as_str().unwrap_or(""));
                    if !exts.is_empty() {
                        dialog = dialog.add_filter(name.as_str(), &exts);
                    }
                }
                if let Some(name) = msg["name"].as_str() {
                    dialog = dialog.set_file_name(name);
                }
                let path = match msg["mode"].as_str().unwrap_or("open") {
                    "save" => dialog.save_file(),
                    "folder" => dialog.pick_folder(),
                    _ => dialog.pick_file(),
                };
                let path = path.map_or(J::Null, |p| J::String(p.to_string_lossy().into_owned()));
                self.event(&msg["event"], &J::Null, Some(json!({"path": path})));
            }
            "download" => eprintln!("uikit-native: download '{}' ignored: only the web renderer saves files", rules::show(msg.get("name"))),
            "close" => {
                let _ = slint_interpreter::quit_event_loop();
            }
            "error" => {
                let code = msg["code"].as_str().unwrap_or("");
                eprintln!("uikit-native: error from the application: {code}: {}", rules::show(msg.get("message")));
                if FATAL.contains(&code) {
                    self.code = 1;
                    let _ = slint_interpreter::quit_event_loop();
                }
            }
            other => self.send(json!({"type": "error", "code": "unknown_type", "message": format!("unknown message type '{other}'")})),
        }
    }
}

/// The socket thread: sends what the window queued, hands what arrives to the window.
fn pump(mut ws: WebSocket<TcpStream>, rx: Receiver<String>) {
    use std::io::ErrorKind::{TimedOut, WouldBlock};
    loop {
        loop {
            match rx.try_recv() {
                Ok(text) => {
                    if let Err(e) = ws.send(Message::from(text)) {
                        eprintln!("uikit-native: send: {e}");
                        let _ = slint_interpreter::quit_event_loop();
                        return;
                    }
                }
                Err(TryRecvError::Empty) => break,
                Err(TryRecvError::Disconnected) => {
                    // the window is gone: say goodbye and end
                    let _ = ws.close(None);
                    let _ = ws.flush();
                    return;
                }
            }
        }
        // shortcut: waits up to 50 ms for incoming data before it sends again; use a
        // second socket handle or async I/O if that delay ever shows.
        match ws.read() {
            Ok(Message::Close(_)) => {
                let _ = slint_interpreter::quit_event_loop();
                return;
            }
            Ok(msg) if msg.is_text() => {
                let text = msg.to_text().unwrap_or("").to_string();
                let _ = slint_interpreter::invoke_from_event_loop(move || with_rt(|rt| rt.on_message(&text)));
            }
            Ok(_) => {}
            Err(tungstenite::Error::Io(e)) if matches!(e.kind(), WouldBlock | TimedOut) => {}
            Err(e) => {
                eprintln!("uikit-native: connection lost: {e}");
                let _ = slint_interpreter::quit_event_loop();
                return;
            }
        }
    }
}

/// "http://127.0.0.1:8123/" -> "127.0.0.1:8123"
fn host_of(url: &str) -> Option<&str> {
    let rest = url.strip_prefix("http://").or_else(|| url.strip_prefix("ws://"))?;
    let host = rest.split('/').next().unwrap_or("");
    (!host.is_empty()).then_some(host)
}

fn die(code: i32, message: &str) -> ! {
    eprintln!("uikit-native: {message}");
    std::process::exit(code)
}

fn main() {
    if std::env::args().len() > 1 {
        println!("{USAGE}");
        return;
    }
    let url = std::env::var("UIKIT_URL").unwrap_or_else(|_| die(1, "UIKIT_URL is not set. This program is started by a uikit application (see --help)."));
    // shortcut: no TLS, the application runs on the same machine; add it if a window ever
    // has to reach an application on another host.
    let host = host_of(&url).unwrap_or_else(|| die(1, &format!("UIKIT_URL must start with http:// or ws://, got '{url}'")));
    let stream = TcpStream::connect(host).unwrap_or_else(|e| die(1, &format!("cannot connect to {host}: {e}")));
    let (mut ws, _) = tungstenite::client(format!("ws://{host}/ws").as_str(), stream)
        .unwrap_or_else(|e| die(1, &format!("WebSocket handshake with {host} failed: {e}")));

    let mut hello = json!({"type": "hello", "protocol": 1, "renderer": "native",
        "token": std::env::var("UIKIT_TOKEN").unwrap_or_default()});
    let lang: String = std::env::var("LANG").unwrap_or_default().chars().take(2).collect();
    if lang.len() == 2 && lang.chars().all(|c| c.is_ascii_lowercase()) {
        hello["lang"] = json!(lang);
    }
    ws.send(Message::from(hello.to_string())).unwrap_or_else(|e| die(1, &format!("send: {e}")));

    // The first window is built here, before the socket thread exists: it also starts the
    // window system, which the socket thread needs to hand over messages.
    let first = loop {
        match ws.read() {
            Ok(msg) if msg.is_text() => break msg.to_text().unwrap_or("").to_string(),
            Ok(_) => {}
            Err(e) => die(1, &format!("connection lost before the application answered: {e}")),
        }
    };
    let first: J = serde_json::from_str(&first).unwrap_or(J::Null);
    if first["type"] != "init" {
        die(1, &format!("the application refused: {}: {}", rules::show(first.get("code")), rules::show(first.get("message"))));
    }
    let (tx, rx) = channel();
    let mut rt = Rt {
        tx,
        state: J::Null,
        i18n: J::Null,
        lang: String::new(),
        ui: None,
        sel: HashMap::new(),
        sort: HashMap::new(),
        press: None,
        toast: 0,
        live: 0,
        code: 0,
    };
    if let Err((code, message)) = rt.build(&first) {
        let _ = ws.send(Message::from(json!({"type": "error", "code": code, "message": message}).to_string()));
        let _ = ws.close(None);
        let _ = ws.flush();
        die(2, &format!("{code}: {message}"));
    }
    RT.with(|cell| *cell.borrow_mut() = Some(rt));

    if let Err(e) = ws.get_ref().set_read_timeout(Some(Duration::from_millis(50))) {
        die(1, &format!("socket: {e}"));
    }
    let socket = std::thread::spawn(move || pump(ws, rx));
    if let Err(e) = slint_interpreter::run_event_loop() {
        eprintln!("uikit-native: event loop: {e}");
    }
    // dropping the state closes the channel, which ends the socket thread
    let code = RT.with(|cell| cell.borrow_mut().take()).map_or(1, |rt| rt.code);
    let _ = socket.join();
    std::process::exit(code);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn host_from_url() {
        assert_eq!(host_of("http://127.0.0.1:8123/"), Some("127.0.0.1:8123"));
        assert_eq!(host_of("ws://localhost:1/ws"), Some("localhost:1"));
        assert_eq!(host_of("https://example.org/"), None);
        assert_eq!(host_of("http://"), None);
    }

    #[test]
    fn file_dialog_extensions() {
        assert_eq!(extensions("*.estcase"), vec!["estcase"]);
        assert_eq!(extensions("*.png; *.JPG,.txt  csv"), vec!["png", "JPG", "txt", "csv"]);
        assert!(extensions("*.*").is_empty() && extensions("*").is_empty() && extensions("").is_empty());
    }

    #[test]
    fn images_only_from_png_or_jpeg_data_urls() {
        // 1x1 transparent PNG
        let png = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=";
        let Value::Image(img) = image_value(&json!(png)) else { panic!("no image") };
        assert_eq!((img.size().width, img.size().height), (1, 1));
        for bad in [json!("data:image/svg+xml;base64,PHN2Zz4="), json!("data:image/png;base64,!!"), json!(null)] {
            let Value::Image(img) = image_value(&bad) else { panic!("no image") };
            assert_eq!(img.size().width, 0, "{bad}");
        }
    }

    #[test]
    fn paged_rows_are_asked_for_once_and_only_asked_pages_are_taken() {
        let (tx, rx) = channel();
        let paged = Paged {
            tx,
            id: "log".into(),
            keys: vec!["a".into()],
            pages: RefCell::default(),
            asked: RefCell::default(),
            total: Cell::new(0),
            sort: RefCell::new(J::Null),
            notify: ModelNotify::default(),
        };
        paged.request(0);
        paged.request(0);
        assert_eq!(rx.try_iter().count(), 1);
        paged.fill(&json!({"id": "log", "offset": 300, "total": 500, "rows": [{"a": 1}]}));
        assert_eq!(paged.row_count(), 0); // nobody asked for offset 300
        paged.fill(&json!({"id": "log", "offset": 0, "total": 500, "rows": [{"a": 1}, {"a": 2}]}));
        assert_eq!(paged.row_count(), 500);
        assert_eq!(paged.row(1), Some(json!({"a": 2})));
        assert!(paged.row_data(250).is_some()); // empty for now, and the page is requested
        let asked: J = serde_json::from_str(&rx.try_iter().last().unwrap()).unwrap();
        assert_eq!(asked["offset"], 200);
        paged.fill(&json!({"id": "log", "reset": true, "offset": 0, "total": 0, "rows": []}));
        assert_eq!(paged.row(1), None);
    }
}
