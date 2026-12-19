//! Template -> Slint markup for one window.
//!
//! Nothing from the application state and no text of the template ends up in the markup:
//! every text, condition and value is a property of the window that main.rs fills (`Bind`).
//! Only numbers, colours and fixed words are written into the markup itself.
//! Property names: t = text, p = placeholder, c = visible, d = enabled, v = value, e = error,
//! m = option labels, r = rows, s = selected row, h = column title, o = dialog open,
//! a = active (stat tile); each
//! followed by the number of the element (position in `Plan::nodes`).
use crate::rules::binding;
use serde_json::Value as J;
use std::rc::Rc;

/// Element types this renderer can show. Everything else is refused (protocol: web_only).
pub const TYPES: &[&str] = &[
    "window", "row", "column", "grid", "tabs", "tab", "split", "text", "input", "select", "checkbox",
    "switch", "button", "stat", "table", "menu", "toolbar", "dialog", "statusbar",
];

/// One element of the template, or one menu entry.
pub struct Node {
    pub el: J,
    /// Number of the window or dialog whose inputs are validated together with this element.
    pub scope: usize,
    /// `source` of the events of this element: its id, for a menu entry the id of the menu.
    pub source: J,
}

/// Where the value of a window property comes from.
pub enum Src {
    Text(String),  // text property of the template -> string
    Cond(J),       // condition -> bool
    Str(String),   // state path -> string (input)
    Bool(String),  // state path -> bool
    Int(String),   // state path -> int (tabs)
    Labels(usize), // select: shown option labels
    Index(usize),  // select: position of the bound value in the options
    Rows(usize),   // table: rows of a table that is not paged
    Row(usize),    // table: position of the selected row
}

pub struct Bind {
    pub prop: String,
    pub src: Src,
}

pub struct Plan {
    pub markup: String,
    pub binds: Vec<Bind>,
    pub nodes: Rc<Vec<Node>>,
}

pub fn kids(el: &J) -> &[J] {
    el["children"].as_array().map(Vec::as_slice).unwrap_or(&[])
}

/// Elements this renderer cannot show, e.g. "chart (id 'load')".
pub fn unsupported(el: &J) -> Vec<String> {
    let mut out = Vec::new();
    let ty = el["type"].as_str().unwrap_or("?");
    if !TYPES.contains(&ty) {
        out.push(match el["id"].as_str() {
            Some(id) => format!("{ty} (id '{id}')"),
            None => ty.to_string(),
        });
    }
    for child in kids(el) {
        out.extend(unsupported(child));
    }
    out
}

fn grow(el: &J) -> f64 {
    el["grow"].as_f64().unwrap_or(0.0).max(0.0)
}

// A colour of the theme as Slint literal; anything that is not #hex becomes grey.
fn hex(v: &J) -> &str {
    match v.as_str() {
        Some(s) if s.starts_with('#') && matches!(s.len(), 4 | 7 | 9) && s[1..].chars().all(|c| c.is_ascii_hexdigit()) => s,
        _ => "#808080",
    }
}

// A string literal for the markup (only used for font names of the theme).
fn quote(s: &str) -> String {
    let clean: String = s.chars().filter(|c| c.is_alphanumeric() || matches!(c, ' ' | '-' | '_' | '.')).collect();
    format!("\"{clean}\"")
}

const HEAD: &str = r#"import { Button, CheckBox, ComboBox, LineEdit, Switch, TabWidget, TextEdit, StandardTableView, AboutSlint, Palette } from "std-widgets.slint";
export component App inherits Window {
    callback ev(int, string, string);
    in-out property <string> toast;
    in-out property <int> toast-level;
    property <bool> about-slint;
"#;

const SPLIT: &str = r#"sp$n := Rectangle {
    $x
    min-width: 200px;
    min-height: 200px;
    property <float> ratio: $ratio;
    property <bool> stacked: $stacked;
    property <length> total: self.stacked ? self.height : self.width;
    Rectangle {
        x: 0; y: 0; clip: true;
        width: sp$n.stacked ? sp$n.width : sp$n.total * sp$n.ratio - 3px;
        height: sp$n.stacked ? sp$n.total * sp$n.ratio - 3px : sp$n.height;
        VerticalLayout { padding: $padpx; $a }
    }
    TouchArea {
        x: sp$n.stacked ? 0 : sp$n.total * sp$n.ratio - 3px;
        y: sp$n.stacked ? sp$n.total * sp$n.ratio - 3px : 0;
        width: sp$n.stacked ? sp$n.width : 6px;
        height: sp$n.stacked ? 6px : sp$n.height;
        mouse-cursor: sp$n.stacked ? row-resize : col-resize;
        moved => {
            if (self.pressed) {
                sp$n.ratio = clamp(((sp$n.stacked ? self.y + self.mouse-y : self.x + self.mouse-x)) / sp$n.total, 0.1, 0.9);
            }
        }
        Rectangle { background: root.col-border; }
    }
    Rectangle {
        clip: true;
        x: sp$n.stacked ? 0 : sp$n.total * sp$n.ratio + 3px;
        y: sp$n.stacked ? sp$n.total * sp$n.ratio + 3px : 0;
        width: sp$n.stacked ? sp$n.width : sp$n.total * (1 - sp$n.ratio) - 3px;
        height: sp$n.stacked ? sp$n.total * (1 - sp$n.ratio) - 3px : sp$n.height;
        VerticalLayout { padding: $padpx; $b }
    }
}"#;

const TABLE: &str = r#"StandardTableView {
    $x
    min-height: 100px;
    preferred-height: 240px;
    columns: [ $columns ];
    rows: root.r$n;
    $more
    current-row-changed(row) => { root.ev($n, "select", row); }
    sort-ascending(col) => { root.ev($n, "sort", col + ":asc"); }
    sort-descending(col) => { root.ev($n, "sort", col + ":desc"); }
    row-pointer-event(row, event, pos) => {
        if (event.kind == PointerEventKind.down && event.button == PointerEventButton.left) { root.ev($n, "press", row); }
    }
}"#;

const DIALOG: &str = r#"if root.o$n : Rectangle {
    background: #00000080;
    TouchArea {}
    Rectangle {
        width: min(parent.width - 40px, max(360px, dl$n.preferred-width));
        height: dl$n.preferred-height;
        background: root.col-bg;
        border-radius: $radiuspx;
        border-width: 1px;
        border-color: root.col-border;
        dl$n := VerticalLayout {
            padding: $lpx;
            spacing: $mpx;
            HorizontalLayout {
                spacing: $mpx;
                Text { text: root.t$n; color: root.col-text; font-size: $bigpx; font-weight: 600; horizontal-stretch: 1; vertical-alignment: center; }
                Button { text: "✕"; accessible-label: "Close"; clicked => { root.ev($n, "close", ""); } }
            }
            $body
        }
    }
}
"#;

// The About entry and box are the attribution the Slint royalty-free licence asks for.
const TAIL: &str = r#"    if root.about-slint : Rectangle {
        background: #00000080;
        TouchArea { clicked => { root.about-slint = false; } }
        Rectangle { width: 320px; height: 240px; background: root.col-bg; border-radius: $radiuspx; AboutSlint {} }
    }
    if root.toast != "" : Rectangle {
        x: (parent.width - self.width) / 2;
        y: parent.height - self.height - 24px;
        width: min(parent.width - 40px, tt.preferred-width + 32px);
        height: tt.preferred-height + 20px;
        border-radius: $radiuspx;
        background: root.toast-level == 3 ? root.col-danger : root.toast-level == 2 ? root.col-warning : root.toast-level == 1 ? root.col-success : root.col-primary;
        tt := Text { text: root.toast; color: white; wrap: word-wrap; width: parent.width - 32px; }
        TouchArea { clicked => { root.ev(-1, "toast", ""); } }
    }
}
"#;

struct Gen {
    decl: String,
    binds: Vec<Bind>,
    nodes: Vec<Node>,
    s: f64,
    m: f64,
    l: f64,
    size: f64,
    radius: f64,
    mono: String,
}

impl Gen {
    fn add(&mut self, el: &J, scope: usize, source: J) -> usize {
        self.nodes.push(Node { el: el.clone(), scope, source });
        self.nodes.len() - 1
    }

    // Declares a window property, returns how the markup refers to it.
    fn prop(&mut self, ty: &str, name: String, src: Option<Src>) -> String {
        self.decl += &format!("    in-out property <{ty}> {name};\n");
        let reference = format!("root.{name}");
        if let Some(src) = src {
            self.binds.push(Bind { prop: name, src });
        }
        reference
    }

    fn text(&mut self, name: String, raw: &J) -> String {
        let src = raw.as_str().map(|s| Src::Text(s.to_string()));
        self.prop("string", name, src)
    }

    // "enabled: root.dN;" if the element has an enabled condition.
    fn enabled(&mut self, el: &J, n: usize) -> String {
        match el.get("enabled") {
            Some(c) => format!("enabled: {};", self.prop("bool", format!("d{n}"), Some(Src::Cond(c.clone())))),
            None => String::new(),
        }
    }

    fn space(&self, el: &J, key: &str, default: &str) -> f64 {
        match el[key].as_str().unwrap_or(default) {
            "s" => self.s,
            "m" => self.m,
            "l" => self.l,
            _ => 0.0,
        }
    }

    // A label above a control, if the element has one.
    fn label(&mut self, el: &J, n: usize) -> String {
        if el["label"].is_string() {
            format!("Text {{ text: {}; color: root.col-text; }}", self.text(format!("t{n}"), &el["label"]))
        } else {
            String::new()
        }
    }

    // The children of a container inside a layout along `axis`; true if one of them grows.
    fn children(&mut self, el: &J, scope: usize, axis: char, align: &str) -> (String, bool) {
        let mut out = String::new();
        for child in kids(el) {
            out += &self.el(child, scope, axis, align);
        }
        (out, kids(el).iter().any(|c| grow(c) > 0.0))
    }

    fn boxed(&mut self, el: &J, scope: usize, horizontal: bool, spacing: f64, padding: &str, x: &str) -> String {
        let align = el["align"].as_str().unwrap_or(if horizontal { "center" } else { "stretch" });
        let (inner, grows) = self.children(el, scope, if horizontal { 'h' } else { 'v' }, align);
        format!(
            "{} {{ {x} spacing: {spacing}px; {padding} {} {inner} }}",
            if horizontal { "HorizontalLayout" } else { "VerticalLayout" },
            if grows { "" } else { "alignment: start;" },
        )
    }

    /// One element as child of a layout. axis: 'h' = in a row, 'v' = in a column, '-' = alone.
    fn el(&mut self, e: &J, scope: usize, axis: char, align: &str) -> String {
        let n = self.add(e, scope, e["id"].clone());
        let x = match axis {
            'h' => format!("horizontal-stretch: {};", grow(e)),
            'v' => format!("vertical-stretch: {};", grow(e)),
            _ => String::new(),
        };
        let mut body = self.body(e, n, scope, axis, &x);
        // across the layout direction a child fills the space unless the container aligns it
        if matches!(align, "start" | "center" | "end") && axis != '-' {
            let wrap = if axis == 'h' { "VerticalLayout" } else { "HorizontalLayout" };
            body = format!("{wrap} {{ {x} alignment: {align}; {body} }}");
        }
        match e.get("visible") {
            Some(c) => format!("if {} : {body}\n", self.prop("bool", format!("c{n}"), Some(Src::Cond(c.clone())))),
            None => body + "\n",
        }
    }

    fn body(&mut self, e: &J, n: usize, scope: usize, axis: char, x: &str) -> String {
        let (s, m) = (self.s, self.m);
        match e["type"].as_str().unwrap_or("") {
            "row" | "column" => {
                let padding = format!("padding: {}px;", self.space(e, "padding", "none"));
                let spacing = self.space(e, "gap", "m");
                self.boxed(e, scope, e["type"] == "row", spacing, &padding, x)
            }
            "toolbar" => {
                let bar = self.boxed(e, scope, true, s, &format!("padding: {s}px; padding-left: {m}px; padding-right: {m}px;"), "");
                format!("VerticalLayout {{ {x} {bar} Rectangle {{ height: 1px; background: root.col-border; }} }}")
            }
            "statusbar" => {
                let bar = self.boxed(e, scope, true, self.l, &format!("padding: {s}px; padding-left: {m}px; padding-right: {m}px;"), "");
                format!("VerticalLayout {{ {x} Rectangle {{ height: 1px; background: root.col-border; }} {bar} }}")
            }
            "grid" => {
                let columns = e["columns"].as_u64().unwrap_or(1).clamp(1, 12) as usize;
                let mut rows = String::new();
                for chunk in kids(e).chunks(columns) {
                    rows += "Row { ";
                    for i in 0..columns {
                        match chunk.get(i) {
                            Some(c) => {
                                let cell = self.el(c, scope, '-', "stretch");
                                rows += &format!("VerticalLayout {{ horizontal-stretch: 1; alignment: start; {cell} }} ");
                            }
                            None => rows += "Rectangle { horizontal-stretch: 1; } ",
                        }
                    }
                    rows += "}\n";
                }
                format!(
                    "GridLayout {{ {x} spacing: {}px; padding: {}px; {rows} }}",
                    self.space(e, "gap", "m"),
                    self.space(e, "padding", "none")
                )
            }
            "tabs" => {
                let v = self.prop("int", format!("v{n}"), binding(e, "value").map(Src::Int));
                let mut tabs = String::new();
                for tab in kids(e) {
                    let k = self.add(tab, scope, tab["id"].clone());
                    let title = self.text(format!("t{k}"), &tab["title"]);
                    let (inner, grows) = self.children(tab, scope, 'v', "stretch");
                    let start = if grows { "" } else { "alignment: start;" };
                    tabs += &format!("Tab {{ title: {title}; VerticalLayout {{ padding: {m}px; spacing: {m}px; {start} {inner} }} }}\n");
                }
                format!("TabWidget {{ {x} current-index <=> {v}; changed current-index => {{ root.ev({n}, \"change\", \"\"); }} {tabs} }}")
            }
            "split" => {
                let panes = kids(e);
                let a = panes.first().map(|c| self.el(c, scope, '-', "stretch")).unwrap_or_default();
                let b = panes.get(1).map(|c| self.el(c, scope, '-', "stretch")).unwrap_or_default();
                SPLIT
                    .replace("$n", &n.to_string())
                    .replace("$x", x)
                    .replace("$ratio", &e["ratio"].as_f64().unwrap_or(0.5).clamp(0.1, 0.9).to_string())
                    .replace("$stacked", if e["orientation"] == "vertical" { "true" } else { "false" })
                    .replace("$pad", &s.to_string())
                    .replace("$a", &a)
                    .replace("$b", &b)
            }
            "text" => {
                let t = self.text(format!("t{n}"), &e["text"]);
                let style = match e["style"].as_str().unwrap_or("normal") {
                    "heading" => format!("color: root.col-text; font-size: {}px; font-weight: 600;", self.size * 1.5),
                    "subheading" => format!("color: root.col-text; font-size: {}px; font-weight: 600;", self.size * 1.15),
                    "muted" => "color: root.col-muted;".to_string(),
                    "mono" => format!("color: root.col-text; font-family: {};", self.mono),
                    _ => "color: root.col-text;".to_string(),
                };
                // in a row a text keeps its width, everywhere else it wraps
                let wrap = if axis == 'h' { "" } else { "wrap: word-wrap;" };
                format!("Text {{ {x} text: {t}; vertical-alignment: center; {style} {wrap} }}")
            }
            "input" => {
                let label = self.label(e, n);
                let v = self.prop("string", format!("v{n}"), binding(e, "value").map(Src::Str));
                let err = self.prop("string", format!("e{n}"), None);
                let enabled = self.enabled(e, n);
                let hint = if e["placeholder"].is_string() {
                    format!("placeholder-text: {};", self.text(format!("p{n}"), &e["placeholder"]))
                } else {
                    String::new()
                };
                let leave = format!("changed has-focus => {{ if (!self.has-focus) {{ root.ev({n}, \"change\", \"\"); }} }}");
                let field = match e["kind"].as_str().unwrap_or("text") {
                    "multiline" => format!("TextEdit {{ text <=> {v}; {hint} {enabled} min-height: 80px; {leave} }}"),
                    kind => {
                        let input_type = match kind {
                            "number" => "input-type: number;",
                            "password" => "input-type: password;",
                            _ => "", // shortcut: a date is typed as text; add a date picker when a project needs one
                        };
                        format!("LineEdit {{ text <=> {v}; {hint} {enabled} {input_type} accepted => {{ root.ev({n}, \"submit\", \"\"); }} {leave} }}")
                    }
                };
                format!("VerticalLayout {{ {x} spacing: 2px; {label} {field} if {err} != \"\" : Text {{ text: {err}; color: root.col-danger; wrap: word-wrap; }} }}")
            }
            "select" => {
                let label = self.label(e, n);
                let labels = self.prop("[string]", format!("m{n}"), Some(Src::Labels(n)));
                let v = self.prop("int", format!("v{n}"), Some(Src::Index(n)));
                let enabled = self.enabled(e, n);
                format!("VerticalLayout {{ {x} spacing: 2px; {label} ComboBox {{ model: {labels}; current-index <=> {v}; {enabled} selected(value) => {{ root.ev({n}, \"change\", \"\"); }} }} }}")
            }
            "checkbox" | "switch" => {
                let widget = if e["type"] == "switch" { "Switch" } else { "CheckBox" };
                let t = self.text(format!("t{n}"), &e["label"]);
                let v = self.prop("bool", format!("v{n}"), binding(e, "value").map(Src::Bool));
                let enabled = self.enabled(e, n);
                format!("{widget} {{ {x} text: {t}; checked <=> {v}; {enabled} toggled => {{ root.ev({n}, \"change\", \"\"); }} }}")
            }
            "button" => {
                let t = self.text(format!("t{n}"), &e["text"]);
                let enabled = self.enabled(e, n);
                // shortcut: a danger button looks like a default one (the standard button has no
                // such variant); draw an own button if that distinction is needed.
                let primary = if e["variant"] == "primary" { "primary: true;" } else { "" };
                format!("Button {{ {x} text: {t}; {primary} {enabled} clicked => {{ root.ev({n}, \"click\", \"\"); }} }}")
            }
            "stat" => {
                let v = self.text(format!("t{n}"), &e["text"]);
                let t = self.text(format!("p{n}"), &e["label"]);
                let enabled = self.enabled(e, n);
                let (radius, big) = (self.radius, self.size * 1.6);
                // with an event the tile works like a button: click, Tab focus, Enter or Space
                let (border, click) = if e["on_click"].is_string() {
                    (
                        format!("fs{n}.has-focus ? root.col-primary : root.col-border"),
                        format!(
                            "fs{n} := FocusScope {{ {enabled} key-pressed(event) => {{ if (event.text == Key.Return || event.text == \" \") {{ root.ev({n}, \"click\", \"\"); return accept; }} return reject; }} \
                             TouchArea {{ {enabled} mouse-cursor: pointer; clicked => {{ fs{n}.focus(); root.ev({n}, \"click\", \"\"); }} }} }}"
                        ),
                    )
                } else {
                    ("root.col-border".to_string(), String::new())
                };
                // an active tile gets a thicker border in the primary colour
                let (border, width) = match e.get("active") {
                    Some(c) => {
                        let a = self.prop("bool", format!("a{n}"), Some(Src::Cond(c.clone())));
                        (format!("{a} ? root.col-primary : ({border})"), format!("{a} ? 2px : 1px"))
                    }
                    None => (border, "1px".to_string()),
                };
                format!(
                    "Rectangle {{ {x} background: root.col-surface; border-width: {width}; border-color: {border}; border-radius: {radius}px; \
                     VerticalLayout {{ padding: {m}px; spacing: {s}px; \
                     Text {{ text: {v}; color: root.col-text; font-size: {big}px; font-weight: 600; }} \
                     Text {{ text: {t}; color: root.col-muted; }} }} {click} }}"
                )
            }
            "table" => {
                let mut columns = Vec::new();
                for (i, c) in e["columns"].as_array().map(Vec::as_slice).unwrap_or(&[]).iter().enumerate() {
                    let title = self.text(format!("h{n}_{i}"), &c["title"]);
                    columns.push(match c["width"].as_f64() {
                        Some(w) => format!("{{ title: {title}, width: {w}px }}"),
                        None => format!("{{ title: {title}, horizontal-stretch: 1 }}"),
                    });
                }
                let paged = e["paged"] == true;
                self.prop("[[StandardListViewItem]]", format!("r{n}"), (!paged).then_some(Src::Rows(n)));
                let mut more = self.enabled(e, n);
                // shortcut: in a paged table the selection only goes from the user to the state
                if !paged && binding(e, "selected").is_some() {
                    more += &format!(" current-row <=> {};", self.prop("int", format!("s{n}"), Some(Src::Row(n))));
                }
                TABLE
                    .replace("$n", &n.to_string())
                    .replace("$x", x)
                    .replace("$columns", &columns.join(", "))
                    .replace("$more", &more)
            }
            other => format!("Text {{ text: \"[{}]\"; }}", quote(other).trim_matches('"')),
        }
    }

    // A menu entry inside a Menu.
    fn entry(&mut self, item: &J, source: &J) -> String {
        if item["separator"] == true {
            return "MenuSeparator {}\n".to_string();
        }
        let n = self.add(item, 0, source.clone());
        let title = self.text(format!("t{n}"), &item["text"]);
        match item["items"].as_array() {
            Some(items) => {
                let mut inner = String::new();
                for sub in items {
                    inner += &self.entry(sub, source);
                }
                format!("Menu {{ title: {title}; {inner} }}\n")
            }
            None => {
                let enabled = self.enabled(item, n);
                format!("MenuItem {{ title: {title}; {enabled} activated => {{ root.ev({n}, \"click\", \"\"); }} }}\n")
            }
        }
    }

    fn menu(&mut self, menu: &J) -> String {
        let mut out = String::new();
        let source = menu["id"].clone();
        self.add(menu, 0, source.clone());
        for top in menu["items"].as_array().map(Vec::as_slice).unwrap_or(&[]) {
            if top["separator"] == true {
                continue;
            }
            if top["items"].is_array() {
                out += &self.entry(top, &source);
            } else {
                // a menu bar only holds menus: an entry without sub-entries becomes a menu with itself inside
                let n = self.nodes.len();
                let item = self.entry(top, &source);
                out += &format!("Menu {{ title: root.t{n}; {item} }}\n");
            }
        }
        out
    }

    fn dialog(&mut self, e: &J) -> String {
        let n = self.add(e, 0, e["id"].clone());
        self.text(format!("t{n}"), &e["title"]);
        self.prop("bool", format!("o{n}"), binding(e, "open").map(Src::Bool));
        let (body, _) = self.children(e, n, 'v', "stretch"); // a dialog validates its own inputs only
        DIALOG
            .replace("$n", &n.to_string())
            .replace("$radius", &self.radius.to_string())
            .replace("$l", &self.l.to_string())
            .replace("$m", &self.m.to_string())
            .replace("$big", &(self.size * 1.2).to_string())
            .replace("$body", &body)
    }
}

/// The markup of the whole window plus the list of properties to fill.
pub fn generate(template: &J, theme: &J, mode: &str) -> Plan {
    let space = |key: &str, default: f64| theme["spacing"][key].as_f64().unwrap_or(default);
    // shortcut: of the font lists in the theme only the last (generic) mono name is used and the
    // window uses the system font; pick fonts per platform when the look must match exactly.
    let mono = theme["font"]["mono"].as_str().and_then(|s| s.split(',').next_back()).unwrap_or("monospace");
    let mut g = Gen {
        decl: String::new(),
        binds: Vec::new(),
        nodes: Vec::new(),
        s: space("s", 4.0),
        m: space("m", 8.0),
        l: space("l", 16.0),
        size: theme["font"]["size"].as_f64().unwrap_or(14.0),
        radius: theme["radius"].as_f64().unwrap_or(6.0),
        mono: quote(mono.trim()),
    };
    let root = &template["root"];
    g.add(root, 0, root["id"].clone());
    g.text("t0".to_string(), &root["title"]);

    let (mut menus, mut top, mut body, mut bottom, mut over) = (String::new(), String::new(), String::new(), String::new(), String::new());
    let mut grows = false;
    for child in kids(root) {
        match child["type"].as_str().unwrap_or("") {
            "menu" => menus += &g.menu(child),
            "toolbar" => top += &g.el(child, 0, 'v', "stretch"),
            "statusbar" => bottom += &g.el(child, 0, 'v', "stretch"),
            "dialog" => over += &g.dialog(child),
            _ => {
                grows |= grow(child) > 0.0;
                body += &g.el(child, 0, 'v', "stretch");
            }
        }
    }

    let mut markup = String::from(HEAD);
    markup += &g.decl;
    markup += &match mode {
        "dark" => "    property <bool> dark: true;\n    init => { Palette.color-scheme = ColorScheme.dark; }\n".to_string(),
        "light" => "    property <bool> dark: false;\n    init => { Palette.color-scheme = ColorScheme.light; }\n".to_string(),
        _ => "    property <bool> dark: Palette.color-scheme == ColorScheme.dark;\n".to_string(),
    };
    for (name, key) in [
        ("bg", "background"), ("surface", "surface"), ("text", "text"), ("muted", "text_muted"), ("border", "border"),
        ("primary", "primary"), ("danger", "danger"), ("success", "success"), ("warning", "warning"),
    ] {
        markup += &format!(
            "    property <brush> col-{name}: root.dark ? {} : {};\n",
            hex(&theme["dark"][key]),
            hex(&theme["light"][key])
        );
    }
    markup += &format!(
        "    title: root.t0;\n    background: root.col-bg;\n    preferred-width: 1000px;\n    preferred-height: 700px;\n    default-font-size: {}px;\n",
        g.size
    );
    markup += &format!("    MenuBar {{\n{menus}Menu {{ title: \"?\"; MenuItem {{ title: \"About Slint\"; activated => {{ root.about-slint = true; }} }} }}\n    }}\n");
    markup += &format!(
        "    VerticalLayout {{\n{top}VerticalLayout {{ vertical-stretch: 1; spacing: {}px; padding: {}px; {}\n{body}}}\n{bottom}    }}\n",
        g.m,
        g.space(root, "padding", "none"),
        if grows { "" } else { "alignment: start;" }
    );
    markup += &over;
    markup += &TAIL.replace("$radius", &g.radius.to_string());
    Plan { markup, binds: g.binds, nodes: Rc::new(g.nodes) }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn sample() -> J {
        json!({"uikit": 1, "root": {"type": "window", "title": "Evil \"} title", "children": [
            {"type": "menu", "id": "main", "items": [
                {"text": "File", "items": [{"text": "Quit", "on_click": "app.quit"}, {"separator": true}]},
                {"text": "Help", "on_click": "help"}]},
            {"type": "row", "children": [
                {"type": "input", "id": "name", "value": "{form.name}", "label": "Name", "visible": "{show}"},
                {"type": "button", "text": "Save", "validate": true, "on_click": "save", "grow": 1}]},
            {"type": "table", "id": "t", "rows": "{rows}", "selected": "{sel}", "columns": [{"key": "a", "title": "A", "width": 80}, {"key": "b", "title": "B"}]},
            {"type": "dialog", "id": "dlg", "title": "D", "open": "{open}", "children": [
                {"type": "input", "value": "{x}"}]}
        ]}})
    }

    #[test]
    fn lists_what_it_cannot_show() {
        let doc = json!({"type": "window", "children": [{"type": "tabs", "children": [
            {"type": "tab", "children": [{"type": "chart", "id": "load"}, {"type": "tree"}]}]}]});
        assert_eq!(unsupported(&doc), vec!["chart (id 'load')".to_string(), "tree".to_string()]);
        assert!(unsupported(&sample()["root"]).is_empty());
    }

    #[test]
    fn texts_stay_out_of_the_markup() {
        let plan = generate(&sample(), &json!({}), "dark");
        assert!(!plan.markup.contains("Evil"));
        assert!(!plan.markup.contains("Save"));
        assert!(plan.markup.contains("ColorScheme.dark"));
        assert_eq!(plan.markup.matches('{').count(), plan.markup.matches('}').count());
        assert!(!plan.markup.contains('$'));
    }

    #[test]
    fn numbers_scopes_and_bindings() {
        let plan = generate(&sample(), &json!({}), "system");
        // window, menu, File, Quit, Help, row, input, button, table, dialog, input
        let types: Vec<&str> = plan.nodes.iter().map(|n| n.el["type"].as_str().unwrap_or("item")).collect();
        assert_eq!(types, ["window", "menu", "item", "item", "item", "row", "input", "button", "table", "dialog", "input"]);
        assert_eq!(plan.nodes[3].source, json!("main"));
        assert_eq!(plan.nodes[6].scope, 0);
        assert_eq!(plan.nodes[10].scope, 9);
        let props: Vec<&str> = plan.binds.iter().map(|b| b.prop.as_str()).collect();
        for expected in ["t0", "t3", "v6", "c6", "t7", "h8_0", "r8", "s8", "o9", "v10"] {
            assert!(props.contains(&expected), "{expected} missing in {props:?}");
        }
        assert!(plan.markup.contains("if root.c6 : VerticalLayout"));
        assert!(plan.markup.contains("root.ev(7, \"click\", \"\")"));
    }

    #[test]
    fn stat_tile_is_clickable_only_with_an_event() {
        let tile = |extra: J| {
            let mut el = json!({"type": "stat", "text": "{count}", "label": "Devices"});
            el.as_object_mut().unwrap().extend(extra.as_object().unwrap().clone());
            generate(&json!({"uikit": 1, "root": {"type": "window", "title": "T", "children": [el]}}), &json!({}), "system")
        };
        let plain = tile(json!({}));
        assert!(unsupported(&plain.nodes[1].el).is_empty());
        assert!(!plain.markup.contains("root.ev(1,"));
        let props: Vec<&str> = plain.binds.iter().map(|b| b.prop.as_str()).collect();
        assert!(props.contains(&"t1") && props.contains(&"p1"), "{props:?}");
        let button = tile(json!({"on_click": "filter", "enabled": "{ok}"}));
        assert!(button.markup.contains("root.ev(1, \"click\", \"\")"));
        assert!(button.markup.contains("fs1 := FocusScope { enabled: root.d1;"));
        let active = tile(json!({"active": "{filter.online}"}));
        assert!(active.markup.contains("border-width: root.a1 ? 2px : 1px;"), "{}", active.markup);
        assert!(active.binds.iter().any(|b| b.prop == "a1"));
    }
}
