//! uikit native display program (egui, REQUIREMENTS.md R12): shows the template of a uikit
//! application in a native window. Speaks the same protocol as the web renderer
//! (docs/protocol.md), so the application needs no change.
//!
//! Immediate mode: every frame `draw` walks the template tree and reads the state directly;
//! there is no generated markup and no property cache. Only what egui cannot keep by itself
//! (typed text, table pages, local sort, unbound selections) lives in `Rt`.
//!
//! Threads: the main thread owns the window and the state. The socket thread sends what the
//! window queued and hands incoming messages over a channel, then wakes the window with
//! `request_repaint`.
#[cfg(target_os = "linux")]
mod desktop;
mod diagnostics;
mod rules;

use eframe::egui;
use egui_extras::{Column, TableBuilder};
use serde_json::{json, Value as J};
use std::collections::{HashMap, HashSet};
use std::net::TcpStream;
use std::rc::Rc;
use std::sync::mpsc::{channel, Receiver, Sender, TryRecvError};
use std::sync::Arc;
use std::time::{Duration, Instant};
use tungstenite::{Message, WebSocket};

const USAGE: &str = "uikit-native:native display program of the uikit framework.

It is started by a uikit application, not by hand. Environment:
  UIKIT_URL    address of the application, e.g. http://127.0.0.1:8123/   (required)
  UIKIT_TOKEN  access token of the application

uikit-native --version prints the version.

Exit codes: 0 window or application closed, 1 connection or protocol error,
2 the template cannot be shown (invalid, or it uses web-only elements).";

const PAGE: usize = 100;
/// Errors after which the program ends (docs/protocol.md).
const FATAL: &[&str] = &["protocol_mismatch", "bad_token", "template_invalid", "web_only"];
/// Element types this renderer accepts (one it does not draw shows as "[type]"). Everything else
/// is refused (protocol: web_only, R4.5).
const TYPES: &[&str] = &[
    "window", "row", "column", "grid", "tabs", "tab", "split", "text", "input", "select", "checkbox",
    "switch", "button", "stat", "progress", "table", "menu", "toolbar", "dialog", "statusbar", "image",
    "tray", "repeat", "richtext",
];
const LIVE: Duration = Duration::from_millis(150);
// Read from the system, never shipped (R12.2); egui's bundled fonts are switched off in Cargo.toml.
// shortcut: Windows only on drive C:, macOS only its own fonts; ask the system if that is not enough
const SANS: &[&str] = &[
    r"C:\Windows\Fonts\segoeui.ttf",
    r"C:\Windows\Fonts\arial.ttf",
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    "/Library/Fonts/Arial Unicode.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
    "/usr/share/fonts/noto/NotoSans-Regular.ttf",
    "/usr/share/fonts/google-noto/NotoSans-Regular.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
];
/// Second choice for signs the text font lacks (▸ ▾ ✕); DejaVu Sans has them itself.
const SYMBOLS: &[&str] = &[
    r"C:\Windows\Fonts\seguisym.ttf",
    "/System/Library/Fonts/Apple Symbols.ttf",
];
const MONO: &[&str] = &[
    r"C:\Windows\Fonts\consola.ttf",
    "/System/Library/Fonts/Menlo.ttc",
    "/System/Library/Fonts/Supplemental/Courier New.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/usr/share/fonts/TTF/DejaVuSansMono.ttf",
    "/usr/share/fonts/dejavu/DejaVuSansMono.ttf",
    "/usr/share/fonts/truetype/noto/NotoSansMono-Regular.ttf",
    "/usr/share/fonts/noto/NotoSansMono-Regular.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
];

fn kids(el: &J) -> &[J] {
    el["children"].as_array().map(Vec::as_slice).unwrap_or(&[])
}

/// Elements this renderer cannot show, e.g. "chart (id 'load')".
fn unsupported(el: &J) -> Vec<String> {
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

/// One element of the template, numbered in tree order (window = 0); entries of a `repeat` come
/// after all others (`entries`).
#[derive(Clone)]
struct Node {
    /// The element without its children.
    el: J,
    kids: Vec<usize>,
    /// Number of the window or dialog whose inputs are validated together with this element.
    scope: usize,
}

/// Whether element `n` is a pane of a split.
fn in_split(n: usize, nodes: &[Node]) -> bool {
    nodes.iter().any(|p| p.el["type"] == "split" && p.kids.contains(&n))
}

/// Whether element `n` is in a dialog without `height`, where there is no height to share: `grow` then
/// has no effect downwards, as in the web (R14.11). A split in between has a height of its own.
fn loose(n: usize, nodes: &[Node]) -> bool {
    match nodes.iter().position(|p| p.kids.contains(&n)) {
        Some(p) if nodes[p].el["type"] == "dialog" => nodes[p].el["height"].is_null(),
        Some(p) => nodes[p].el["type"] != "split" && loose(p, nodes),
        None => false,
    }
}

fn flatten(el: &J, scope: usize, out: &mut Vec<Node>) -> usize {
    let n = out.len();
    let mut own = el.clone();
    if el["type"] == "repeat" {
        // keeps its child as the pattern; the entries are added by `entries`
        out.push(Node { el: own, kids: Vec::new(), scope });
        return n;
    }
    own.as_object_mut().map(|o| o.remove("children"));
    out.push(Node { el: own, kids: Vec::new(), scope });
    let inner = if el["type"] == "dialog" { n } else { scope };
    let list = kids(el).iter().map(|c| flatten(c, inner, out)).collect();
    out[n].kids = list;
    n
}

/// The nodes up to `base` (the template without entries) plus one entry per list item of each
/// `repeat`, numbered after them, so the numbers of all other elements stay the same (R3.49).
/// A repeat inside an entry is reached later in the same loop and gets its own entries (R3.52).
fn entries(nodes: &[Node], base: usize, state: &J) -> Vec<Node> {
    let mut out = nodes[..base].to_vec();
    let mut r = 0;
    while r < out.len() {
        let el = &out[r].el;
        if el["type"] == "repeat" {
            let (list, child, scope) = (rules::binding(el, "items").unwrap_or_default(), el["children"][0].clone(), out[r].scope);
            let outer: Vec<J> = el["_indexes"].as_array().cloned().unwrap_or_default();
            let len = rules::get(state, &list).and_then(J::as_array).map_or(0, Vec::len);
            let kids = (0..len).map(|i| flatten(&rules::expand(&child, &list, i, &outer), scope, &mut out)).collect();
            out[r].kids = kids;
        }
        r += 1;
    }
    out
}

/// Length of each repeat's list, entries' inner repeats included; a change rebuilds the entries.
fn lengths(nodes: &[Node], state: &J) -> Vec<usize> {
    nodes
        .iter()
        .filter(|n| n.el["type"] == "repeat")
        .map(|n| rules::binding(&n.el, "items").and_then(|p| rules::get(state, &p).and_then(J::as_array).map(Vec::len)).unwrap_or(0))
        .collect()
}

/// `align` of a text or input (R3.50); None for start or missing.
fn align(el: &J) -> Option<egui::Align> {
    match el["align"].as_str() {
        Some("center") => Some(egui::Align::Center),
        Some("end") => Some(egui::Align::Max),
        _ => None,
    }
}

/// `width` or `height` of a dialog (R3.51, R3.57), kept inside a window `room` wide or high (minus the modal's margin).
fn dialog_size(el: &J, key: &str, room: f32) -> Option<f32> {
    el[key].as_f64().map(|w| (w as f32).min(room - 32.0).max(0.0))
}

/// Messages that do not wait for the mouse button (`receive`): table rows, needed while a scrollbar is
/// dragged, and the end of the program.
fn at_once(text: &str) -> bool {
    serde_json::from_str::<J>(text).is_ok_and(|m| matches!(m["type"].as_str(), Some("rows" | "close" | "error")))
}

fn row_key(el: &J) -> &str {
    el["row_key"].as_str().unwrap_or("id")
}

/// The column of a table with this key; null if there is none.
fn column_of<'a>(el: &'a J, key: &str) -> &'a J {
    el["columns"].as_array().and_then(|all| all.iter().find(|c| c["key"] == key)).unwrap_or(&J::Null)
}

/// Whether a row with this key is among the rows, or among the children of a tree table's rows.
fn has_row(rows: Option<&J>, id: &str, key: &J) -> bool {
    rows.and_then(J::as_array).is_some_and(|r| r.iter().any(|r| rules::same(&r[id], key) || has_row(r.get("children"), id, key)))
}

/// Event data of an element; inside a repeat entry with `index` (R3.49) and `indexes`, all levels
/// outer first (R3.52).
fn indexed(el: &J, data: Option<J>) -> Option<J> {
    let Some(i) = el.get("_index") else { return data };
    let mut d = data.unwrap_or_else(|| json!({}));
    d["index"] = i.clone();
    d["indexes"] = el["_indexes"].clone();
    Some(d)
}

/// The rows as shown: each level sorted, open rows followed by their `children` (R3.53). Every
/// row gets `_depth` and `_kids` (has children) for the first column; without a tree all are 0/false.
/// `open`: keys of the open rows, None opens all.
fn tree_rows(mut rows: Vec<J>, sort: Option<&(String, bool)>, open: Option<&HashSet<String>>, key: &str, depth: usize, out: &mut Vec<J>) {
    if let Some((by, descending)) = sort {
        rows.sort_by(|a, b| {
            let order = match (a[by].as_f64(), b[by].as_f64()) {
                (Some(x), Some(y)) => x.total_cmp(&y),
                _ => rules::show(a.get(by)).cmp(&rules::show(b.get(by))),
            };
            if *descending { order.reverse() } else { order }
        });
    }
    for mut row in rows {
        let mut kids = Vec::new();
        if let Some(o) = row.as_object_mut() {
            kids = o.remove("children").and_then(|c| c.as_array().cloned()).unwrap_or_default();
            o.insert("_depth".into(), J::from(depth));
            o.insert("_kids".into(), J::Bool(!kids.is_empty()));
        }
        let expand = !kids.is_empty() && open.is_none_or(|o| o.contains(&row[key].to_string()));
        out.push(row);
        if expand {
            tree_rows(kids, sort, open, key, depth + 1, out);
        }
    }
}

/// The tab to show: the active one if it is visible, else the first visible one (R3.27).
fn shown_tab(active: usize, visible: &[bool]) -> Option<usize> {
    if visible.get(active) == Some(&true) {
        Some(active)
    } else {
        visible.iter().position(|v| *v)
    }
}

/// A free colour `#rrggbb` (R14.30); None for anything else.
fn hex(text: &str) -> Option<egui::Color32> {
    let digits = text.strip_prefix('#')?;
    let ok = digits.len() == 6 && digits.bytes().all(|b| b.is_ascii_hexdigit());
    ok.then(|| egui::Color32::from_hex(text).ok()).flatten()
}

/// Marks of a table cell as (text, colour name or `#rrggbb`); same rule as badges() in web/core.js
/// (R3.21). The map may come from the state: what is no colour there is neutral.
fn badges(value: Option<&J>, map: &J) -> Vec<(String, String)> {
    let items = match value {
        Some(J::Array(list)) => list.iter().collect(),
        Some(v) => vec![v],
        None => vec![],
    };
    items
        .into_iter()
        .filter(|v| !v.is_null() && *v != "")
        .map(|v| {
            let text = rules::show(Some(v));
            let known = |c: &&str| matches!(*c, "primary" | "success" | "warning" | "danger") || hex(c).is_some();
            let color = map[text.as_str()].as_str().filter(known).unwrap_or("neutral").to_string();
            (text, color)
        })
        .collect()
}

/// Main-axis sizes of the children of a row or column, as CSS `flex: grow 1 0` (R12.8): children without
/// `grow` keep their natural size, the growing ones share what is left by their `grow`, never below zero.
/// `kids`: (natural size, grow) per child.
fn distribute(avail: f32, gap: f32, kids: &[(f32, f32)]) -> Vec<f32> {
    let total: f32 = kids.iter().map(|k| k.1.max(0.0)).sum();
    let fixed: f32 = kids.iter().filter(|k| k.1 <= 0.0).map(|k| k.0).sum::<f32>() + gap * kids.len().saturating_sub(1) as f32;
    let rest = (avail - fixed).max(0.0);
    kids.iter().map(|&(size, grow)| if grow > 0.0 { rest * grow / total } else { size }).collect()
}

/// Width of a split's divider.
const DIVIDER: f32 = 6.0;

/// Ratio of a split after dragging its divider to `pointer` (main axis, from the split's start over its
/// `length` including the divider), kept within 10 % to 90 % as `--min`/`--max` in the web (R3.4).
fn drag_ratio(pointer: f32, length: f32) -> f32 {
    ((pointer - DIVIDER / 2.0) / (length - DIVIDER).max(1.0)).clamp(0.1, 0.9)
}

/// A colour of the theme file (`#rrggbb`); anything else becomes grey.
/// File dialog filter patterns ("*.png; *.jpg") as rfd's extensions (["png", "jpg"]); "*" means all files.
fn extensions(patterns: &str) -> Vec<String> {
    patterns
        .split(|c: char| c == ';' || c == ',' || c.is_whitespace())
        .map(|p| p.trim_start_matches('*').trim_start_matches('.').to_string())
        .filter(|p| !p.is_empty() && p != "*")
        .collect()
}

/// A switch after egui's demo (toggle_switch.rs): a pill with a sliding knob, the label to its
/// right; a click on either toggles, Space too when it has the focus.
fn switch(ui: &mut egui::Ui, on: &mut bool, label: &str, fill_on: egui::Color32, knob_on: egui::Color32) -> egui::Response {
    let galley = egui::WidgetText::from(label).into_galley(ui, None, f32::INFINITY, egui::TextStyle::Button);
    let track = egui::vec2(2.0, 1.0) * ui.spacing().interact_size.y;
    let gap = ui.spacing().item_spacing.x;
    let size = egui::vec2(track.x + gap + galley.size().x, track.y.max(galley.size().y));
    let (rect, mut response) = ui.allocate_exact_size(size, egui::Sense::click());
    if response.clicked() {
        *on = !*on;
        response.mark_changed();
    }
    response.widget_info(|| egui::WidgetInfo::selected(egui::Role::Switch, ui.is_enabled(), *on, galley.text()));
    if ui.is_rect_visible(rect) {
        let how_on = ui.ctx().animate_bool_responsive(response.id, *on);
        let visuals = ui.style().interact_selectable(&response, *on);
        let track_rect = egui::Rect::from_min_size(egui::pos2(rect.left(), rect.center().y - track.y / 2.0), track);
        let radius = track.y / 2.0;
        let (fill, knob) = if *on { (fill_on, knob_on) } else { (visuals.bg_fill, visuals.fg_stroke.color) };
        ui.painter().rect(track_rect.expand(visuals.expansion), radius, fill, visuals.bg_stroke, egui::StrokeKind::Inside);
        let x = egui::lerp((track_rect.left() + radius)..=(track_rect.right() - radius), how_on);
        ui.painter().circle_filled(egui::pos2(x, track_rect.center().y), 0.75 * radius, knob);
        let text_at = egui::pos2(track_rect.right() + gap, rect.center().y - galley.size().y / 2.0);
        ui.painter().galley(text_at, galley, ui.visuals().text_color());
    }
    response
}

/// A data URL (png or jpeg, base64) -> pixels; anything else None.
fn decode_image(src: &str) -> Option<egui::ColorImage> {
    let data = src.strip_prefix("data:image/png;base64,").or_else(|| src.strip_prefix("data:image/jpeg;base64,"))?;
    let bytes = data_encoding::BASE64.decode(data.trim().as_bytes()).ok()?;
    let rgba = image::load_from_memory(&bytes).ok()?.to_rgba8();
    Some(egui::ColorImage::from_rgba_unmultiplied([rgba.width() as usize, rgba.height() as usize], rgba.as_raw()))
}

/// An image element's box, the picture's size in it and the part of the picture shown (uv), as
/// `object-fit` in the web: contain shows all of it centred, cover fills the box and crops.
fn image_box(natural: egui::Vec2, width: Option<f32>, height: Option<f32>, cover: bool) -> (egui::Vec2, egui::Vec2, egui::Rect) {
    let full = egui::Rect::from_min_max(egui::pos2(0.0, 0.0), egui::pos2(1.0, 1.0));
    if natural.x <= 0.0 || natural.y <= 0.0 {
        return (egui::Vec2::ZERO, egui::Vec2::ZERO, full);
    }
    // one side given: the other keeps the picture's aspect ratio
    let frame = match (width, height) {
        (Some(w), Some(h)) => egui::vec2(w, h),
        (Some(w), None) => egui::vec2(w, w * natural.y / natural.x),
        (None, Some(h)) => egui::vec2(h * natural.x / natural.y, h),
        (None, None) => natural,
    };
    let (sx, sy) = (frame.x / natural.x, frame.y / natural.y);
    if cover {
        let scale = sx.max(sy);
        let part = egui::vec2(frame.x / (natural.x * scale), frame.y / (natural.y * scale));
        (frame, frame, egui::Rect::from_center_size(egui::pos2(0.5, 0.5), part))
    } else {
        (frame, natural * sx.min(sy), full)
    }
}

/// Menu entries with their texts, `enabled` and `checked` worked out, for a table's `context_menu`
/// (the rows are drawn while the table holds `self`) and the tray. Hidden entries are left out, as
/// in the main menu.
fn context_items(items: &[J], i18n: &J, state: &J, region: &J) -> Vec<J> {
    items
        .iter()
        .filter(|it| it["separator"] == true || rules::cond(it.get("visible"), state))
        .map(|it| match it["items"].as_array() {
            _ if it["separator"] == true => json!({"separator": true}),
            Some(sub) => json!({"text": rules::text(it["text"].as_str().unwrap_or(""), i18n, state, region), "items": context_items(sub, i18n, state, region)}),
            None => {
                let mut entry = json!({
                    "text": rules::text(it["text"].as_str().unwrap_or(""), i18n, state, region),
                    "enabled": rules::cond(it.get("enabled"), state),
                    "on_click": it["on_click"],
                });
                if let Some(c) = it.get("checked") {
                    entry["checked"] = json!(rules::cond(Some(c), state));
                }
                if let Some(table) = it.get("csv") {
                    entry["csv"] = table.clone();
                }
                for key in ["diagnostics", "_no"] {
                    if let Some(v) = it.get(key) {
                        entry[key] = v.clone();
                    }
                }
                entry
            }
        })
        .collect()
}

/// Draws a context menu from `context_items`; returns the entry picked. `take`: the first entry gets
/// the focus, for a menu opened by a key; the up and down keys go round in it.
fn context_menu(ui: &mut egui::Ui, items: &[J], take: bool) -> Option<J> {
    let (mut pick, mut ids) = (None, Vec::new());
    for item in items {
        let text = item["text"].as_str().unwrap_or("");
        if item["separator"] == true {
            ui.separator();
        } else if let Some(sub) = item["items"].as_array() {
            let menu = ui.menu_button(text, |ui| context_menu(ui, sub, false));
            ids.push(menu.response.id);
            pick = pick.or(menu.inner.flatten());
        } else {
            let on = item["enabled"] == true;
            let entry = ui.add_enabled(on, egui::Button::new(text));
            if on {
                ids.push(entry.id);
            }
            if entry.clicked() {
                pick = Some(item.clone());
                ui.close();
            }
        }
    }
    let to = match ids.iter().position(|&id| ui.memory(|m| m.has_focus(id))) {
        Some(at) => {
            // otherwise egui would leave the menu at its ends
            let keys = egui::EventFilter { tab: false, escape: false, horizontal_arrows: false, vertical_arrows: true };
            ui.memory_mut(|m| m.set_focus_lock_filter(ids[at], keys));
            let step = ui.input_mut(|i| {
                if i.consume_key(egui::Modifiers::NONE, egui::Key::ArrowDown) {
                    1
                } else if i.consume_key(egui::Modifiers::NONE, egui::Key::ArrowUp) {
                    ids.len() - 1
                } else {
                    0
                }
            });
            (step > 0).then(|| (at + step) % ids.len())
        }
        // the first frame of a menu only measures it
        None => (take && !ids.is_empty() && !ui.is_sizing_pass()).then_some(0),
    };
    if let Some(to) = to {
        ui.memory_mut(|m| m.request_focus(ids[to]));
        ui.ctx().request_repaint();
    }
    pick
}

/// A field's message: read out when it appears, and with the field.
fn error_text(ui: &mut egui::Ui, field: egui::Id, message: &str) {
    let text = ui.colored_label(ui.visuals().error_fg_color, message);
    let _ = ui.ctx().accesskit_node_builder(text.id, |node| node.set_live(egui::accesskit::Live::Polite));
    let _ = ui.ctx().accesskit_node_builder(field, |node| {
        node.set_invalid(egui::accesskit::Invalid::True);
        node.set_description(message);
    });
}

/// Pixels as the tray wants them: ARGB32, network byte order (StatusNotifierItem).
#[cfg(any(target_os = "linux", test))]
fn argb(picture: &egui::ColorImage) -> Vec<u8> {
    picture.pixels().iter().flat_map(|c| {
        let [r, g, b, a] = c.to_srgba_unmultiplied();
        [a, r, g, b]
    }).collect()
}

/// The tray icon (R3.48). ksni runs it on its own thread; a click goes back to the window as
/// (entry, source) and wakes it, so the window takes over typed text first, as for every event.
#[cfg(target_os = "linux")]
struct Tray {
    /// What `Rt::sync_tray` worked out: id, on_click, tooltip, items as `context_items`.
    model: J,
    icon: Vec<ksni::Icon>,
    clicks: Sender<(J, J)>,
    ctx: egui::Context,
}

#[cfg(target_os = "linux")]
type TrayHandle = ksni::blocking::Handle<Tray>;

#[cfg(target_os = "linux")]
impl Tray {
    fn click(&self, item: &J, source: &J) {
        if item["on_click"].is_string() || item["csv"].is_string() || item["diagnostics"] == true {
            let _ = self.clicks.send((item.clone(), source.clone()));
            self.ctx.request_repaint();
        }
    }

    fn icon(src: &J) -> Vec<ksni::Icon> {
        let Some(picture) = decode_image(src.as_str().unwrap_or("")) else {
            eprintln!("uikit-native:tray icon ignored: not a png data URL");
            return Vec::new();
        };
        vec![ksni::Icon { width: picture.resolution()[0] as i32, height: picture.resolution()[1] as i32, data: argb(&picture) }]
    }
}

#[cfg(target_os = "linux")]
fn tray_menu(items: &[J]) -> Vec<ksni::MenuItem<Tray>> {
    use ksni::menu::{CheckmarkItem, StandardItem, SubMenu};
    items
        .iter()
        .map(|it| {
            if it["separator"] == true {
                return ksni::MenuItem::Separator;
            }
            // a single underscore marks the access key in the tray menu
            let label = it["text"].as_str().unwrap_or("").replace('_', "__");
            if let Some(sub) = it["items"].as_array() {
                return SubMenu { label, submenu: tray_menu(sub), ..Default::default() }.into();
            }
            let (enabled, item) = (it["enabled"] == true, it.clone());
            let activate: Box<dyn Fn(&mut Tray) + Send> = Box::new(move |t: &mut Tray| t.click(&item, &J::Null));
            match it["checked"].as_bool() {
                Some(checked) => CheckmarkItem { label, enabled, checked, activate, ..Default::default() }.into(),
                None => StandardItem { label, enabled, activate, ..Default::default() }.into(),
            }
        })
        .collect()
}

#[cfg(target_os = "linux")]
impl ksni::Tray for Tray {
    fn id(&self) -> String {
        "uikit".into()
    }
    fn title(&self) -> String {
        rules::show(self.model.get("tooltip"))
    }
    fn tool_tip(&self) -> ksni::ToolTip {
        ksni::ToolTip { title: self.title(), ..Default::default() }
    }
    fn icon_pixmap(&self) -> Vec<ksni::Icon> {
        self.icon.clone()
    }
    fn activate(&mut self, _x: i32, _y: i32) {
        self.click(&self.model, &self.model["id"]);
    }
    fn menu(&self) -> Vec<ksni::MenuItem<Self>> {
        tray_menu(self.model["items"].as_array().map(Vec::as_slice).unwrap_or(&[]))
    }
}

/// A template key like "Ctrl+S" as (Ctrl, Alt, Shift, key); None if R3.32/R3.45 do not allow it.
fn key_spec(spec: &str) -> Option<(bool, bool, bool, egui::Key)> {
    let mut mods: Vec<&str> = spec.split('+').collect();
    let name = mods.pop()?;
    if mods.iter().any(|m| !matches!(*m, "Ctrl" | "Alt" | "Shift")) {
        return None;
    }
    let has = |m: &str| mods.contains(&m);
    let plain = name.len() == 1 && name.chars().all(|c| c.is_ascii_uppercase() || c.is_ascii_digit());
    let fkey = (1..=12).any(|i| name == format!("F{i}"));
    // these work alone too; letters, digits, Enter and Tab need Ctrl or Alt, as the schema's key pattern
    let free = fkey || matches!(name, "Delete" | "Escape" | "ArrowUp" | "ArrowDown" | "ArrowLeft" | "ArrowRight" | "PageUp" | "PageDown");
    let needs = plain || matches!(name, "Enter" | "Tab");
    if !(free || (needs && (has("Ctrl") || has("Alt")))) {
        return None;
    }
    Some((has("Ctrl"), has("Alt"), has("Shift"), egui::Key::from_name(name)?))
}

/// Row an arrow or page key moves the selection to (R3.46), as move() in web/uikit.js: from no
/// selection one step down is the first row; never past either end.
fn next_row(at: Option<usize>, step: i64, len: usize) -> Option<usize> {
    (len > 0).then(|| (at.map_or(-1, |a| a as i64) + step).clamp(0, len as i64 - 1) as usize)
}

/// Top-left corner for a window of `size` wanted at `at`, moved so it stays on a monitor of
/// `monitor` (all in points; R5.17).
// shortcut: one monitor starting at 0,0; upgrade when a window must land on a second monitor
fn keep_on_screen(at: egui::Vec2, size: egui::Vec2, monitor: Option<egui::Vec2>) -> egui::Pos2 {
    let max = monitor.map_or(egui::Vec2::INFINITY, |m| (m - size).max(egui::Vec2::ZERO));
    at.max(egui::Vec2::ZERO).min(max).to_pos2()
}

/// Mouse position in screen pixels; X11 only (R5.17).
#[cfg(target_os = "linux")]
fn pointer() -> Option<egui::Vec2> {
    use x11rb::connection::Connection;
    use x11rb::protocol::xproto::ConnectionExt;
    let (conn, screen) = x11rb::connect(None).ok()?;
    let root = conn.setup().roots.get(screen)?.root;
    let p = conn.query_pointer(root).ok()?.reply().ok()?;
    Some(egui::vec2(p.root_x as f32, p.root_y as f32))
}

#[cfg(not(target_os = "linux"))]
fn pointer() -> Option<egui::Vec2> {
    None
}

/// Where the window is, in screen pixels, for the window's on_close (R3.47); x and y only where the
/// system tells them (not on Wayland).
fn geometry(ctx: &egui::Context) -> J {
    ctx.input(|i| {
        let v = i.viewport();
        let px = |p: f32| json!((p * v.native_pixels_per_point.unwrap_or(1.0)).round() as i64);
        let mut g = json!({});
        if let Some(r) = v.outer_rect {
            (g["x"], g["y"]) = (px(r.min.x), px(r.min.y));
        }
        if let Some(r) = v.inner_rect {
            (g["width"], g["height"]) = (px(r.width()), px(r.height()));
        }
        g
    })
}

/// Whether the shortcut was pressed in this frame; takes the key press so nothing else acts on it.
/// Modifiers must match exactly; a key that Shift or Alt turned into another character counts by its
/// position, as keyMatch() in web/core.js.
fn pressed(ctx: &egui::Context, spec: &J) -> bool {
    let Some((ctrl, alt, shift, want)) = spec.as_str().and_then(key_spec) else { return false };
    // Delete without modifiers belongs to the text field that has the focus
    if want == egui::Key::Delete && !(ctrl || alt || shift) && ctx.egui_wants_keyboard_input() {
        return false;
    }
    ctx.input_mut(|i| {
        let hit = i.events.iter().position(|e| match e {
            egui::Event::Key { key, physical_key, pressed: true, repeat: false, modifiers } => {
                (modifiers.ctrl, modifiers.alt, modifiers.shift) == (ctrl, alt, shift)
                    && (*key == want || (!is_char(*key) && *physical_key == Some(want)))
            }
            _ => false,
        });
        hit.map(|k| i.events.remove(k)).is_some()
    })
}

/// Whether the key gave a letter or digit, which then counts instead of its position.
fn is_char(key: egui::Key) -> bool {
    key.name().len() == 1 && key.name().chars().all(|c| c.is_ascii_alphanumeric())
}

/// A key that `keys` allows without Ctrl or Alt (R14.34): A-Z, 0-9 and /.
fn single_key(spec: &J) -> Option<egui::Key> {
    match spec.as_str()? {
        "/" => Some(egui::Key::Slash),
        s if s.len() == 1 && s.bytes().all(|b| b.is_ascii_uppercase() || b.is_ascii_digit()) => egui::Key::from_name(s),
        _ => None,
    }
}

/// Whether the single key was pressed in this frame; takes the key press as `pressed` does.
fn single_pressed(ctx: &egui::Context, want: egui::Key) -> bool {
    ctx.input_mut(|i| {
        let hit = i.events.iter().position(|e| match e {
            egui::Event::Key { key, physical_key, pressed: true, repeat: false, modifiers } if !(modifiers.ctrl || modifiers.alt || modifiers.command) => {
                // the German keyboard has / on Shift+7
                if want == egui::Key::Slash {
                    *key == want
                } else {
                    !modifiers.shift && (*key == want || (!is_char(*key) && *physical_key == Some(want)))
                }
            }
            _ => false,
        });
        hit.map(|k| i.events.remove(k)).is_some()
    })
}

/// Takes Ctrl+Enter (⌘ on a Mac), with `plain` also Enter alone, before a multiline field makes a new
/// line of it (R14.32). A held key is taken too but counts only once.
fn take_enter(ctx: &egui::Context, plain: bool) -> bool {
    let mut hit = false;
    ctx.input_mut(|i| {
        i.events.retain(|e| match e {
            egui::Event::Key { key: egui::Key::Enter, pressed: true, repeat, modifiers, .. }
                if !modifiers.alt && !modifiers.shift && (modifiers.command || (plain && !modifiers.ctrl)) =>
            {
                hit |= !repeat;
                false
            }
            _ => true,
        })
    });
    hit
}

fn color(v: &J) -> egui::Color32 {
    v.as_str().and_then(|h| egui::Color32::from_hex(h).ok()).unwrap_or(egui::Color32::GRAY)
}

/// Colour of a stat tile's border and number and its active background (R3.44); None for neutral and unknown.
fn stat_tint(variant: &str, palette: &J) -> Option<(egui::Color32, egui::Color32)> {
    matches!(variant, "primary" | "success" | "warning" | "danger").then(|| {
        let (c, s) = (color(&palette[variant]), color(&palette["surface"]));
        // 14 % of the colour over the surface, as color-mix in web/uikit.css
        let mix = |a: u8, b: u8| ((a as u32 * 14 + b as u32 * 86) / 100) as u8;
        (c, egui::Color32::from_rgb(mix(c.r(), s.r()), mix(c.g(), s.g()), mix(c.b(), s.b())))
    })
}

/// egui's look for one mode from the theme file, mapped as the web maps it onto its components (R12.6).
fn visuals(theme: &J, dark: bool) -> egui::Visuals {
    let c = &theme[if dark { "dark" } else { "light" }];
    let col = |key: &str| color(&c[key]);
    let radius = egui::CornerRadius::same(theme["radius"].as_f64().unwrap_or(6.0).clamp(0.0, 255.0) as u8);
    let (text, border, surface) = (col("text"), col("border"), col("surface"));
    let mut v = if dark { egui::Visuals::dark() } else { egui::Visuals::light() };
    v.panel_fill = col("background");
    v.window_fill = surface;
    v.extreme_bg_color = surface; // text fields and tables
    v.faint_bg_color = col("surface_alt"); // table stripes
    v.window_stroke.color = border;
    v.window_corner_radius = radius;
    v.menu_corner_radius = radius;
    v.weak_text_color = Some(col("text_muted"));
    v.hyperlink_color = col("primary");
    v.error_fg_color = col("danger");
    v.warn_fg_color = col("warning");
    v.text_cursor.stroke.color = text;
    v.selection.bg_fill = col("selection");
    // egui draws a focused field's frame with this stroke; text on a selection gets `on_selection` where drawn
    v.selection.stroke = egui::Stroke::new(1.0, col("focus"));
    let w = &mut v.widgets;
    for state in [&mut w.noninteractive, &mut w.inactive, &mut w.hovered, &mut w.active, &mut w.open] {
        state.fg_stroke.color = text;
        state.corner_radius = radius;
    }
    w.noninteractive.bg_stroke.color = border; // separators, cards, the split's divider
    // fields and buttons; a theme without the optional colour keeps `border`
    w.inactive.bg_stroke = egui::Stroke::new(1.0, c.get("border_input").map_or(border, color));
    w.inactive.bg_fill = surface;
    w.inactive.weak_bg_fill = surface; // buttons
    w.hovered.bg_stroke.color = col("focus");
    v
}

/// Rows of a paged table: fetched from the application in pages while the user scrolls.
struct Paged {
    tx: Sender<String>,
    diag: Rc<diagnostics::Recorder>,
    id: String,
    // shortcut: pages that were scrolled past stay in memory; drop far-away pages when a
    // table with millions of rows is scrolled through completely.
    pages: HashMap<usize, Vec<J>>,
    asked: HashSet<usize>,
    total: usize,
    sort: J,
}

impl Paged {
    fn new(tx: Sender<String>, diag: Rc<diagnostics::Recorder>, id: &str) -> Self {
        Paged { tx, diag, id: id.to_string(), pages: HashMap::new(), asked: HashSet::new(), total: 0, sort: J::Null }
    }

    fn request(&mut self, offset: usize) {
        if self.asked.insert(offset) {
            let mut msg = json!({"type": "rows_request", "id": self.id, "offset": offset, "count": PAGE});
            if !self.sort.is_null() {
                msg["sort"] = self.sort.clone();
            }
            self.diag.requested();
            let _ = self.tx.send(msg.to_string());
        }
    }

    /// A row if its page is here, without asking for it.
    fn peek(&self, row: usize) -> Option<&J> {
        self.pages.get(&(row / PAGE * PAGE)).and_then(|p| p.get(row % PAGE))
    }

    /// A row for drawing: a missing page is asked for, the row stays empty until it arrives.
    fn row(&mut self, row: usize) -> Option<&J> {
        let page = row / PAGE * PAGE;
        if row < self.total && !self.pages.contains_key(&page) {
            self.request(page);
        }
        self.peek(row)
    }

    fn clear(&mut self) {
        self.pages.clear();
        self.asked.clear();
        self.request(0);
    }

    fn fill(&mut self, msg: &J) {
        if msg["reset"] == true {
            return self.clear();
        }
        let offset = msg["offset"].as_u64().unwrap_or(0) as usize;
        if offset % PAGE != 0 || !self.asked.contains(&offset) {
            return; // only what was asked for is taken
        }
        self.pages.insert(offset, msg["rows"].as_array().cloned().unwrap_or_default());
        self.total = msg["total"].as_u64().unwrap_or(0) as usize;
    }
}

/// The table cell open for typing (R14.3); it is found by its row key, so new rows may arrive meanwhile.
struct Edit {
    table: usize,
    row: J,
    column: String,
    /// `{"kind": ...}` as of an input field if the column has a `format` (R14.54), else null.
    kind: J,
    /// The value in the row, and its text as the cell showed it when it was opened.
    old: Option<J>,
    before: String,
    text: String,
    /// Why Enter or Tab did not take the text; empty once somebody types again.
    wrong: String,
    /// Not drawn yet: takes the focus and selects its text when it is.
    fresh: bool,
    /// Drawn in this frame; one that was scrolled away or hidden is taken over.
    drawn: bool,
    /// The focus went elsewhere.
    left: bool,
    /// Enter, Escape or Tab of this frame, and whether Shift was held.
    key: Option<(egui::Key, bool)>,
}

struct Rt {
    tx: Sender<String>,
    /// Incoming messages; None: the connection is gone.
    rx: Receiver<Option<String>>,
    nodes: Rc<Vec<Node>>,
    /// Number of nodes without repeat entries, and the list lengths the entries were built for (R3.49).
    base: usize,
    lens: Vec<usize>,
    theme: J,
    /// Light/dark from the init message, applied in the next frame.
    mode: Option<String>,
    state: J,
    i18n: J,
    lang: String,
    /// How dates and numbers are written (R14.52).
    region: &'static J,
    title: String,
    /// Text of each input as typed, and what was last taken from or written to the state.
    text: HashMap<usize, String>,
    shown: HashMap<usize, String>,
    /// Live inputs with keys typed but not sent yet: time of the last key.
    edited: HashMap<usize, Instant>,
    /// Message of the input's own validation; empty when it passed.
    errors: HashMap<usize, String>,
    /// Texts that are no date, time or number and that the application was told about (R14.56).
    refused: HashMap<usize, String>,
    /// Drawing a child of a row that does not grow: a multiline input in it must not take all the width (R14.57).
    tight: bool,
    /// Values of elements that are not bound to the state.
    tab: HashMap<usize, usize>,
    flags: HashMap<usize, bool>,
    sel: HashMap<usize, J>,
    /// Local sort order of tables that are not paged: column key, descending.
    sort: HashMap<usize, (String, bool)>,
    /// Open rows of each tree table, by row_key as JSON text (R3.53).
    open: HashMap<usize, HashSet<String>>,
    /// What `rows` worked out for each table (R14.39). Whatever changes `state`, `sort` or `open` clears it.
    // shortcut: any change clears all tables; clear by path if a table with many thousand rows stutters while typing elsewhere
    listing: std::cell::RefCell<HashMap<usize, Rc<Vec<J>>>>,
    /// Selection of each table in the last frame, to scroll to a new one (R3.34).
    last_sel: HashMap<usize, J>,
    paged: HashMap<usize, Paged>,
    /// Last text for the screen reader, and the table that had the keyboard focus in the last frame.
    said: String,
    heard: Option<usize>,
    /// Natural size of each child of a row or column with growing children, from the last frame (R12.8).
    sizes: HashMap<usize, egui::Vec2>,
    /// Ratio of each split the user dragged, until the next `init` (R3.4).
    ratios: HashMap<usize, f32>,
    /// Column widths each table with a `view` was laid out for, and whether the mouse button was
    /// released in the last frame: only then a different width is the user's (R14.15).
    arranged: HashMap<usize, (Vec<Option<f32>>, bool)>,
    /// Each image element's source and its picture, decoded once per new source (R3.40).
    images: HashMap<usize, (String, Option<egui::TextureHandle>)>,
    /// Scope whose shortcuts work in this frame: an open dialog, else the window (0) (R3.32).
    keys: usize,
    /// Rows a page key moves in each table, from its height in the last frame (R3.46).
    pages: HashMap<usize, i64>,
    /// `window` messages for the next frame, which has the window's context (R5.17).
    window: Vec<J>,
    /// Keyboard focus of the window in the last frame, for on_blur (R3.47).
    focused: Option<bool>,
    /// Whether the log already says that a window command had no effect here.
    noted: bool,
    /// The tray as last worked out, its running service, and the clicks it sends back (R3.48).
    tray: Option<J>,
    #[cfg(target_os = "linux")]
    tray_on: Option<TrayHandle>,
    clicks: (Sender<(J, J)>, Receiver<(J, J)>),
    /// System messages for the next frame, and the thread that shows them (R14.35).
    notes: Vec<J>,
    #[cfg(target_os = "linux")]
    desktop: Option<Sender<J>>,
    /// The multiline input with `on_submit` that had the focus in the last frame, and the one to
    /// submit in this frame (R14.32).
    enter: Option<(usize, egui::Id)>,
    sent: Option<usize>,
    /// Whether a select had the focus in the last frame: single keys are its own then (R14.34).
    select_focus: bool,
    focus: Option<usize>,
    editing: Option<Edit>,
    toast: Option<(String, String, Option<Instant>)>,
    /// Messages that came while a mouse button was down, in order (R14.10).
    held: Vec<String>,
    quit: bool,
    code: Rc<std::cell::Cell<i32>>,
    /// R14.17
    diag: Rc<diagnostics::Recorder>,
}

impl Rt {
    fn new(tx: Sender<String>, rx: Receiver<Option<String>>, code: Rc<std::cell::Cell<i32>>) -> Self {
        Rt {
            tx,
            rx,
            nodes: Rc::new(Vec::new()),
            base: 0,
            lens: Vec::new(),
            theme: J::Null,
            mode: None,
            state: J::Null,
            i18n: J::Null,
            lang: String::new(),
            region: rules::region(""),
            title: String::new(),
            text: HashMap::new(),
            shown: HashMap::new(),
            edited: HashMap::new(),
            errors: HashMap::new(),
            refused: HashMap::new(),
            tight: false,
            tab: HashMap::new(),
            flags: HashMap::new(),
            sel: HashMap::new(),
            sort: HashMap::new(),
            open: HashMap::new(),
            listing: Default::default(),
            last_sel: HashMap::new(),
            sizes: HashMap::new(),
            ratios: HashMap::new(),
            arranged: HashMap::new(),
            images: HashMap::new(),
            keys: 0,
            pages: HashMap::new(),
            window: Vec::new(),
            focused: None,
            noted: false,
            tray: None,
            #[cfg(target_os = "linux")]
            tray_on: None,
            clicks: channel(),
            notes: Vec::new(),
            #[cfg(target_os = "linux")]
            desktop: None,
            enter: None,
            sent: None,
            select_focus: false,
            paged: HashMap::new(),
            said: String::new(),
            heard: None,
            focus: None,
            editing: None,
            toast: None,
            held: Vec::new(),
            quit: false,
            code,
            diag: Rc::new(diagnostics::Recorder::new()),
        }
    }

    fn send(&self, msg: J) {
        let _ = self.tx.send(msg.to_string());
    }

    fn txt(&self, v: &J) -> String {
        v.as_str().map(|s| rules::text(s, &self.i18n, &self.state, self.region)).unwrap_or_default()
    }

    /// Adds the element's `tooltip`, if it has one.
    fn tip(&self, el: &J, response: egui::Response) -> egui::Response {
        let tip = self.txt(&el["tooltip"]);
        if tip.is_empty() { response } else { response.on_hover_text(tip) }
    }

    /// Shows a message in the window; `timeout` in seconds, 0 keeps it until it is closed.
    fn show_toast(&mut self, note: &J) {
        let level = note["level"].as_str().unwrap_or("info").to_string();
        let seconds = note["timeout"].as_f64().unwrap_or(if level == "error" { 0.0 } else { 4.0 });
        let until = (seconds > 0.0).then(|| Instant::now() + Duration::from_secs_f64(seconds));
        // shortcut: one message at a time, a new one replaces the one shown
        self.toast = Some((note["text"].as_str().unwrap_or("").to_string(), level, until));
    }

    /// Clicks on the tray and on system messages, and messages the desktop did not take.
    fn take_clicks(&mut self, nodes: &[Node]) {
        while let Ok((item, source)) = self.clicks.1.try_recv() {
            if item["type"] == "notify" {
                self.show_toast(&item);
                continue;
            }
            self.flush(nodes);
            self.act(&item, &source, None, nodes);
        }
    }

    fn on(&self, el: &J, key: &str) -> bool {
        rules::cond(el.get(key), &self.state)
    }

    /// Writes a value into the state and tells the application; false if nothing changed.
    fn change(&mut self, path: &str, value: J) -> bool {
        if rules::same(rules::get(&self.state, path).unwrap_or(&J::Null), &value) {
            return false;
        }
        rules::apply_patch(&mut self.state, &[json!({"path": path, "value": value})]);
        self.listing.get_mut().clear();
        if !self.held.is_empty() {
            // once more after the held messages: they are older than this value and must not undo it
            // "own": the diagnostics leave it out
            self.held.push(json!({"type": "patch", "own": true, "ops": [{"path": path, "value": value}]}).to_string());
        }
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

    /// Event `key` of an element; inside a repeat entry with `data.index` (R3.49) and
    /// `data.indexes`, all levels outer first (R3.52).
    fn fire(&self, el: &J, key: &str, data: Option<J>) {
        if key != "on_focus" {
            let what = if key == "on_submit" { "submit" } else { el["type"].as_str().unwrap_or("") };
            self.diag.used(what, &el["_no"], key == "on_edit");
        }
        self.event(&el[key], &el["id"], indexed(el, data));
    }

    /// Bound: writes the value and says whether it changed. Unbound: always true.
    fn changed(&mut self, el: &J, key: &str, value: &J) -> bool {
        match rules::binding(el, key) {
            Some(path) => self.change(&path, value.clone()),
            None => true,
        }
    }

    // view (R14.15): what the user arranged in a table or split. It may come from an old file, so
    // everything read from it is checked here; what does not fit is as in the template.

    fn view(&self, el: &J) -> Option<&J> {
        rules::get(&self.state, &rules::binding(el, "view")?)
    }

    fn view_width(&self, el: &J, key: &str) -> Option<f64> {
        self.view(el)?["widths"][key].as_f64().filter(|w| (20.0..=4000.0).contains(w))
    }

    fn view_ratio(&self, el: &J) -> Option<f32> {
        self.view(el)?["ratio"].as_f64().filter(|r| (0.1..=0.9).contains(r)).map(|r| r as f32)
    }

    fn view_sort(&self, el: &J) -> Option<(String, bool)> {
        let sort = &self.view(el)?["sort"];
        let key = sort["key"].as_str()?;
        let known = el["columns"].as_array()?.iter().any(|c| c["sortable"] == true && c["key"] == key);
        (known && (sort["dir"] == "asc" || sort["dir"] == "desc")).then(|| (key.to_string(), sort["dir"] == "desc"))
    }

    /// Keeps one part of the view; nothing without `view`.
    fn remember(&mut self, el: &J, part: &str, value: J) {
        let Some(path) = rules::binding(el, "view") else { return };
        let mut view = self.view(el).filter(|v| v.is_object()).cloned().unwrap_or_else(|| json!({}));
        view[part] = value;
        self.change(&path, view);
    }

    fn sorted(&self, n: usize) -> Option<(String, bool)> {
        match self.paged.get(&n) {
            Some(p) => p.sort["key"].as_str().map(|k| (k.to_string(), p.sort["dir"] == "desc")),
            None => self.sort.get(&n).cloned(),
        }
    }

    fn set_sort(&mut self, n: usize, sort: Option<(String, bool)>) {
        self.listing.get_mut().clear();
        match (self.paged.get_mut(&n), sort) {
            (Some(p), sort) => {
                p.sort = sort.map_or(J::Null, |(k, desc)| json!({"key": k, "dir": if desc { "desc" } else { "asc" }}));
                p.clear();
            }
            (None, Some(sort)) => {
                self.sort.insert(n, sort);
            }
            (None, None) => {
                self.sort.remove(&n);
            }
        }
    }

    /// Sorts the tables as their view says, after another window or the application changed it.
    fn follow_sorts(&mut self) {
        for (n, node) in self.nodes.clone().iter().enumerate() {
            if node.el["type"] == "table" && node.el["view"].is_string() {
                let sort = self.view_sort(&node.el);
                if sort != self.sorted(n) {
                    self.set_sort(n, sort);
                }
            }
        }
    }

    /// A click on a button or menu entry `item`: saves the table named by `csv`, sends `on_click` (with
    /// the keys of the rows that the table named by `shown` shows), starts or saves the diagnostics.
    fn act(&mut self, item: &J, source: &J, mut data: Option<J>, nodes: &[Node]) {
        if let Some(id) = item["shown"].as_str() {
            data.get_or_insert_with(|| json!({}))["shown"] = self.shown_keys(id, nodes).into();
        }
        self.diag.used(item["type"].as_str().unwrap_or("entry"), &item["_no"], false);
        if let Some(id) = item["csv"].as_str() {
            self.save_csv(id, nodes);
        }
        self.event(&item["on_click"], source, data);
        if item["diagnostics"] == true {
            self.toggle_diagnostics(nodes);
        }
    }

    /// The first click starts the recording, the second one saves it (R14.17).
    fn toggle_diagnostics(&mut self, nodes: &[Node]) {
        match self.diagnostics(nodes) {
            None => self.diag.start(),
            Some(text) => {
                // cancelled or not written: the recording is still there
                if self.save_file("uikit-diagnostics", "json", text) {
                    self.diag.stop();
                }
            }
        }
    }

    /// The diagnostics file with the sizes of the tables; None: nothing is recorded.
    fn diagnostics(&self, nodes: &[Node]) -> Option<String> {
        let tables: Vec<(u64, usize, usize)> = nodes[..self.base]
            .iter()
            .enumerate()
            .filter(|(_, node)| node.el["type"] == "table")
            .map(|(n, node)| {
                let rows = match self.paged.get(&n) {
                    Some(p) => p.total,
                    None => rules::binding(&node.el, "rows").and_then(|p| rules::get(&self.state, &p)?.as_array().map(Vec::len)).unwrap_or(0),
                };
                (node.el["_no"].as_u64().unwrap_or(0), rows, node.el["columns"].as_array().map_or(0, Vec::len))
            })
            .collect();
        self.diag.file(&tables)
    }

    fn shown_keys(&self, id: &str, nodes: &[Node]) -> Vec<J> {
        let Some(n) = nodes.iter().position(|b| b.el["type"] == "table" && b.el["id"] == id) else { return Vec::new() };
        let el = &nodes[n].el;
        self.listed(n, el, true).iter().map(|row| row[row_key(el)].clone()).collect()
    }

    /// The CSV file of a table (R14.13), from the state, so it also works for a table in a hidden tab.
    fn csv(&self, id: &str, nodes: &[Node]) -> Option<String> {
        let n = nodes.iter().position(|b| b.el["type"] == "table" && b.el["id"] == id)?;
        let el = &nodes[n].el;
        let columns = self.columns(el);
        let titles: Vec<String> = columns.iter().map(|c| self.txt(&c["title"])).collect();
        Some(rules::csv(&self.listed(n, el, true), &columns, &titles, self.region))
    }

    fn save_csv(&mut self, id: &str, nodes: &[Node]) {
        match self.csv(id, nodes) {
            Some(text) => {
                self.save_file(id, "csv", text);
            }
            None => eprintln!("uikit-native:csv: no table '{id}'"),
        }
    }

    /// Asks where to save `text` as <name>_<today>.<ext>; false: cancelled or not written.
    // shortcut: the dialog blocks the window until it closes, as for `choose_file`.
    fn save_file(&mut self, name: &str, ext: &str, text: String) -> bool {
        let name = format!("{name}_{}.{ext}", jiff::ZonedDateTime::now().date());
        let Some(path) = rfd::FileDialog::new().add_filter(ext.to_uppercase(), &[ext]).set_file_name(name).save_file() else { return false };
        let written = std::fs::write(&path, text);
        if let Err(e) = &written {
            eprintln!("uikit-native:{ext} not saved: {e}");
            self.toast = Some((format!("{}: {e}", path.display()), "error".to_string(), None));
        }
        written.is_ok()
    }

    /// The columns of a table that are visible now.
    fn columns<'a>(&self, el: &'a J) -> Vec<&'a J> {
        el["columns"].as_array().into_iter().flatten().filter(|c| self.on(c, "visible")).collect()
    }

    /// The words a table is filtered by (R14.12).
    fn words(&self, el: &J) -> Vec<String> {
        rules::binding(el, "filter").map(|p| rules::words(&rules::show(rules::get(&self.state, &p)))).unwrap_or_default()
    }

    /// The rows of a table that is not paged, in the order they are shown; while filtering every
    /// tree row is open. Worked out once and kept until something changes (`listing`).
    fn rows(&self, n: usize, el: &J) -> Rc<Vec<J>> {
        if let Some(rows) = self.listing.borrow().get(&n) {
            return rows.clone();
        }
        let rows = Rc::new(self.listed(n, el, !self.words(el).is_empty()));
        self.listing.borrow_mut().insert(n, rows.clone());
        rows
    }

    /// The rows that pass the filter, sorted; `all`: with the children of closed tree rows too.
    fn listed(&self, n: usize, el: &J, all: bool) -> Vec<J> {
        let rows = rules::binding(el, "rows")
            .and_then(|p| rules::get(&self.state, &p).and_then(J::as_array).cloned())
            .unwrap_or_default();
        let tree = el["tree"] == true;
        let rows = rules::filter_rows(rows, &self.columns(el), &self.words(el), tree, self.region);
        let mut out = Vec::new();
        let none = HashSet::new();
        let open = match (tree, all) {
            (true, true) => None,
            (true, false) => Some(self.open.get(&n).unwrap_or(&none)),
            _ => Some(&none),
        };
        tree_rows(rows, self.sort.get(&n), open, row_key(el), 0, &mut out);
        out
    }

    fn key_at(&self, n: usize, el: &J, row: usize) -> Option<J> {
        let data = match self.paged.get(&n) {
            Some(paged) => paged.peek(row).cloned(),
            None => self.rows(n, el).get(row).cloned(),
        };
        data.and_then(|d| d.get(row_key(el)).cloned())
    }

    fn selected(&self, n: usize, el: &J) -> J {
        match rules::binding(el, "selected") {
            Some(path) => rules::get(&self.state, &path).cloned(),
            None => self.sel.get(&n).cloned(),
        }
        .unwrap_or(J::Null)
    }

    /// The secret inputs of a window or dialog as {"secrets": {id: text}}; empties them.
    fn take_secrets(&mut self, nodes: &[Node], scope: usize) -> Option<J> {
        let mut secrets = serde_json::Map::new();
        for (n, node) in nodes.iter().enumerate() {
            if node.scope == scope && node.el["type"] == "input" && node.el["secret"] == true {
                let text = self.text.remove(&n).unwrap_or_default();
                secrets.insert(node.el["id"].as_str().unwrap_or("").to_string(), J::String(text));
            }
        }
        (!secrets.is_empty()).then(|| json!({"secrets": secrets}))
    }

    /// The value of an input in the state.
    fn stored(&self, el: &J) -> Option<&J> {
        rules::binding(el, "value").and_then(|p| rules::get(&self.state, &p))
    }

    /// The text an input shows for it.
    fn entry(&self, el: &J) -> String {
        rules::entry(el, self.stored(el), self.region)
    }

    /// The neutral value of this text; None: it is no date, time or number (R14.53).
    fn typed(&self, el: &J, text: &str) -> Option<J> {
        rules::typed(el, text, self.region, self.stored(el))
    }

    fn invalid(&self) -> &'static str {
        if self.lang == "de" { "Ungültiger Wert" } else { "Invalid value" }
    }

    /// How a date, time or number is typed, for the end of a message: " (DD.MM.YYYY)".
    fn form(&self, el: &J) -> String {
        rules::regional(el).map(|kind| format!(" ({})", rules::hint(kind, self.region, self.lang == "de"))).unwrap_or_default()
    }

    /// Checks one input and shows or clears its message.
    fn check(&mut self, n: usize, el: &J) -> bool {
        // a field never drawn is checked with the value it would show
        let text = self.text.get(&n).cloned().unwrap_or_else(|| self.entry(el));
        let off = |key: &str| el.get(key).is_some_and(|c| !rules::cond(Some(c), &self.state));
        let value = self.typed(el, &text);
        let ok = off("visible") || off("enabled") || value.as_ref().is_some_and(|v| rules::valid(el, v));
        let mut message = match (ok, el["message"].as_str()) {
            (true, _) => String::new(),
            (false, Some(m)) => rules::text(m, &self.i18n, &self.state, self.region),
            (false, None) => self.invalid().to_string(),
        };
        if !ok && value.is_none() {
            message.push_str(&self.form(el));
        }
        self.errors.insert(n, message);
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

    /// Takes over the typed text of one bound input if it differs from what was last set.
    fn commit(&mut self, n: usize, el: &J) {
        self.edited.remove(&n);
        let Some(path) = rules::binding(el, "value") else { return };
        // never drawn (a tab not opened yet): nothing typed, the state stays as it is (TaxMe G19)
        let Some(text) = self.text.get(&n).cloned() else { return };
        // a refused text that was deleted looks like nothing typed too, but the application has to know
        if self.shown.get(&n) == Some(&text) && !self.refused.contains_key(&n) {
            return;
        }
        let typed = self.typed(el, &text);
        let nope = typed.is_none().then(|| text.clone());
        let value = match typed {
            Some(value) => {
                let shown = rules::entry(el, Some(&value), self.region); // 1.2.26 becomes 01.02.2026
                self.text.insert(n, shown.clone());
                self.shown.insert(n, shown);
                value
            }
            // not understood: the application gets nothing, as from the web, the field keeps the text and its message
            None => {
                self.shown.insert(n, String::new());
                if el["kind"] == "number" { J::Null } else { json!("") }
            }
        };
        let changed = self.change(&path, value.clone());
        self.check(n, el);
        let told = self.refused.get(&n) == nope.as_ref();
        let mut data = json!({"value": value});
        match nope {
            Some(text) => {
                data["invalid"] = J::Bool(true); // never the text itself (R14.56)
                self.refused.insert(n, text);
            }
            None => drop(self.refused.remove(&n)),
        }
        if changed || !told {
            self.fire(el, "on_change", Some(data));
        }
    }

    /// Takes over what the user typed in any input or table cell; runs before every event.
    fn flush(&mut self, nodes: &[Node]) {
        for (n, node) in nodes.iter().enumerate() {
            if node.el["type"] == "input" {
                self.commit(n, &node.el);
            }
        }
        self.commit_cell(nodes);
    }

    /// The row of table `n` with this key, if it is shown or its page is loaded.
    fn row_of(&self, n: usize, el: &J, row: &J) -> Option<J> {
        let mine = |d: &J| !row.is_null() && rules::same(&d[row_key(el)], row);
        match self.paged.get(&n) {
            Some(p) => p.pages.values().flatten().find(|d| mine(d)).cloned(),
            None => self.rows(n, el).iter().find(|d| mine(d)).cloned(),
        }
    }

    /// Hands a text to the screen reader; it only notices a changed one.
    fn say(&mut self, mut text: String) {
        if text == self.said {
            text.push(' ');
        }
        self.said = text;
    }

    /// What is read out of a row, as in the web: the values of the visible columns, a set checkbox by its title.
    fn spoken(&self, el: &J, data: &J) -> String {
        let cells = self.columns(el).into_iter().map(|c| {
            let value = data.get(c["key"].as_str().unwrap_or(""));
            match c.get("badges") {
                _ if c["edit"] == "checkbox" => if rules::truthy(value) { self.txt(&c["title"]) } else { String::new() },
                Some(map) => badges(value, map).into_iter().map(|(text, _)| text).collect::<Vec<_>>().join(" "),
                None => rules::format(value, c["format"].as_str(), self.region, true),
            }
        });
        cells.filter(|text| !text.is_empty()).collect::<Vec<_>>().join(", ")
    }

    /// Opens a text cell of table `n` for typing; nothing happens when the row is not there.
    fn open_cell(&mut self, n: usize, el: &J, row: J, column: &str) {
        let Some(data) = self.row_of(n, el, &row) else { return };
        let format = column_of(el, column)["format"].as_str();
        let kind = format.map_or(J::Null, |f| json!({"kind": f.split(':').next()}));
        let old = data.get(column).cloned();
        let before = rules::entry(&kind, old.as_ref(), self.region);
        let (column, text) = (column.to_string(), before.clone());
        self.editing = Some(Edit { table: n, row, column, kind, old, before, text, wrong: String::new(), fresh: true, drawn: true, left: false, key: None });
    }

    /// The neutral value of the open cell; None: its text is no date, time or number.
    fn cell_value(&self, e: &Edit) -> Option<J> {
        if e.text == e.before { Some(e.old.clone().unwrap_or(J::Null)) } else { rules::typed(&e.kind, &e.text, self.region, e.old.as_ref()) }
    }

    /// Closes the open cell and tells the application a changed text; it changes the row or leaves
    /// it. False when no cell was open or its row is gone meanwhile, the text is dropped then.
    fn commit_cell(&mut self, nodes: &[Node]) -> bool {
        let Some(e) = self.editing.take() else { return false };
        let el = &nodes[e.table].el;
        // of a paged table only some rows are here, so the application decides
        let known = self.paged.contains_key(&e.table)
            || rules::binding(el, "rows").is_some_and(|p| has_row(rules::get(&self.state, &p), row_key(el), &e.row));
        match self.cell_value(&e) {
            _ if !known || e.text == e.before => {}
            // the same number written another way is no edit
            Some(value) if e.old.as_ref().is_some_and(|old| rules::same(old, &value)) => {}
            Some(value) => self.fire(el, "on_edit", Some(json!({"row_key": e.row, "key": e.column, "value": value}))),
            None => {
                let kept = if self.lang == "de" { "Eingabe nicht übernommen" } else { "Input not taken over" };
                let text = format!("{kept}: {}{}", self.txt(&column_of(el, &e.column)["title"]), self.form(&e.kind));
                self.show_toast(&json!({"level": "warning", "text": text}));
            }
        }
        known
    }

    fn click(&mut self, n: usize, nodes: &[Node]) {
        self.flush(nodes);
        let node = &nodes[n];
        if node.el["validate"] != true || self.validate(nodes, node.scope) {
            let secrets = self.take_secrets(nodes, node.scope);
            self.act(&node.el, &node.el["id"], indexed(&node.el, secrets), nodes);
        }
    }

    /// Enter in a single-line input.
    fn submit(&mut self, n: usize, nodes: &[Node]) {
        let node = &nodes[n];
        // without on_submit, Enter clicks the default button of the window or dialog
        let default = nodes.iter().position(|b| b.scope == node.scope && b.el["type"] == "button" && b.el["default"] == true);
        match default.filter(|_| !node.el["on_submit"].is_string()) {
            // shortcut: only the button's own visible/enabled count, not those of its parents
            Some(k) => {
                if self.on(&nodes[k].el, "visible") && self.on(&nodes[k].el, "enabled") {
                    self.click(k, nodes);
                }
            }
            None => {
                self.flush(nodes);
                if self.validate(nodes, node.scope) {
                    let secrets = self.take_secrets(nodes, node.scope);
                    self.fire(&node.el, "on_submit", secrets);
                }
            }
        }
    }

    /// Selects a row of table `n` as the user did; `scroll`: bring it into view (keys, not clicks).
    fn select_row(&mut self, n: usize, el: &J, k: J, nodes: &[Node], scroll: bool) {
        self.flush(nodes);
        if rules::same(&self.selected(n, el), &k) {
            return;
        }
        self.sel.insert(n, k.clone());
        if let Some(path) = rules::binding(el, "selected") {
            self.change(&path, k.clone());
        }
        if !scroll {
            self.last_sel.insert(n, k.clone()); // a clicked row is in view already
        }
        self.fire(el, "on_select", Some(json!({"row_key": k})));
    }

    /// An arrow or page key moves the selection of table `n`, from the table or from an input with
    /// `navigates` (R3.46), and has the row read out.
    fn navigate(&mut self, n: usize, key: egui::Key, nodes: &[Node]) {
        let el = &nodes[n].el;
        let page = self.pages.get(&n).copied().unwrap_or(1);
        let step = match key {
            egui::Key::ArrowDown => 1,
            egui::Key::ArrowUp => -1,
            egui::Key::PageDown => page,
            egui::Key::PageUp => -page,
            _ => return,
        };
        let id = row_key(el);
        let keys: Vec<Option<J>> = match self.paged.get(&n) {
            Some(p) => (0..p.total).map(|r| p.peek(r).and_then(|d| d.get(id).cloned())).collect(),
            None => self.rows(n, el).iter().map(|d| d.get(id).cloned()).collect(),
        };
        let selected = self.selected(n, el);
        let at = keys.iter().position(|k| k.as_ref().is_some_and(|k| rules::same(k, &selected)));
        let Some(to) = next_row(at, step, keys.len()) else { return };
        if let Some(p) = self.paged.get_mut(&n) {
            p.row(to); // asks for its page if that is missing
        }
        // a row not loaded yet: as far as the loaded ones go, the next key press gets further
        let from = at.unwrap_or(to);
        let near = if to < from { (to..=from).find(|&r| keys[r].is_some()) } else { (from..=to).rev().find(|&r| keys[r].is_some()) };
        let Some(k) = near.and_then(|r| keys[r].clone()).filter(|k| !rules::same(k, &selected)) else { return };
        if let Some(data) = self.row_of(n, el, &k) {
            self.say(self.spoken(el, &data));
        }
        self.select_row(n, el, k, nodes, true);
    }

    /// A `window` message of the application (R5.17), in the order size, position, on_top, maximized, visible, focus.
    fn window_cmd(&mut self, ctx: &egui::Context, msg: &J) {
        use egui::ViewportCommand as V;
        // winit uses Wayland whenever it is there
        let wayland = cfg!(target_os = "linux") && std::env::var_os("WAYLAND_DISPLAY").is_some();
        let (ppp, monitor, current) = ctx.input(|i| {
            let v = i.viewport();
            (v.native_pixels_per_point.unwrap_or(1.0), v.monitor_size, v.outer_rect.or(v.inner_rect).map(|r| r.size()))
        });
        let pair = |v: &J| Some(egui::vec2(v[0].as_f64()? as f32, v[1].as_f64()? as f32) / ppp);
        let mut size = current.unwrap_or_default();
        if let Some(s) = pair(&msg["size"]) {
            size = monitor.map_or(s, |m| s.min(m));
            ctx.send_viewport_cmd(V::InnerSize(size));
        }
        let mut note = |what: &str| {
            if !self.noted {
                eprintln!("uikit-native:window: {what}");
                self.noted = true;
            }
        };
        if wayland && (msg.get("position").is_some() || msg["focus"] == true) {
            note("position and focus have no effect on Wayland");
        } else if msg["position"] == "pointer" {
            match pointer() {
                Some(at) => ctx.send_viewport_cmd(V::OuterPosition(keep_on_screen(at / ppp, size, monitor))),
                None => note("the mouse position is only known under X11"),
            }
        } else if let Some(at) = pair(&msg["position"]) {
            ctx.send_viewport_cmd(V::OuterPosition(keep_on_screen(at, size, monitor)));
        }
        if let Some(top) = msg["on_top"].as_bool() {
            ctx.send_viewport_cmd(V::WindowLevel(if top { egui::WindowLevel::AlwaysOnTop } else { egui::WindowLevel::Normal }));
        }
        if let Some(max) = msg["maximized"].as_bool() {
            ctx.send_viewport_cmd(V::Maximized(max));
        }
        if let Some(visible) = msg["visible"].as_bool() {
            ctx.send_viewport_cmd(V::Visible(visible));
        }
        if msg["focus"] == true && !wayland {
            ctx.send_viewport_cmd(V::Focus);
        }
        ctx.request_repaint();
    }

    /// Starts, updates or ends the tray so that it shows the template's `tray` with the current state (R3.48).
    fn sync_tray(&mut self, ctx: &egui::Context, nodes: &[Node]) {
        let model = nodes.iter().find(|n| n.el["type"] == "tray").map(|n| {
            json!({
                "id": n.el["id"],
                "on_click": n.el["on_click"],
                "icon": self.txt(&n.el["icon"]),
                "tooltip": self.txt(&n.el["tooltip"]),
                "items": context_items(n.el["items"].as_array().map(Vec::as_slice).unwrap_or(&[]), &self.i18n, &self.state, self.region),
            })
        });
        if model == self.tray {
            return;
        }
        self.tray = model.clone();
        #[cfg(target_os = "linux")]
        match (model, self.tray_on.take()) {
            (None, Some(on)) => drop(on.shutdown()),
            (Some(model), Some(on)) => {
                let icon = Tray::icon(&model["icon"]);
                on.update(|t| {
                    t.icon = icon;
                    t.model = model;
                });
                self.tray_on = Some(on);
            }
            (Some(model), None) => {
                use ksni::blocking::TrayMethods;
                let tray = Tray { icon: Tray::icon(&model["icon"]), model, clicks: self.clicks.0.clone(), ctx: ctx.clone() };
                // e.g. GNOME without the AppIndicator extension: the window works on without the tray
                match tray.spawn() {
                    Ok(on) => self.tray_on = Some(on),
                    Err(e) => eprintln!("uikit-native:tray not shown: {e:?}"),
                }
            }
            (None, None) => {}
        }
        #[cfg(not(target_os = "linux"))]
        if model.is_some() {
            let _ = ctx;
            eprintln!("uikit-native:tray ignored: only on Linux");
        }
    }

    /// Builds the element tree for an init message and replaces the one shown so far.
    fn build(&mut self, init: &J) -> Result<(), (&'static str, String)> {
        self.diag.mark("init", Instant::now());
        if init["protocol"] != 1 {
            return Err(("protocol_mismatch", format!("this program speaks protocol 1, the application {}", init["protocol"])));
        }
        let template = &init["template"];
        if template["uikit"] != 1 || template["root"]["type"] != "window" {
            return Err(("template_invalid", "not a uikit template of format 1 with a window as root".into()));
        }
        let missing = unsupported(&template["root"]);
        if !missing.is_empty() {
            return Err(("web_only", format!("the native renderer cannot show: {}", missing.join(", "))));
        }
        let mut nodes = Vec::new();
        let mut root = template["root"].clone();
        self.diag.elements.set(diagnostics::number(&mut root));
        flatten(&root, 0, &mut nodes);
        self.paged.clear();
        self.ratios.clear();
        self.arranged.clear();
        for (n, node) in nodes.iter().enumerate() {
            if node.el["type"] == "table" && node.el["paged"] == true {
                self.paged.insert(n, Paged::new(self.tx.clone(), self.diag.clone(), node.el["id"].as_str().unwrap_or("")));
            }
        }
        self.nodes = Rc::new(nodes);
        self.theme = init["theme"].clone();
        self.mode = Some(init["mode"].as_str().unwrap_or("system").to_string());
        self.state = init["state"].clone();
        self.i18n = init["i18n"].clone();
        self.lang = init["lang"].as_str().unwrap_or("en").to_string();
        self.region = init["region"].as_str().map_or_else(|| rules::region(&device_region()), rules::region);
        // shortcut: a new init (language, light/dark) forgets typed text and table settings
        // without a `view`, upgrade if users lose input on a language switch.
        for map in [&mut self.text, &mut self.shown, &mut self.errors, &mut self.refused] {
            map.clear();
        }
        self.edited.clear();
        self.editing = None;
        self.tab.clear();
        self.flags.clear();
        self.sel.clear();
        self.sort.clear();
        self.open.clear();
        self.listing.get_mut().clear();
        self.last_sel.clear();
        self.base = self.nodes.len();
        self.lens = Vec::new();
        self.follow_sorts();
        for paged in self.paged.values_mut() {
            paged.request(0); // a sorted one has asked already
        }
        // once for each remembered sort, so the application sorts its rows
        for (n, node) in self.nodes.iter().enumerate().filter(|(_, node)| node.el["view"].is_string()) {
            if let Some((key, desc)) = self.sorted(n) {
                // not `fire`: the user did nothing
                let data = json!({"key": key, "dir": if desc { "desc" } else { "asc" }});
                self.event(&node.el["on_sort"], &node.el["id"], indexed(&node.el, Some(data)));
            }
        }
        self.regrow();
        self.diag.mark("built", Instant::now());
        Ok(())
    }

    /// Rebuilds the repeat entries when a list changed its length; what the old entries kept
    /// locally (typed text, sizes, pictures) is dropped (R3.49).
    // shortcut: entries are matched by position and a field in them loses the focus; key them when a list gets reordered while typing
    fn regrow(&mut self) {
        if lengths(&self.nodes, &self.state) == self.lens {
            return;
        }
        self.nodes = Rc::new(entries(&self.nodes, self.base, &self.state));
        self.lens = lengths(&self.nodes, &self.state);
        let base = self.base;
        let keep = |k: &usize| *k < base;
        self.text.retain(|k, _| keep(k));
        self.shown.retain(|k, _| keep(k));
        self.edited.retain(|k, _| keep(k));
        self.errors.retain(|k, _| keep(k));
        self.refused.retain(|k, _| keep(k));
        self.flags.retain(|k, _| keep(k));
        self.sel.retain(|k, _| keep(k));
        self.sizes.retain(|k, _| keep(k));
        self.images.retain(|k, _| keep(k));
        // tabs and tables in entries (R3.56): unbound, they start over as in the web
        self.tab.retain(|k, _| keep(k));
        self.sort.retain(|k, _| keep(k));
        self.open.retain(|k, _| keep(k));
        self.last_sel.retain(|k, _| keep(k));
        self.pages.retain(|k, _| keep(k));
        self.focus = self.focus.filter(keep);
        self.editing = self.editing.take().filter(|e| keep(&e.table));
    }

    /// Takes in what the application sent. While a mouse button is down, and in the frame of its release,
    /// nothing may move: the button would slip away from under the pointer and the click be lost (R14.10).
    fn receive(&mut self, ctx: &egui::Context) {
        let busy = ctx.input(|i| i.pointer.any_down() || i.pointer.any_released());
        if !busy {
            for text in std::mem::take(&mut self.held) {
                self.on_message(&text);
            }
        }
        loop {
            match self.rx.try_recv() {
                Ok(Some(text)) if busy && !at_once(&text) => self.held.push(text),
                Ok(Some(text)) => self.on_message(&text),
                Ok(None) | Err(TryRecvError::Disconnected) => {
                    self.quit = true;
                    break;
                }
                Err(TryRecvError::Empty) => break,
            }
        }
        if !self.held.is_empty() && !ctx.input(|i| i.pointer.any_down()) {
            ctx.request_repaint();
        }
    }

    /// A text that is no date, time or number goes when the application sets the value (R14.53). `input` would not
    /// notice: the state holds nothing for such a text, and an emptied value is nothing too.
    fn refill(&mut self, ops: &J) {
        let nodes = self.nodes.clone();
        for (n, node) in nodes.iter().enumerate() {
            let Some(path) = rules::regional(&node.el).and_then(|_| rules::binding(&node.el, "value")) else { continue };
            let set = |op: &J| op["path"].as_str().is_some_and(|p| path == p || path.starts_with(&format!("{p}.")));
            let refused = self.text.get(&n).is_some_and(|text| self.typed(&node.el, text).is_none());
            if refused && !self.edited.contains_key(&n) && ops.as_array().is_some_and(|ops| ops.iter().any(set)) {
                let text = self.entry(&node.el);
                self.text.insert(n, text.clone());
                self.shown.insert(n, text);
                self.errors.remove(&n);
                self.refused.remove(&n);
            }
        }
    }

    /// A message of the application.
    fn on_message(&mut self, text: &str) {
        let Ok(msg) = serde_json::from_str::<J>(text) else {
            return self.send(json!({"type": "error", "code": "bad_message", "message": "not JSON"}));
        };
        let arrived = self.diag.arrived(&msg, text.len());
        match msg["type"].as_str().unwrap_or("") {
            "init" => {
                if let Err((code, message)) = self.build(&msg) {
                    eprintln!("uikit-native:{code}: {message}");
                    self.send(json!({"type": "error", "code": code, "message": message}));
                    self.code.set(2);
                    self.quit = true;
                }
            }
            "patch" => {
                rules::apply_patch(&mut self.state, msg["ops"].as_array().map(Vec::as_slice).unwrap_or(&[]));
                self.listing.get_mut().clear();
                self.regrow();
                self.follow_sorts();
                if msg["own"] != true {
                    self.refill(&msg["ops"]);
                }
            }
            "rows" => {
                if let Some(paged) = self.paged.values_mut().find(|p| msg["id"] == p.id.as_str()) {
                    paged.fill(&msg);
                }
            }
            "notify" => {
                let mut note = msg.clone();
                note["text"] = J::String(self.txt(&msg["text"]));
                if msg["desktop"] == true && cfg!(target_os = "linux") {
                    self.notes.push(note);
                } else {
                    self.show_toast(&note);
                }
            }
            "focus" => {
                // shortcut: only input fields take the focus, upgrade when another element needs it
                self.focus = self.nodes.iter().position(|node| node.el["type"] == "input" && node.el["id"] == msg["id"]);
            }
            "choose_file" => {
                // shortcut: the dialog blocks the window until it closes (as the protocol says); switch
                // to rfd's AsyncFileDialog if updates must be drawn meanwhile.
                // Without a running xdg-desktop-portal rfd returns nothing: the application gets "cancelled".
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
            "window" => self.window.push(msg),
            "download" => eprintln!("uikit-native:download '{}' ignored: only the web renderer saves files", rules::show(msg.get("name"))),
            "close" => self.quit = true,
            "error" => {
                let code = msg["code"].as_str().unwrap_or("");
                eprintln!("uikit-native:error from the application: {code}: {}", rules::show(msg.get("message")));
                if FATAL.contains(&code) {
                    self.code.set(1);
                    self.quit = true;
                }
            }
            other => self.send(json!({"type": "error", "code": "unknown_type", "message": format!("unknown message type '{other}'")})),
        }
        self.diag.handled(arrived);
    }

    /// Draws element `n` and its children, if it is visible.
    fn draw(&mut self, ui: &mut egui::Ui, n: usize) {
        let nodes = self.nodes.clone();
        let el = &nodes[n].el;
        if !self.on(el, "visible") {
            return;
        }
        let enabled = self.on(el, "enabled");
        // enabled also reaches the children: egui greys out everything inside
        ui.push_id(n, |ui| {
            ui.add_enabled_ui(enabled, |ui| self.element(ui, n, &nodes));
        });
    }

    fn children(&mut self, ui: &mut egui::Ui, node: &Node) {
        for &k in &node.kids {
            self.draw(ui, k);
        }
    }

    fn element(&mut self, ui: &mut egui::Ui, n: usize, nodes: &[Node]) {
        let node = &nodes[n];
        let el = &node.el;
        let ty = el["type"].as_str().unwrap_or("");
        if matches!(ty, "column" | "grid") && el["title"].is_string() {
            // card: frame and heading around the box
            let title = self.txt(&el["title"]);
            ui.group(|ui| {
                ui.strong(title);
                self.layout(ui, n, nodes);
            });
            return;
        }
        match ty {
            "column" | "row" | "toolbar" | "grid" | "repeat" => self.layout(ui, n, nodes),
            "split" => self.split(ui, n, nodes),
            // drawn by `ui`: the window as the central panel, these in panels at its top and bottom
            "window" | "menu" | "statusbar" | "tray" => {}
            "text" => {
                let t = self.txt(&el["text"]);
                let size = self.font_size() * 1.15;
                let label = |ui: &mut egui::Ui| match el["style"].as_str() {
                    Some("heading") => ui.heading(t),
                    Some("subheading") => ui.label(egui::RichText::new(t).strong().size(size)),
                    Some("muted") => ui.weak(t),
                    Some("mono") => ui.monospace(t),
                    _ => ui.label(t),
                };
                // R3.50: only where the text has more width than it needs (in a column, or growing), as text-align in the web
                let response = match align(el).filter(|_| !ui.layout().is_horizontal() || self.grows(n, nodes)) {
                    Some(a) => ui.with_layout(egui::Layout::top_down(a), label).inner,
                    None => label(ui),
                };
                self.tip(el, response);
            }
            "button" => {
                let text = self.txt(&el["text"]);
                // primary and danger are filled, as in the web
                let button = match el["variant"].as_str() {
                    Some(v @ ("primary" | "danger")) => {
                        egui::Button::new(egui::RichText::new(text).color(self.tone(ui, &format!("on_{v}")))).fill(self.tone(ui, v))
                    }
                    _ => egui::Button::new(text),
                };
                let response = self.tip(el, ui.add(button));
                // drawn means shown (its tab open, its parents visible); is_enabled() also counts the parents
                let key = node.scope == self.keys && ui.is_enabled() && pressed(ui.ctx(), &el["shortcut"]);
                if response.clicked() || key {
                    self.click(n, nodes);
                }
            }
            "select" => self.select(ui, n, nodes),
            "progress" => {
                let label = self.txt(&el["label"]);
                let value = match rules::binding(el, "value") {
                    Some(p) => rules::get(&self.state, &p).and_then(J::as_f64),
                    None => el["value"].as_f64(),
                };
                let grow = self.grows(n, nodes);
                ui.horizontal(|ui| {
                    if !label.is_empty() {
                        ui.label(label);
                    }
                    match value {
                        Some(v) => {
                            // a growing bar takes the width its row gave it, else 8rem as `min-width` in the web
                            // filled with `primary`, which visuals() put into hyperlink_color
                            let bar = egui::ProgressBar::new((v / 100.0) as f32).show_percentage().fill(ui.visuals().hyperlink_color);
                            ui.add(if grow { bar } else { bar.desired_width(128.0) });
                        }
                        // no value: running, end unknown
                        None => {
                            ui.spinner();
                        }
                    }
                });
            }
            "stat" => {
                let (text, label) = (self.txt(&el["text"]), self.txt(&el["label"]));
                let palette = &self.theme[if ui.visuals().dark_mode { "dark" } else { "light" }];
                let tint = stat_tint(&self.txt(&el["variant"]), palette);
                let mut frame = egui::Frame::group(ui.style());
                if let Some((c, _)) = tint {
                    frame = frame.stroke(egui::Stroke::new(1.0, c));
                }
                let active = el.get("active").is_some_and(|c| rules::cond(Some(c), &self.state));
                if active {
                    frame = frame.fill(tint.map_or(ui.visuals().selection.bg_fill, |(_, bg)| bg));
                }
                let response = frame
                    .show(ui, |ui| {
                        ui.vertical(|ui| {
                            match tint {
                                // on its own tint the colour would be too weak to read
                                Some((c, _)) if !active => ui.heading(egui::RichText::new(text).color(c)),
                                _ => ui.heading(text),
                            };
                            ui.weak(label);
                        });
                    })
                    .response;
                let response = self.tip(el, response);
                if el["on_click"].is_string() && response.interact(egui::Sense::click()).clicked() {
                    self.click(n, nodes);
                }
            }
            "input" => self.input(ui, n, nodes),
            "checkbox" | "switch" => {
                let path = rules::binding(el, "value");
                let mut on = match &path {
                    Some(p) => rules::truthy(rules::get(&self.state, p)),
                    None => self.flags.get(&n).copied().unwrap_or(false),
                };
                let label = self.txt(&el["label"]);
                let response = if ty == "switch" {
                    switch(ui, &mut on, &label, self.tone(ui, "primary"), self.tone(ui, "on_primary"))
                } else {
                    ui.checkbox(&mut on, label)
                };
                if self.tip(el, response).changed() {
                    self.flush(nodes);
                    self.flags.insert(n, on);
                    let value = J::Bool(on);
                    if self.changed(el, "value", &value) {
                        self.fire(el, "on_change", Some(json!({"value": value})));
                    }
                }
            }
            "tabs" => self.tabs(ui, n, nodes),
            "table" => self.table(ui, n, nodes),
            "dialog" => {
                if !el.get("open").is_some_and(|c| rules::cond(Some(c), &self.state)) {
                    self.take_secrets(nodes, n); // a closed dialog forgets its secret fields
                    return;
                }
                let title = self.txt(&el["title"]);
                let ctx = ui.ctx().clone();
                let room = ctx.content_rect().size();
                let (width, height) = (dialog_size(el, "width", room.x), dialog_size(el, "height", room.y));
                // over the window; Esc and a click beside it close it like ✕ (R3.31)
                let modal = egui::Modal::new(ui.make_persistent_id(("dialog", n))).show(&ctx, |ui| {
                    match width {
                        Some(w) => {
                            ui.set_min_width(w);
                            ui.set_max_width(w);
                        }
                        None => ui.set_min_width(320.0),
                    }
                    if let Some(h) = height {
                        // the frame's inner margin is outside of this ui
                        let h = (h - 2.0 * ui.spacing().window_margin.topf()).max(0.0);
                        ui.set_min_height(h);
                        ui.set_max_height(h);
                    }
                    let close = ui
                        .horizontal(|ui| {
                            ui.heading(title);
                            ui.button("✕").clicked()
                        })
                        .inner;
                    ui.separator();
                    match height {
                        // a fixed height: the content scrolls in it, or grows into it
                        Some(_) => self.area(ui, &node.kids, nodes),
                        None => self.children(ui, node),
                    }
                    close
                });
                if modal.inner || modal.should_close() {
                    self.flush(nodes);
                    self.take_secrets(nodes, n);
                    if self.changed(el, "open", &J::Bool(false)) {
                        self.fire(el, "on_close", None);
                    }
                }
            }
            "image" => self.image(ui, n, el),
            "richtext" => {
                let size = self.font_size();
                ui.vertical(|ui| {
                    for block in rules::markdown(&self.txt(&el["text"])) {
                        match block.kind.as_str() {
                            "ul" => {
                                for item in &block.items {
                                    ui.horizontal_wrapped(|ui| {
                                        ui.label("•  ");
                                        inline(ui, item, None);
                                    });
                                }
                            }
                            kind => {
                                // h1..h3 larger and bold, as the web's headings
                                let scale = match kind { "h1" => Some(1.6), "h2" => Some(1.35), "h3" => Some(1.15), _ => None };
                                ui.horizontal_wrapped(|ui| inline(ui, &block.parts, scale.map(|s| size * s)));
                            }
                        }
                        ui.add_space(4.0);
                    }
                });
            }
            _ => {
                // not drawn yet: a marker, and the children (if any) as usual
                ui.weak(format!("[{ty}]"));
                self.children(ui, node);
            }
        }
    }

    /// Pixels of a spacing step none/s/m/l from the theme file (`spacing`), as the web's --uk-s/m/l.
    fn space(&self, step: &str) -> f32 {
        match step {
            "none" => 0.0,
            s => self.theme["spacing"][s].as_f64().unwrap_or(match s {
                "s" => 4.0,
                "l" => 16.0,
                _ => 8.0,
            }) as f32,
        }
    }

    fn font_size(&self) -> f32 {
        self.theme["font"]["size"].as_f64().unwrap_or(14.0) as f32
    }

    /// A colour of the theme for the mode the window shows now.
    fn tone(&self, ui: &egui::Ui, key: &str) -> egui::Color32 {
        color(&self.theme[if ui.visuals().dark_mode { "dark" } else { "light" }][key])
    }

    fn grows(&self, k: usize, nodes: &[Node]) -> bool {
        self.on(&nodes[k].el, "visible") && nodes[k].el["grow"].as_f64().unwrap_or(0.0) > 0.0
    }

    /// row, column, grid, toolbar and status bar with `gap`, `padding` and `align` as in web/uikit.css (R12.8).
    fn layout(&mut self, ui: &mut egui::Ui, n: usize, nodes: &[Node]) {
        let node = &nodes[n];
        let el = &node.el;
        let ty = el["type"].as_str().unwrap_or("");
        let gap = self.space(match ty {
            "toolbar" => "s",
            "statusbar" => "l",
            _ => el["gap"].as_str().unwrap_or("m"),
        });
        let pad = self.space(el["padding"].as_str().unwrap_or("none"));
        egui::Frame::NONE.inner_margin(pad).show(ui, |ui| match ty {
            "grid" => {
                // equal columns as `repeat(n, minmax(0, 1fr))`; `grow` and `padding` have no effect in a grid
                let columns = el["columns"].as_u64().unwrap_or(1).clamp(1, 12) as usize;
                let width = ((ui.available_width() - gap * (columns - 1) as f32) / columns as f32).max(0.0);
                egui::Grid::new(("grid", n)).num_columns(columns).spacing([gap, gap]).min_col_width(width).max_col_width(width).show(ui, |ui| {
                    ui.spacing_mut().text_edit_width = width;
                    let tight = std::mem::take(&mut self.tight); // a cell has its width
                    let mut i = 0;
                    for &k in &node.kids {
                        if self.on(&nodes[k].el, "visible") {
                            self.draw(ui, k);
                            i += 1;
                            if i % columns == 0 {
                                ui.end_row();
                            }
                        }
                    }
                    self.tight = tight;
                });
            }
            "row" | "toolbar" | "statusbar" => self.flex(ui, &node.kids, true, gap, el["align"].as_str(), nodes),
            _ => self.flex(ui, &node.kids, false, gap, el["align"].as_str(), nodes),
        });
    }

    /// Children in a row or one below the other, as CSS flex: `gap` apart, growing children share the
    /// space the others leave (`distribute`), across the direction by `align` (row: center, column: stretch).
    fn flex(&mut self, ui: &mut egui::Ui, kids: &[usize], horizontal: bool, gap: f32, align: Option<&str>, nodes: &[Node]) {
        let kids: Vec<usize> = kids.iter().copied().filter(|&k| self.on(&nodes[k].el, "visible")).collect();
        let align = align.unwrap_or(if horizontal { "center" } else { "stretch" });
        let cross = match align {
            "center" => egui::Align::Center,
            "end" => egui::Align::Max,
            _ => egui::Align::Min,
        };
        let grows = kids.iter().any(|&k| self.grows(k, nodes)) && (horizontal || !loose(kids[0], nodes));
        let layout = if horizontal {
            // shortcut: only a row without growing children wraps as in the web; one with them takes the rest instead
            egui::Layout::left_to_right(cross).with_main_wrap(!grows)
        } else {
            egui::Layout::top_down(cross).with_cross_justify(align == "stretch")
        };
        // a row starts one control high and grows with its content, as egui's own `horizontal`
        let size = if horizontal { egui::vec2(ui.available_width(), ui.spacing().interact_size.y) } else { ui.available_size() };
        ui.allocate_ui_with_layout(size, layout, |ui| {
            ui.spacing_mut().item_spacing = egui::vec2(gap, gap);
            let lines = !horizontal && align == "stretch";
            if !grows {
                for &k in &kids {
                    self.draw_kid(ui, k, nodes, horizontal, lines);
                }
                return;
            }
            let main = if horizontal { ui.available_width() } else { ui.available_height() };
            let natural: Vec<(f32, f32)> = kids
                .iter()
                .map(|&k| {
                    let s = self.sizes.get(&k).copied().unwrap_or_default();
                    (if horizontal { s.x } else { s.y }, if self.grows(k, nodes) { nodes[k].el["grow"].as_f64().unwrap_or(0.0) as f32 } else { 0.0 })
                })
                .collect();
            let share = distribute(main, gap, &natural);
            for (i, &k) in kids.iter().enumerate() {
                let grow = natural[i].1 > 0.0;
                // the others get all that is left and take what they need: measured in a squeezed space
                // they would shrink (an input with its label) and stay that small
                let space = if !grow {
                    ui.available_size()
                } else if horizontal {
                    egui::vec2(share[i], ui.available_height())
                } else {
                    egui::vec2(ui.available_width(), share[i])
                };
                let used = ui
                    .allocate_ui_with_layout(space, layout, |ui| {
                        if grow && horizontal {
                            ui.set_min_width(share[i]);
                        } else if grow {
                            ui.set_min_height(share[i]);
                        }
                        self.draw_kid(ui, k, nodes, horizontal, lines);
                    })
                    .response
                    .rect
                    .size();
                // the natural size is known only after drawing: a change is laid out again in the next frame
                if !grow && self.sizes.insert(k, used) != Some(used) {
                    ui.ctx().request_repaint();
                }
            }
        });
    }

    /// A child of `flex`. An input with `grow` takes the width it gets, a multiline one also without it where
    /// `lines` says so (a column that stretches its children); others keep egui's width (R14.57).
    fn draw_kid(&mut self, ui: &mut egui::Ui, k: usize, nodes: &[Node], horizontal: bool, lines: bool) {
        let el = &nodes[k].el;
        let grow = self.grows(k, nodes);
        let (tight, width) = (self.tight, ui.spacing().text_edit_width);
        if horizontal {
            self.tight = !grow;
        }
        let fills = el["type"] == "input" && (grow || (lines && !self.tight && el["kind"] == "multiline"));
        // a dialog without `width` first asks for the size it needs
        if fills && !ui.is_sizing_pass() {
            ui.spacing_mut().text_edit_width = ui.available_width();
        }
        self.draw(ui, k);
        ui.spacing_mut().text_edit_width = width;
        self.tight = tight;
    }

    /// Light/dark, palettes and text sizes from an init message, once after it came.
    fn style(&mut self, ctx: &egui::Context) {
        let Some(mode) = self.mode.take() else { return };
        // "system" on a desktop that does not tell its setting: light (egui's own default is dark)
        ctx.options_mut(|o| {
            o.fallback_theme = egui::Theme::Light;
            // egui's default takes the focus from a field already when the mouse button goes down: a field's
            // message then appears or goes, the button below moves away and the click is lost (R14.2)
            o.input_options.surrender_focus_on = egui::SurrenderFocusOn::Clicks;
        });
        ctx.set_theme(match mode.as_str() {
            "dark" => egui::ThemePreference::Dark,
            "light" => egui::ThemePreference::Light,
            _ => egui::ThemePreference::System,
        });
        // both palettes at once, so switching the mode or the desktop's setting needs no new message
        ctx.set_visuals_of(egui::Theme::Light, visuals(&self.theme, false));
        ctx.set_visuals_of(egui::Theme::Dark, visuals(&self.theme, true));
        // shortcut: the size comes from the theme, the font stays the system's (fonts()); load `font.family` when the look must match exactly
        let size = self.font_size();
        ctx.all_styles_mut(|style| {
            use egui::{FontId, TextStyle};
            style.text_styles = [
                (TextStyle::Small, FontId::proportional(size * 0.85)),
                (TextStyle::Body, FontId::proportional(size)),
                (TextStyle::Button, FontId::proportional(size)),
                (TextStyle::Heading, FontId::proportional(size * 1.4)),
                (TextStyle::Monospace, FontId::monospace(size)),
            ]
            .into();
        });
    }

    /// The body of the window or of a tab: a column over the whole space; scrolls when nothing in it grows,
    /// as the web's `overflow: auto` (R3.28).
    fn area(&mut self, ui: &mut egui::Ui, kids: &[usize], nodes: &[Node]) {
        let gap = self.space("m");
        let right = ui.max_rect().right();
        let _wider = if kids.iter().any(|&k| self.grows(k, nodes)) {
            self.flex(ui, kids, false, gap, None, nodes);
            ui.min_rect().right() - right
        } else {
            let out = egui::ScrollArea::vertical().auto_shrink([false, false]).show(ui, |ui| self.flex(ui, kids, false, gap, None, nodes));
            out.content_size.x - out.inner_rect.width()
        };
        // what the layout test checks: content wider than its space is cut off at the window's edge
        #[cfg(test)]
        if _wider > 0.5 {
            ui.ctx().data_mut(|d| d.insert_temp(egui::Id::unique("overflow"), _wider));
        }
    }

    /// Two panes along `orientation`, each filled by its child, sized by `ratio` and a divider the user drags (R3.4)
    /// or moves with the arrow keys, with Shift in bigger steps.
    fn split(&mut self, ui: &mut egui::Ui, n: usize, nodes: &[Node]) {
        let el = &nodes[n].el;
        let vertical = el["orientation"] == "vertical";
        let ratio = self.ratios.get(&n).copied().or_else(|| self.view_ratio(el)).unwrap_or_else(|| el["ratio"].as_f64().unwrap_or(0.5).clamp(0.1, 0.9) as f32);
        let width = ui.available_width();
        // a split that does not grow is 200 px high, as `min-height` in web/uikit.css; one in a split
        // pane fills it, as `.uk-pane > *` does (TaxMe G18)
        let height = if self.grows(n, nodes) && !loose(n, nodes) || in_split(n, nodes) { ui.available_height() } else { 200.0 };
        let length = if vertical { height } else { width };
        let along = (length - DIVIDER).max(0.0);
        let sizes = [along * ratio, along * (1.0 - ratio)];
        let layout = if vertical { egui::Layout::top_down(egui::Align::Min) } else { egui::Layout::left_to_right(egui::Align::Min) };
        let kids: Vec<usize> = nodes[n].kids.iter().copied().filter(|&k| self.on(&nodes[k].el, "visible")).take(2).collect();
        let pad = self.space("s");
        ui.allocate_ui_with_layout(egui::vec2(width, height), layout, |ui| {
            ui.spacing_mut().item_spacing = egui::Vec2::ZERO;
            let start = ui.max_rect().min;
            for (i, &k) in kids.iter().enumerate() {
                if i == 1 {
                    let bar = if vertical { egui::vec2(width, DIVIDER) } else { egui::vec2(DIVIDER, height) };
                    let (rect, response) = ui.allocate_exact_size(bar, egui::Sense::drag());
                    let response = response.on_hover_cursor(if vertical { egui::CursorIcon::ResizeRow } else { egui::CursorIcon::ResizeColumn });
                    if let Some(p) = response.interact_pointer_pos().filter(|_| response.dragged()) {
                        let pointer = if vertical { p.y - start.y } else { p.x - start.x };
                        self.ratios.insert(n, drag_ratio(pointer, length));
                    }
                    let focused = response.has_focus();
                    let mut by = 0.0;
                    if focused {
                        let keys = egui::EventFilter { tab: false, escape: false, horizontal_arrows: !vertical, vertical_arrows: vertical };
                        ui.memory_mut(|m| m.set_focus_lock_filter(response.id, keys));
                        let (less, more) = if vertical { (egui::Key::ArrowUp, egui::Key::ArrowDown) } else { (egui::Key::ArrowLeft, egui::Key::ArrowRight) };
                        by = ui.input_mut(|i| {
                            // Shift first: egui takes a key with Shift for one without, too
                            let mut step = |key: egui::Key| -> f32 {
                                if i.consume_key(egui::Modifiers::SHIFT, key) {
                                    0.1
                                } else if i.consume_key(egui::Modifiers::NONE, key) {
                                    0.01
                                } else {
                                    0.0
                                }
                            };
                            step(more) - step(less)
                        });
                    }
                    if by != 0.0 {
                        self.ratios.insert(n, (ratio + by).clamp(0.1, 0.9));
                        ui.ctx().request_repaint();
                    }
                    let resize = if self.lang == "de" { "Größe ändern" } else { "Resize" };
                    let _ = ui.ctx().accesskit_node_builder(response.id, |node| {
                        use egui::accesskit::Orientation;
                        node.set_role(egui::Role::Splitter);
                        node.set_label(resize);
                        // the divider's own direction, not that of the panes
                        node.set_orientation(if vertical { Orientation::Horizontal } else { Orientation::Vertical });
                        node.set_numeric_value(f64::from(ratio * 100.0).round());
                        node.set_min_numeric_value(10.0);
                        node.set_max_numeric_value(90.0);
                    });
                    if (response.drag_stopped() || by != 0.0) && el["view"].is_string() {
                        if let Some(ratio) = self.ratios.remove(&n) {
                            self.remember(el, "ratio", json!((f64::from(ratio) * 1000.0).round() / 1000.0));
                        }
                    }
                    // border colour, stronger while the pointer or the keyboard focus is on it
                    let v = ui.visuals();
                    let color = if focused { v.widgets.hovered.bg_stroke.color } else if response.hovered() || response.dragged() { v.selection.bg_fill } else { v.widgets.noninteractive.bg_stroke.color };
                    ui.painter().rect_filled(rect, 0.0, color);
                }
                let size = if vertical { egui::vec2(width, sizes[i]) } else { egui::vec2(sizes[i], height) };
                ui.allocate_ui_with_layout(size, egui::Layout::top_down_justified(egui::Align::Min), |ui| {
                    ui.set_min_size(size);
                    ui.set_max_size(size);
                    ui.push_id(("pane", i), |ui| {
                        egui::Frame::NONE.inner_margin(pad).show(ui, |ui| {
                            // a split or a child with growing children of its own fills the pane, anything else scrolls in it
                            if nodes[k].el["type"] == "split" || nodes[k].kids.iter().any(|&c| self.grows(c, nodes)) {
                                self.draw(ui, k);
                            } else {
                                egui::ScrollArea::vertical().auto_shrink([false, false]).show(ui, |ui| self.draw(ui, k));
                            }
                        });
                    });
                });
            }
        });
    }

    fn input(&mut self, ui: &mut egui::Ui, n: usize, nodes: &[Node]) {
        let el = &nodes[n].el;
        // the state moved on (init, patch): the field follows unless keys are waiting to be sent
        let from_state = self.entry(el);
        if self.shown.get(&n) != Some(&from_state) && !self.edited.contains_key(&n) {
            self.text.insert(n, from_state.clone());
            self.refused.remove(&n);
            if self.shown.insert(n, from_state).is_some() {
                self.errors.remove(&n); // it was about the text that is gone; a field drawn for the first time keeps it
            }
        }
        let multiline = el["kind"] == "multiline";
        let label = el.get("label").map(|l| self.txt(l));
        let mut hint = self.txt(&el["placeholder"]);
        // shortcut: time and datetime are only typed; add a picker if that gets in the way (date has one, R3.55)
        if let (true, Some(kind)) = (hint.is_empty(), rules::regional(el).filter(|k| *k != "number")) {
            hint = rules::hint(kind, self.region, self.lang == "de");
        }
        let app_error = self.txt(&el["error"]);
        let id = ui.make_persistent_id(("input", n));
        // R3.46: taken before the field sees them, so its cursor stays where it is
        let nav = (el["navigates"].is_string() && !multiline && ui.memory(|m| m.has_focus(id)))
            .then(|| {
                use egui::Key::*;
                [ArrowUp, ArrowDown, PageUp, PageDown].into_iter().find(|&k| ui.input_mut(|i| i.consume_key(egui::Modifiers::NONE, k)))
            })
            .flatten();
        let mut text = self.text.remove(&n).unwrap_or_default();
        let mut date = (el["kind"] == "date").then(|| {
            let day = self.typed(el, &text);
            picker_date(&rules::format(day.as_ref(), Some("date"), rules::region("iso"), false))
        });
        let mut picked = false;
        let is_color = el["kind"] == "color";
        let response = ui
            .vertical(|ui| {
                let caption = label.as_ref().map(|l| ui.label(l).id);
                let response = if is_color {
                    ui.push_id(("color", n), |ui| color_button(ui, label.as_deref(), &mut text)).inner
                } else {
                    let rows = el["rows"].as_u64().map_or(4, |r| r as usize); // 4: egui's default
                    let edit = if multiline { egui::TextEdit::multiline(&mut text).desired_rows(rows) } else { egui::TextEdit::singleline(&mut text) };
                    let edit = edit.id(id).password(el["kind"] == "password" || el["secret"] == true).hint_text(hint);
                    let edit = edit.align(egui::Align2([align(el).unwrap_or(egui::Align::Min), egui::Align::Min]));
                    match date.as_mut() {
                        Some(date) => ui
                            .horizontal(|ui| {
                                // field and icon button together as wide as any other field: wider, they would
                                // widen a grid column and with it everything below
                                let icon = egui::WidgetText::from(" 📆").into_galley(ui, Some(egui::TextWrapMode::Extend), f32::INFINITY, egui::TextStyle::Button);
                                let button = icon.size().x + 2.0 * ui.spacing().button_padding.x + ui.spacing().item_spacing.x;
                                let width = ui.spacing().text_edit_width.min(ui.available_width()) - button;
                                let response = ui.add(edit.desired_width(width.max(40.0)));
                                let salt = format!("date{n}");
                                // the date is in the field already; the button shows the icon only (format "")
                                let button = egui_extras::DatePickerButton::new(date).id_salt(&salt).calendar_week(false).format("");
                                picked = ui.add(button).changed();
                                response
                            })
                            .inner,
                        None => ui.add(edit),
                    }
                };
                let own = self.errors.get(&n).filter(|m| !m.is_empty()).cloned();
                if let Some(message) = own.or((!app_error.is_empty()).then_some(app_error)) {
                    error_text(ui, response.id, &message);
                }
                // so a screen reader reads the label with the field
                match caption {
                    Some(id) => response.labelled_by(id),
                    None => response,
                }
            })
            .inner;
        let response = self.tip(el, response);
        if let (true, Some(date)) = (picked, date) {
            text = rules::entry(el, Some(&json!(date.to_string())), self.region);
        }
        self.text.insert(n, text);
        if multiline && el["on_submit"].is_string() && response.has_focus() {
            self.enter = Some((n, id));
        }
        // after the field took what was typed in the same frame
        if self.sent == Some(n) {
            self.sent = None;
            self.submit(n, nodes);
        }
        // the same path as a typed date; a colour when the mouse button is up again, not at every step of a drag
        if picked || (is_color && !ui.input(|i| i.pointer.any_down())) {
            self.commit(n, el);
        }
        if let Some((key, table)) = nav.zip(nodes.iter().position(|x| x.el["type"] == "table" && x.el["id"] == el["navigates"])) {
            self.navigate(table, key, nodes);
        }
        if self.focus == Some(n) {
            response.request_focus();
            self.focus = None;
        }
        if response.gained_focus() {
            self.fire(el, "on_focus", None);
        }
        if response.changed() && el["live"] == true {
            self.edited.insert(n, Instant::now());
        }
        if response.lost_focus() {
            self.commit(n, el);
            if !multiline && !is_color && ui.input(|i| i.key_pressed(egui::Key::Enter)) {
                self.submit(n, nodes);
            }
        }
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
                (o["value"].clone(), rules::text(&label, &self.i18n, &self.state, self.region))
            })
            .collect()
    }

    fn select(&mut self, ui: &mut egui::Ui, n: usize, nodes: &[Node]) {
        let el = &nodes[n].el;
        let options = self.options(el);
        let current = match rules::binding(el, "value") {
            Some(p) => rules::get(&self.state, &p).cloned().unwrap_or(J::Null),
            None => self.sel.get(&n).cloned().unwrap_or(J::Null),
        };
        let shown = options.iter().find(|(v, _)| rules::same(v, &current)).map(|(_, l)| l.clone()).unwrap_or_default();
        let label = el.get("label").map(|l| self.txt(l));
        let error = self.txt(&el["error"]);
        let mut pick = None;
        let on_selection = self.tone(ui, "on_selection");
        let response = ui
            .vertical(|ui| {
                let caption = label.map(|l| ui.label(l).id);
                let response = egui::ComboBox::from_id_salt(("select", n))
                    .selected_text(shown)
                    .show_ui(ui, |ui| {
                        for (value, text) in &options {
                            let on = rules::same(value, &current);
                            let text = egui::RichText::new(text.clone()).color(if on { on_selection } else { ui.visuals().text_color() });
                            if ui.selectable_label(on, text).clicked() {
                                pick = Some(value.clone());
                            }
                        }
                    })
                    .response;
                if !error.is_empty() {
                    error_text(ui, response.id, &error);
                }
                match caption {
                    Some(id) => response.labelled_by(id),
                    None => response,
                }
            })
            .inner;
        let response = self.tip(el, response);
        self.select_focus |= response.has_focus();
        // shortcut: opening the list counts as focus, so on_focus can come again while it has it
        if response.gained_focus() || response.clicked() {
            self.fire(el, "on_focus", None);
        }
        // R14.49: a letter on the closed select takes the next option that starts with it
        if response.has_focus() && response.enabled() && !egui::Popup::is_any_open(ui.ctx()) {
            let typed = ui.input(|i| {
                i.events.iter().find_map(|e| match e {
                    egui::Event::Text(t) if !t.trim().is_empty() && !i.modifiers.alt && !i.modifiers.command => Some(t.to_lowercase()),
                    _ => None,
                })
            });
            if let Some(typed) = typed {
                let at = options.iter().position(|(v, _)| rules::same(v, &current));
                let others = options.len() - usize::from(at.is_some());
                let mut next = options.iter().cycle().skip(at.map_or(0, |i| i + 1)).take(others);
                pick = next.find(|(_, l)| l.to_lowercase().starts_with(&typed)).map(|(v, _)| v.clone());
            }
        }
        if let Some(value) = pick {
            self.flush(nodes);
            self.sel.insert(n, value.clone());
            if self.changed(el, "value", &value) {
                self.fire(el, "on_change", Some(json!({"value": value})));
            }
        }
    }

    /// Shortcuts of the menu entries: checked every frame, as the entries are only drawn while their menu is open.
    fn menu_keys(&mut self, ctx: &egui::Context, items: &[J], nodes: &[Node]) {
        for item in items {
            if !self.on(item, "visible") || !self.on(item, "enabled") {
            } else if let Some(sub) = item["items"].as_array() {
                self.menu_keys(ctx, sub, nodes);
            } else if pressed(ctx, &item["shortcut"]) {
                self.flush(nodes);
                self.act(item, &J::Null, None, nodes);
            }
        }
    }

    /// The entries of a menu or submenu.
    fn menu(&mut self, ui: &mut egui::Ui, items: &[J], nodes: &[Node]) {
        for item in items {
            if item["separator"] == true {
                ui.separator();
            } else if !self.on(item, "visible") {
            } else if let Some(sub) = item["items"].as_array() {
                ui.menu_button(self.txt(&item["text"]), |ui| self.menu(ui, sub, nodes));
            } else if match item.get("checked") {
                // R3.48: the box shows the state, the application changes it
                Some(c) => ui.add_enabled(self.on(item, "enabled"), egui::Checkbox::new(&mut rules::cond(Some(c), &self.state), self.txt(&item["text"]))),
                None => ui.add_enabled(
                    self.on(item, "enabled"),
                    // only a valid shortcut is shown, as it is the only one that works
                    egui::Button::new(self.txt(&item["text"]))
                        .shortcut_text(item["shortcut"].as_str().filter(|s| key_spec(s).is_some()).unwrap_or("")),
                ),
            }
            .clicked()
            {
                self.flush(nodes);
                self.act(item, &J::Null, None, nodes);
                ui.close();
            }
        }
    }

    fn image(&mut self, ui: &mut egui::Ui, n: usize, el: &J) {
        let src = self.txt(&el["src"]);
        if self.images.get(&n).map_or(true, |(shown, _)| *shown != src) {
            let picture = decode_image(&src);
            if picture.is_none() && !src.is_empty() {
                eprintln!("uikit-native:image ignored: not a png or jpeg data URL");
            }
            let texture = picture.map(|p| ui.ctx().load_texture(format!("image{n}"), p, Default::default()));
            self.images.insert(n, (src, texture));
        }
        let alt = self.txt(&el["alt"]);
        let size = |k: &str| el[k].as_f64().map(|v| v as f32);
        let (width, height) = (size("width"), size("height"));
        let Some(texture) = &self.images[&n].1 else {
            // no picture: the box stays empty, as an <img> without src
            ui.allocate_exact_size(egui::vec2(width.unwrap_or(0.0), height.unwrap_or(0.0)), egui::Sense::hover());
            return;
        };
        let (frame, picture, uv) = image_box(texture.resolution_vec2(), width, height, el["fit"] == "cover");
        let (rect, response) = ui.allocate_exact_size(frame, egui::Sense::hover());
        egui::Image::new(texture).uv(uv).paint_at(ui, egui::Rect::from_center_size(rect.center(), picture));
        // shortcut: alt reaches screen readers through accesskit, untested without one
        response.widget_info(|| egui::WidgetInfo::labeled(egui::Role::Image, true, &alt));
    }

    fn tabs(&mut self, ui: &mut egui::Ui, n: usize, nodes: &[Node]) {
        let node = &nodes[n];
        let el = &node.el;
        let active = match rules::binding(el, "value") {
            Some(p) => rules::get(&self.state, &p).and_then(J::as_u64).unwrap_or(0) as usize,
            None => self.tab.get(&n).copied().unwrap_or(0),
        };
        let visible: Vec<bool> = node.kids.iter().map(|&k| self.on(&nodes[k].el, "visible")).collect();
        let Some(shown) = shown_tab(active, &visible) else { return };
        // a hidden active tab: the first visible one is opened, and the application hears of it
        let mut pick = (shown != active).then_some(shown);
        ui.horizontal_wrapped(|ui| {
            for (i, &k) in node.kids.iter().enumerate() {
                if visible[i] {
                    let mut title = egui::RichText::new(self.txt(&nodes[k].el["title"]));
                    if i == shown {
                        title = title.color(self.tone(ui, "on_selection"));
                    }
                    let enabled = self.on(&nodes[k].el, "enabled");
                    if ui.add_enabled_ui(enabled, |ui| ui.selectable_label(i == shown, title)).inner.clicked() {
                        pick = Some(i);
                    }
                }
            }
        });
        ui.separator();
        if let Some(i) = pick.filter(|i| *i != active) {
            self.flush(nodes);
            self.tab.insert(n, i);
            let value = json!(i);
            if self.changed(el, "value", &value) {
                self.fire(el, "on_change", Some(json!({"value": value})));
            }
        }
        let tab = &nodes[node.kids[pick.unwrap_or(shown)]];
        ui.push_id(("tab", pick.unwrap_or(shown)), |ui| {
            if el.get("_index").is_some() || loose(n, nodes) {
                // in a repeat entry (R3.56) or a dialog without height as tall as its content, no own scrollbar
                let gap = self.space("m");
                self.flex(ui, &tab.kids, false, gap, None, nodes);
            } else {
                self.area(ui, &tab.kids, nodes);
            }
        });
    }

    fn table(&mut self, ui: &mut egui::Ui, n: usize, nodes: &[Node]) {
        let el = &nodes[n].el;
        // R14.30: badge colours from the state are looked up here, cell() only knows the map
        let resolved: Vec<J> = self
            .columns(el)
            .into_iter()
            .map(|c| {
                let mut c = c.clone();
                if let Some(path) = rules::binding(&c, "badges") {
                    c["badges"] = rules::get(&self.state, &path).cloned().unwrap_or(J::Null);
                }
                c
            })
            .collect();
        let columns: Vec<&J> = resolved.iter().collect();
        let titles: Vec<String> = columns.iter().map(|c| self.txt(&c["title"])).collect();
        let key = row_key(el);
        let selected = self.selected(n, el);
        let sort = self.sorted(n);
        let widths: Vec<Option<f32>> = columns
            .iter()
            .map(|c| self.view_width(el, c["key"].as_str().unwrap_or("")).or_else(|| c["width"].as_f64()).map(|w| w as f32))
            .collect();
        let (mut fresh, mut released) = (false, false);
        if el["view"].is_string() {
            let now = ui.input(|i| i.pointer.any_released());
            if now {
                ui.ctx().request_repaint(); // the dragged width is laid out in the next frame
            }
            let before = self.arranged.insert(n, (widths.clone(), now));
            fresh = before.as_ref().is_none_or(|(w, _)| *w != widths);
            released = !fresh && before.is_some_and(|(_, released)| released);
        }
        let mut measured = Vec::new();
        let rows = if self.paged.contains_key(&n) { Rc::default() } else { self.rows(n, el) };
        // R3.34: a selection the application made is scrolled into view
        let scroll_to = match self.last_sel.insert(n, selected.clone()) {
            Some(last) if rules::same(&last, &selected) => None,
            _ => match self.paged.get(&n) {
                Some(p) => p.pages.iter().find_map(|(offset, page)| page.iter().position(|r| rules::same(&r[key], &selected)).map(|i| offset + i)),
                None => rows.iter().position(|r| rules::same(&r[key], &selected)),
            },
        };
        let dark = ui.visuals().dark_mode;
        let palette = self.theme[if dark { "dark" } else { "light" }].clone();
        let on_selection = color(&palette["on_selection"]);
        // row height of the theme file, as `rowHeight` in the web
        let row_height = self.theme["row_height"].as_f64().unwrap_or(28.0) as f32;
        // 240 px with the header as `.uk-table` in the web; a growing table fills what its row or column gave it
        let header = row_height + 4.0;
        // R14.27: every row has room for this many lines
        let lines = el["lines"].as_u64().unwrap_or(1).max(1) as usize;
        let row_height = row_height + (lines - 1) as f32 * ui.text_style_height(&egui::TextStyle::Body);
        // in a repeat entry as tall as its rows, no own scrollbar (R3.56)
        let fit = el.get("_index").is_some();
        let body = if fit {
            rows.len().max(1) as f32 * (row_height + ui.spacing().item_spacing.y)
        } else {
            (if self.grows(n, nodes) && !loose(n, nodes) { ui.available_height() } else { 240.0 } - header).max(row_height)
        };
        // a page key moves one row less than fit, as in the web
        self.pages.insert(n, ((body / row_height) as i64 - 1).max(1));
        let region = self.region;
        let context = context_items(el["context_menu"].as_array().map(Vec::as_slice).unwrap_or(&[]), &self.i18n, &self.state, region);
        let filtering = !self.words(el).is_empty();
        // the table as a whole is one Tab stop and has the keys; its rows are none
        let size = egui::vec2(ui.available_width(), header + ui.spacing().item_spacing.y + body);
        let area = egui::Rect::from_min_size(ui.available_rect_before_wrap().min, size);
        let area = ui.interact(area, ui.make_persistent_id(("table keys", n)), egui::Sense::focusable_noninteractive());
        let focused = area.has_focus();
        let name = self.txt(&el["label"]);
        let _ = ui.ctx().accesskit_node_builder(area.id, |node| {
            node.set_role(egui::Role::Table);
            if !name.is_empty() {
                node.set_label(name);
            }
        });
        let mut spot = None; // below the selected row, for the menu key
        let mut paged = self.paged.get_mut(&n);
        let mut editing = self.editing.as_mut().filter(|e| e.table == n);
        let total = paged.as_ref().map_or(rows.len(), |p| p.total);
        let (mut sort_click, mut select, mut activate, mut picked) = (None, None, None, None);
        // R14.3: row and column of a text cell to open, and of a checkbox or button used, with the new value
        let (mut opened, mut used) = (None::<(usize, usize)>, None::<(usize, usize, J)>);
        let (tree, mut toggle) = (el["tree"] == true, None::<String>);
        let mut builder = TableBuilder::new(ui)
            .id_salt(("table", n))
            .striped(true)
            .sense(egui::Sense::CLICK) // unlike click() no Tab stop per cell
            .auto_shrink([false, fit])
            .vscroll(!fit)
            .min_scrolled_height(body)
            .max_scroll_height(body);
        for w in &widths {
            builder = builder.column(match *w {
                Some(w) => Column::initial(w).resizable(true).clip(true),
                None => Column::remainder().at_least(80.0).clip(true),
            });
        }
        if fresh {
            builder.reset(); // egui keeps the widths it had otherwise
        }
        if let Some(row) = scroll_to {
            builder = builder.scroll_to_row(row, None);
        }
        builder
            .header(header, |mut header| {
                for (c, title) in columns.iter().zip(&titles) {
                    header.col(|ui| {
                        measured.push(ui.max_rect().width());
                        let k = c["key"].as_str().unwrap_or("");
                        let arrow = match &sort {
                            Some((s, desc)) if s == k => if *desc { " ▼" } else { " ▲" },
                            _ => "",
                        };
                        let label = egui::RichText::new(format!("{title}{arrow}")).strong();
                        if c["sortable"] == true {
                            if ui.selectable_label(false, label).clicked() {
                                sort_click = Some(k.to_string());
                            }
                        } else {
                            ui.label(label);
                        }
                    });
                }
            })
            .body(|body| {
                body.rows(row_height, total, |mut row| {
                    let i = row.index();
                    let data = match paged.as_mut() {
                        Some(p) => p.row(i).cloned(),
                        None => rows.get(i).cloned(),
                    }
                    .unwrap_or(J::Null);
                    let chosen = !selected.is_null() && rules::same(&data[key], &selected);
                    row.set_selected(chosen);
                    for (ci, c) in columns.iter().enumerate() {
                        let (_, hit) = row.col(|ui| {
                            // selectable text would take the click from the row
                            ui.style_mut().interaction.selectable_labels = false;
                            if chosen {
                                ui.visuals_mut().override_text_color = Some(on_selection);
                            }
                            let edit = editing.as_deref_mut().filter(|e| c["key"] == e.column.as_str() && rules::same(&data[key], &e.row));
                            if !(tree && ci == 0) {
                                if let Some(value) = cell(ui, c, &titles[ci], &data, &palette, lines, region, edit) {
                                    used = Some((i, ci, value));
                                }
                                return;
                            }
                            // R3.53: indent by depth, a toggle on rows with children, then the name, side by side
                            // (a table cell lays out top-down), in the middle of the row as the other cells
                            ui.with_layout(egui::Layout::left_to_right(egui::Align::Center), |ui| {
                                ui.add_space(16.0 * data["_depth"].as_f64().unwrap_or(0.0) as f32);
                                if data["_kids"] == true {
                                    let open = filtering || self.open.get(&n).is_some_and(|o| o.contains(&data[key].to_string()));
                                    if ui.add(egui::Button::new(if open { "▾" } else { "▸" }).frame(false).min_size(egui::vec2(16.0, 0.0))).clicked() {
                                        toggle = Some(data[key].to_string());
                                    }
                                } else {
                                    ui.add_space(16.0);
                                }
                                if let Some(value) = cell(ui, c, &titles[ci], &data, &palette, lines, region, edit) {
                                    used = Some((i, ci, value));
                                }
                            });
                        });
                        // beside a checkbox or cell button nothing happens; a text cell selects its row and opens
                        let (text, live) = (c["edit"] == "text", c["edit"].is_string() || c["on_click"].is_string());
                        if hit.clicked() && (text || !live) {
                            select = Some(i);
                        }
                        if hit.clicked() && text {
                            opened = Some((i, ci));
                        }
                        if hit.double_clicked() && !live {
                            activate = Some(i);
                        }
                    }
                    let response = row.response();
                    if chosen {
                        spot = Some(response.rect.left_bottom());
                    }
                    if response.secondary_clicked() {
                        select = Some(i);
                    }
                    // the right click above has selected the row already, as in the web
                    if !context.is_empty() {
                        response.context_menu(|ui| {
                            if let Some(item) = context_menu(ui, &context, false) {
                                picked = Some((i, item));
                            }
                        });
                    }
                });
            });

        if released {
            let all = el["columns"].as_array().into_iter().flatten().filter_map(|c| c["key"].as_str());
            let mut kept: serde_json::Map<String, J> = all.filter_map(|k| self.view_width(el, k).map(|w| (k.to_string(), json!(w.round() as i64)))).collect();
            let mut dragged = false;
            for ((c, w), m) in columns.iter().zip(&widths).zip(&measured) {
                if w.is_some_and(|w| (w - m).abs() >= 1.0) {
                    kept.insert(c["key"].as_str().unwrap_or("").to_string(), json!(m.round().clamp(20.0, 4000.0) as i64));
                    dragged = true;
                }
            }
            if dragged {
                self.remember(el, "widths", J::Object(kept));
                self.arranged.remove(&n); // laid out once more with the width as kept
                ui.ctx().request_repaint();
            }
        }
        // R14.26: the keys of the web table
        let menu = egui::Popup::default_response_id(&area);
        let was_open = egui::Popup::is_id_open(ui.ctx(), menu);
        let mut open_menu = false;
        if focused {
            ui.painter().rect_stroke(area.rect, 0.0, egui::Stroke::new(2.0, ui.visuals().widgets.hovered.bg_stroke.color), egui::StrokeKind::Inside);
            // the arrows are the table's, egui must not move the focus with them
            let keys = egui::EventFilter { tab: false, escape: false, horizontal_arrows: true, vertical_arrows: true };
            ui.memory_mut(|m| m.set_focus_lock_filter(area.id, keys));
            let current = self.row_of(n, el, &selected);
            if self.heard.replace(n) != Some(n) {
                ui.scroll_to_rect(area.rect, None);
                if let Some(data) = &current {
                    self.say(self.spoken(el, data));
                }
                ui.ctx().request_repaint(); // the arrows are the table's from the next frame on
            }
            // nor below a menu opened with the mouse
            if !egui::Popup::is_any_open(ui.ctx()) {
                use egui::{Key::*, Modifiers};
                let hit = ui.input_mut(|i| {
                    if i.consume_key(Modifiers::SHIFT, F10) {
                        return Some(Menu);
                    }
                    [Menu, ArrowUp, ArrowDown, PageUp, PageDown, ArrowLeft, ArrowRight, Enter, F2].into_iter().find(|&k| i.consume_key(Modifiers::NONE, k))
                });
                match (hit, current) {
                    (Some(k @ (ArrowUp | ArrowDown | PageUp | PageDown)), _) => self.navigate(n, k, nodes),
                    (Some(Menu), Some(_)) if !context.is_empty() => {
                        self.last_sel.remove(&n); // scrolls the row into view
                        open_menu = true;
                    }
                    (Some(k @ (ArrowLeft | ArrowRight)), Some(data)) if tree && !filtering && data["_kids"] == true => {
                        let (row, expand) = (data[key].to_string(), k == ArrowRight);
                        if self.open.get(&n).is_some_and(|o| o.contains(&row)) != expand {
                            toggle = Some(row);
                            self.say(match (self.lang == "de", expand) {
                                (true, true) => "aufgeklappt",
                                (true, false) => "zugeklappt",
                                (false, true) => "expanded",
                                (false, false) => "collapsed",
                            }.to_string());
                        }
                    }
                    (Some(Enter), Some(data)) => {
                        self.flush(nodes);
                        self.fire(el, "on_activate", Some(json!({"row_key": data[key]})));
                    }
                    (Some(F2), Some(data)) => {
                        if let Some(c) = columns.iter().find(|c| c["edit"] == "text") {
                            // shortcut: a row out of view is only scrolled to, a second F2 opens the cell; keep it open until it is drawn if that annoys
                            self.last_sel.remove(&n);
                            self.flush(nodes);
                            self.open_cell(n, el, data[key].clone(), c["key"].as_str().unwrap_or(""));
                        }
                    }
                    _ => {}
                }
                if hit.is_some() {
                    ui.ctx().request_repaint();
                }
            }
        } else if self.heard == Some(n) && !was_open {
            self.heard = None;
        }
        let mut by_key = None;
        if was_open || open_menu {
            let popup = egui::Popup::context_menu(&area).open_memory(open_menu.then_some(egui::containers::SetOpenCommand::Bool(true)));
            let popup = popup.at_position(spot.unwrap_or(area.rect.left_top()));
            by_key = popup.show(|ui| context_menu(ui, &context, area.has_focus())).and_then(|shown| shown.inner);
            // closed by a key: back to the table; a click has put the focus where it belongs
            if !egui::Popup::is_id_open(ui.ctx(), menu) && !ui.input(|i| i.pointer.any_click()) {
                area.request_focus();
                ui.ctx().request_repaint();
            }
        }
        // R14.3: Enter, Tab and leaving take the open cell over, Escape drops it
        if let Some(e) = self.editing.as_ref().filter(|e| e.table == n && e.drawn && (e.left || e.key.is_some())) {
            match e.key {
                Some((egui::Key::Escape, _)) => {
                    self.editing = None;
                    self.focus_table(n, &area);
                }
                // stays open for correcting (R14.54)
                Some(_) if self.cell_value(e).is_none() => {
                    let wrong = format!("{}{}", self.invalid(), self.form(&e.kind));
                    self.say(wrong.clone());
                    if let Some(e) = &mut self.editing {
                        e.wrong = wrong;
                    }
                }
                Some((k, shift)) => {
                    let (row, column) = (e.row.clone(), e.column.clone());
                    let mut later = columns.iter().skip_while(|c| c["key"] != column.as_str()).skip(1);
                    let next = later.find(|c| c["edit"] == "text").filter(|_| k == egui::Key::Tab && !shift);
                    match next.filter(|_| self.commit_cell(nodes)) {
                        Some(c) => self.open_cell(n, el, row, c["key"].as_str().unwrap_or("")),
                        None => {
                            self.commit_cell(nodes); // nothing left to do if it was taken over above
                            self.focus_table(n, &area);
                        }
                    }
                }
                None => {
                    self.commit_cell(nodes);
                }
            }
            ui.ctx().request_repaint();
        }
        if let Some((row, ci, value)) = used {
            if let Some(k) = self.key_at(n, el, row) {
                self.flush(nodes);
                let c = columns[ci];
                if c["edit"] == "checkbox" {
                    self.fire(el, "on_edit", Some(json!({"row_key": k, "key": c["key"], "value": value})));
                } else {
                    self.diag.used("table", &el["_no"], false);
                    self.event(&c["on_click"], &el["id"], indexed(el, Some(json!({"row_key": k, "key": c["key"]}))));
                }
            }
        }
        // not while filtering: afterwards the tree is as it was before
        if let Some(k) = toggle.filter(|_| !filtering) {
            self.listing.get_mut().clear();
            let open = self.open.entry(n).or_default();
            if !open.remove(&k) {
                open.insert(k);
            }
        }
        if let Some(k) = sort_click {
            self.flush(nodes);
            let dir = match &sort {
                Some((s, false)) if *s == k => "desc",
                _ => "asc",
            };
            self.set_sort(n, Some((k.clone(), dir == "desc")));
            self.remember(el, "sort", json!({"key": k, "dir": dir}));
            self.fire(el, "on_sort", Some(json!({"key": k, "dir": dir})));
        }
        if let Some(k) = select.and_then(|row| self.key_at(n, el, row)) {
            self.select_row(n, el, k.clone(), nodes, false);
            match opened {
                Some((_, ci)) => self.open_cell(n, el, k, columns[ci]["key"].as_str().unwrap_or("")),
                None => self.focus_table(n, &area), // so the arrow keys go on from here
            }
            ui.ctx().request_repaint();
        }
        if let Some(k) = activate.and_then(|row| self.key_at(n, el, row)) {
            self.fire(el, "on_activate", Some(json!({"row_key": k})));
        }
        let picked = picked.and_then(|(row, item)| Some((self.key_at(n, el, row)?, item)));
        if let Some((k, item)) = picked.or(by_key.map(|item| (selected, item))) {
            self.flush(nodes);
            self.act(&item, &el["id"], indexed(el, Some(json!({"row_key": k}))), nodes);
        }
    }

    /// The keyboard focus goes to table `n` without its row being read out, as after a click.
    fn focus_table(&mut self, n: usize, area: &egui::Response) {
        area.request_focus();
        self.heard = Some(n);
    }
}

/// Inline parts of a richtext block (R3.54); `heading`: font size of a bold heading line.
fn inline(ui: &mut egui::Ui, parts: &[rules::Part], heading: Option<f32>) {
    ui.spacing_mut().item_spacing.x = 0.0;
    for p in parts {
        let mut t = egui::RichText::new(&p.t);
        if let Some(size) = heading {
            t = t.size(size).strong();
        }
        if p.b {
            t = t.strong();
        }
        if p.i {
            t = t.italics();
        }
        if p.code {
            t = t.code();
        }
        match &p.href {
            Some(url) => {
                if ui.link(t).on_hover_text(url).clicked() {
                    open_url(url);
                }
            }
            None => {
                ui.label(t);
            }
        }
    }
}

/// The region set in the system, as "de-DE"; empty if there is none (R14.52).
#[cfg(windows)]
fn device_region() -> String {
    #[link(name = "kernel32")]
    extern "system" {
        fn GetUserDefaultLocaleName(name: *mut u16, size: i32) -> i32;
    }
    let mut name = [0u16; 85]; // LOCALE_NAME_MAX_LENGTH
    // SAFETY: the function writes at most `size` characters into the buffer
    let size = unsafe { GetUserDefaultLocaleName(name.as_mut_ptr(), name.len() as i32) }; // with the closing 0
    String::from_utf16_lossy(&name[..(size.max(1) - 1) as usize])
}

#[cfg(not(windows))]
fn device_region() -> String {
    // a program started from the Finder has none of the variables
    #[cfg(target_os = "macos")]
    {
        let read = std::process::Command::new("defaults").args(["read", "-g", "AppleLocale"]).output();
        if let Some(out) = read.ok().filter(|out| out.status.success()) {
            return region_code(&String::from_utf8_lossy(&out.stdout));
        }
    }
    let set = |name: &str| std::env::var(name).ok().filter(|v| !v.is_empty());
    region_code(&set("LC_ALL").or_else(|| set("LC_TIME")).or_else(|| set("LANG")).unwrap_or_default())
}

/// "de_DE.UTF-8", "de_DE@euro" -> "de-DE"
#[cfg(not(windows))]
fn region_code(locale: &str) -> String {
    locale.trim().split(['.', '@']).next().unwrap_or("").replace('_', "-")
}

/// The day the date picker opens on: the field's ISO date, or today if it is empty or invalid (R3.55).
fn picker_date(text: &str) -> jiff::civil::Date {
    text.trim().parse().unwrap_or_else(|_| jiff::ZonedDateTime::now().date())
}

/// Opens an http(s) link from richtext in the system's default browser; no shell, the URL is
/// one argument (the parser lets only http:// and https:// through).
fn open_url(url: &str) {
    let opener = if cfg!(target_os = "macos") { "open" } else if cfg!(windows) { "explorer" } else { "xdg-open" };
    match std::process::Command::new(opener).arg(url).spawn() {
        // waited for elsewhere, so no zombie process stays behind
        Ok(mut child) => drop(std::thread::spawn(move || child.wait())),
        Err(e) => eprintln!("uikit-native:cannot open {url} with {opener}: {e}"),
    }
}

/// The open text cell (R14.3); what its keys do is decided after the table is drawn.
fn edit_cell(ui: &mut egui::Ui, title: &str, e: &mut Edit) {
    // from the row key: new rows may move the row while someone types
    let id = egui::Id::unique(("cell", e.table, e.column.as_str(), e.row.to_string()));
    // the field has its own background, also in the selected row
    ui.visuals_mut().override_text_color = None;
    // Tab and Escape are the cell's, egui must not move the focus with them
    let keys = egui::EventFilter { tab: true, escape: true, horizontal_arrows: true, vertical_arrows: true };
    let response = ui.add(egui::TextEdit::singleline(&mut e.text).id(id).desired_width(f32::INFINITY).event_filter(keys));
    ui.ctx().accesskit_node_builder(id, |node| node.set_label(title));
    if response.changed() {
        e.wrong.clear();
    }
    if !e.wrong.is_empty() {
        let red = egui::Stroke::new(2.0, ui.visuals().error_fg_color);
        ui.painter().rect_stroke(response.rect, 2.0, red, egui::StrokeKind::Inside);
        response.show_tooltip_text(e.wrong.as_str());
        ui.ctx().accesskit_node_builder(id, |node| {
            node.set_invalid(egui::accesskit::Invalid::True);
            node.set_description(e.wrong.as_str());
        });
    }
    if e.fresh {
        response.request_focus();
        let mut state = egui::text_edit::TextEditState::default();
        let end = egui::text::CCursor::new(e.text.chars().count());
        state.cursor.set_char_range(Some(egui::text::CCursorRange::two(egui::text::CCursor::new(0), end)));
        state.store(ui.ctx(), id);
    }
    e.left = !e.fresh && !response.has_focus();
    (e.fresh, e.drawn) = (false, true);
}

/// The button of a `color` field with egui's picker (R14.30); black while `text` is no colour, which
/// then stays as it is until somebody picks one.
fn color_button(ui: &mut egui::Ui, label: Option<&str>, text: &mut String) -> egui::Response {
    let [r, g, b, _] = hex(text).unwrap_or(egui::Color32::BLACK).to_array();
    let mut rgb = [r, g, b];
    let response = ui.color_edit_button_srgb(&mut rgb);
    if response.changed() {
        *text = format!("#{:02x}{:02x}{:02x}", rgb[0], rgb[1], rgb[2]);
    }
    let _ = ui.ctx().accesskit_node_builder(response.id, |node| {
        // egui names every such button "Color"
        if let Some(label) = label {
            node.set_label(label);
        }
        node.set_value(text.as_str());
    });
    response
}

/// One table cell: plain text, marks (badges), a checkbox, a button or the open field, aligned as
/// the column says. Some when its checkbox (the new value) or button (null) was used.
#[allow(clippy::too_many_arguments)] // drawn while the table holds parts of `Rt`
fn cell(ui: &mut egui::Ui, column: &J, title: &str, data: &J, palette: &J, lines: usize, region: &J, edit: Option<&mut Edit>) -> Option<J> {
    let key = column["key"].as_str().unwrap_or("");
    if let Some(e) = edit {
        edit_cell(ui, title, e);
        return None;
    }
    let button = column["on_click"].is_string();
    // read out with its column, as in the web
    let press = |ui: &mut egui::Ui, text: &str, button: egui::Button<'_>| {
        let response = ui.add(button);
        let _ = ui.ctx().accesskit_node_builder(response.id, |node| node.set_label(format!("{title}: {text}")));
        response.clicked().then_some(J::Null)
    };
    let mut used = None;
    let layout = match column["align"].as_str() {
        Some("end") => egui::Layout::right_to_left(egui::Align::Center),
        Some("center") => egui::Layout::top_down(egui::Align::Center),
        _ => egui::Layout::left_to_right(egui::Align::Center),
    };
    ui.with_layout(layout, |ui| match column.get("badges") {
        // a row not loaded yet has no checkbox
        _ if column["edit"] == "checkbox" => {
            if !data.is_null() {
                // a copy: the application's new rows show the change
                let mut on = rules::truthy(data.get(key));
                let response = ui.checkbox(&mut on, "");
                let _ = ui.ctx().accesskit_node_builder(response.id, |node| node.set_label(title));
                used = response.changed().then_some(J::Bool(on));
            }
        }
        Some(map) => {
            for (text, tint) in badges(data.get(key), map) {
                let name = if tint == "neutral" { "border" } else { tint.as_str() };
                let free = hex(&tint);
                let fill = free.unwrap_or_else(|| color(&palette[name]));
                let bright = match free {
                    // nobody checked a free colour: the ink that contrasts more (WCAG luminance)
                    Some(c) => egui::Rgba::from(c).intensity() > 0.179,
                    None => 299 * fill.r() as u32 + 587 * fill.g() as u32 + 114 * fill.b() as u32 > 150_000,
                };
                let ink = if bright { egui::Color32::BLACK } else { egui::Color32::WHITE };
                let mark = egui::RichText::new(&text).color(ink);
                if button {
                    // one mark is one button here; in the web all marks of a cell are one
                    used = press(ui, &text, egui::Button::new(mark).small().fill(fill).corner_radius(4.0)).or(used.take());
                    continue;
                }
                egui::Frame::new()
                    .fill(fill)
                    .corner_radius(4.0)
                    .inner_margin(egui::Margin::symmetric(6, 1))
                    .show(ui, |ui| ui.label(mark));
            }
        }
        None => {
            let text = rules::format(data.get(key), column["format"].as_str(), region, true);
            if lines > 1 {
                let mut format = egui::TextFormat::simple(egui::TextStyle::Body.resolve(ui.style()), egui::Color32::PLACEHOLDER);
                if button {
                    format.underline = egui::Stroke::new(1.0, ui.visuals().text_color());
                }
                let mut job = egui::text::LayoutJob::single_section(text.clone(), format);
                job.wrap.max_width = ui.available_width();
                job.wrap.max_rows = lines;
                if !button {
                    job.halign = layout.horizontal_placement();
                }
                let galley = ui.painter().layout_job(job);
                if layout.is_vertical() {
                    // the centred layout starts at the top
                    ui.add_space(((ui.available_height() - galley.size().y) / 2.0).max(0.0));
                }
                if !button {
                    ui.add(egui::Label::new(galley));
                } else if !text.is_empty() {
                    used = press(ui, &text, egui::Button::new(galley).frame(false));
                }
            } else if !button {
                ui.add(egui::Label::new(text).truncate());
            } else if !text.is_empty() {
                used = press(ui, &text, egui::Button::new(egui::RichText::new(&text).underline()).frame(false).truncate());
            }
        }
    });
    used
}

impl eframe::App for Rt {
    // runs before every frame, also while the window is hidden: messages are taken in here
    fn logic(&mut self, ctx: &egui::Context, _frame: &mut eframe::Frame) {
        self.receive(ctx);
        if self.quit {
            ctx.send_viewport_cmd(egui::ViewportCommand::Close);
            return;
        }
        self.style(ctx);
        for msg in std::mem::take(&mut self.window) {
            self.window_cmd(ctx, &msg);
        }
        let nodes = self.nodes.clone();
        #[cfg(target_os = "linux")]
        for mut note in std::mem::take(&mut self.notes) {
            note["title"] = J::String(self.txt(&nodes[0].el["title"]));
            let clicks = &self.clicks.0;
            let _ = self.desktop.get_or_insert_with(|| desktop::start(clicks.clone(), ctx.clone())).send(note);
        }
        self.take_clicks(&nodes);
        self.sync_tray(ctx, &nodes);
        let root = &nodes[0].el;
        let (close, focused) = ctx.input(|i| (i.viewport().close_requested(), i.viewport().focused));
        // R3.47: with on_close the application decides what ✕ does, e.g. hide the window
        if close && root["on_close"].is_string() {
            ctx.send_viewport_cmd(egui::ViewportCommand::CancelClose);
            self.flush(&nodes);
            self.fire(root, "on_close", Some(json!({"geometry": geometry(ctx)})));
        }
        if self.focused == Some(true) && focused == Some(false) {
            self.event(&root["on_blur"], &root["id"], None);
        }
        self.focused = focused;
        // live inputs: the typed text is sent 150 ms after the last key
        let due: Vec<usize> = self.edited.iter().filter(|(_, at)| at.elapsed() >= LIVE).map(|(n, _)| *n).collect();
        for n in due {
            let el = &nodes[n].el;
            // 26.12.20 on the way to 2026 is a date too: such a field waits until the text is written out
            let done = self.text.get(&n).is_none_or(|text| {
                rules::regional(el).is_none() || self.typed(el, text).is_some_and(|v| rules::entry(el, Some(&v), self.region) == *text)
            });
            if done {
                self.commit(n, el);
            } else {
                self.edited.remove(&n);
            }
        }
        if !self.edited.is_empty() {
            ctx.request_repaint_after(LIVE);
        }
        if let Some(until) = self.toast.as_ref().and_then(|t| t.2) {
            match until.checked_duration_since(Instant::now()) {
                Some(left) => ctx.request_repaint_after(left),
                None => self.toast = None,
            }
        }
        let title = self.txt(&nodes[0].el["title"]);
        if title != self.title {
            ctx.send_viewport_cmd(egui::ViewportCommand::Title(title.clone()));
            self.title = title;
        }
    }

    fn ui(&mut self, ui: &mut egui::Ui, _frame: &mut eframe::Frame) {
        if !self.quit {
            self.page(ui);
        }
    }
}

impl Rt {
    fn enter_submits(&self, nodes: &[Node], n: usize) -> bool {
        nodes.get(n).and_then(|node| node.el.get("enter_submits")).is_some_and(|c| rules::cond(Some(c), &self.state))
    }

    /// Everything inside the window: bars, toast, body and dialogs.
    fn page(&mut self, ui: &mut egui::Ui) {
        let (start, size) = (Instant::now(), ui.ctx().content_rect().size());
        let nodes = self.nodes.clone();
        // R14.3: Enter, Escape and Tab belong to the open cell, before shortcuts and dialogs see them
        if let Some(e) = &mut self.editing {
            (e.drawn, e.key) = (false, None);
            ui.ctx().input_mut(|i| {
                i.events.retain(|event| match event {
                    egui::Event::Key { key: key @ (egui::Key::Enter | egui::Key::Escape | egui::Key::Tab), pressed: true, modifiers, .. }
                        if !(modifiers.ctrl || modifiers.alt || modifiers.command) =>
                    {
                        e.key = Some((*key, modifiers.shift));
                        false
                    }
                    _ => true,
                })
            });
        }
        // while a dialog is open only its shortcuts work (R3.32)
        let open = |d: &Node| d.el["type"] == "dialog" && self.on(&d.el, "visible") && d.el.get("open").is_some_and(|c| rules::cond(Some(c), &self.state));
        self.keys = nodes.iter().position(open).unwrap_or(0);
        // before all shortcuts: the field that has the focus comes first (R14.32)
        self.sent = self.enter.take().filter(|&(n, id)| ui.memory(|m| m.has_focus(id)) && take_enter(ui.ctx(), self.enter_submits(&nodes, n))).map(|(n, _)| n);
        // a single key belongs to the field, cell, select or open list where the user is typing (R14.34)
        let typing = std::mem::take(&mut self.select_focus) || self.editing.is_some() || ui.ctx().text_edit_focused() || egui::Popup::is_any_open(ui.ctx());
        // keys without a button of that window or dialog (R3.45)
        let scope = &nodes[self.keys].el;
        for k in scope["keys"].as_array().map(Vec::as_slice).unwrap_or(&[]) {
            let hit = |ctx: &egui::Context| match single_key(&k["key"]) {
                Some(key) => !typing && single_pressed(ctx, key),
                None => pressed(ctx, &k["key"]),
            };
            if self.on(k, "enabled") && hit(ui.ctx()) {
                self.flush(&nodes);
                self.diag.used(scope["type"].as_str().unwrap_or(""), &scope["_no"], false);
                self.event(&k["on_key"], &scope["id"], k.get("data").cloned());
            }
        }
        // lowest of all bars; an open dialog blocks it like the rest of the window
        if let Some(full) = self.diag.running() {
            let (on, over, save, drop) = if self.lang == "de" {
                ("Diagnose läuft, Inhalte werden nicht aufgezeichnet", "Diagnose beendet: Höchstdauer oder Höchstmenge erreicht", "Beenden und speichern", "Verwerfen")
            } else {
                ("Diagnostics running, contents are not recorded", "Diagnostics ended: maximum time or amount reached", "Stop and save", "Discard")
            };
            egui::Panel::bottom("diagnostics").show(ui, |ui| {
                ui.horizontal_wrapped(|ui| {
                    ui.label(if full { over } else { on });
                    if ui.button(save).clicked() {
                        self.toggle_diagnostics(&nodes);
                    }
                    if ui.button(drop).clicked() {
                        self.diag.stop();
                    }
                });
            });
        }
        // menu, toolbar and status bar stay in place while the content scrolls, as outside `.uk-body` in the web
        for (n, node) in nodes.iter().enumerate() {
            if !self.on(&node.el, "visible") {
            } else if node.el["type"] == "menu" {
                let items = node.el["items"].as_array().map(Vec::as_slice).unwrap_or(&[]);
                if self.keys == 0 {
                    self.menu_keys(ui.ctx(), items, &nodes);
                }
                egui::Panel::top("menu").show(ui, |ui| {
                    egui::containers::menu::MenuBar::new().ui(ui, |ui| self.menu(ui, items, &nodes));
                });
            } else if node.el["type"] == "toolbar" && nodes[0].kids.contains(&n) {
                egui::Panel::top(format!("toolbar{n}")).show(ui, |ui| self.layout(ui, n, &nodes));
            } else if node.el["type"] == "statusbar" {
                egui::Panel::bottom("statusbar").show(ui, |ui| self.layout(ui, n, &nodes));
            }
        }
        if let Some((text, level, _)) = self.toast.clone() {
            let ctx = ui.ctx().clone();
            // a box in the lower right corner, above everything including an open dialog
            egui::Area::new(ui.make_persistent_id("toast"))
                .anchor(egui::Align2::RIGHT_BOTTOM, [-12.0, -40.0])
                .order(egui::Order::Tooltip)
                .show(&ctx, |ui| {
                    egui::Frame::popup(ui.style()).show(ui, |ui| {
                        ui.horizontal(|ui| {
                            let color = match level.as_str() {
                                "error" => ui.visuals().error_fg_color,
                                "warning" => ui.visuals().warn_fg_color,
                                _ => ui.visuals().text_color(),
                            };
                            let text = ui.colored_label(color, text);
                            let live = if level == "error" { egui::accesskit::Live::Assertive } else { egui::accesskit::Live::Polite };
                            let _ = ui.ctx().accesskit_node_builder(text.id, |node| node.set_live(live));
                            if ui.button("✕").clicked() {
                                self.toast = None;
                            }
                        });
                    });
                });
        }
        let pad = self.space(nodes[0].el["padding"].as_str().unwrap_or("none"));
        let frame = egui::Frame::central_panel(ui.style()).inner_margin(pad);
        let (bars, body): (Vec<usize>, Vec<usize>) = nodes[0].kids.iter().copied().partition(|&k| {
            matches!(nodes[k].el["type"].as_str(), Some("menu" | "toolbar" | "statusbar" | "dialog" | "tray"))
        });
        egui::CentralPanel::default().frame(frame).show(ui, |ui| {
            self.area(ui, &body, &nodes);
            // dialogs draw themselves as modal windows on top
            for k in bars.into_iter().filter(|&k| nodes[k].el["type"] == "dialog") {
                self.draw(ui, k);
            }
        });
        // the open cell was scrolled away or its table is hidden
        if self.editing.as_ref().is_some_and(|e| !e.drawn) {
            self.commit_cell(&nodes);
        }
        // shows nothing: the screen reader reads its text whenever it changes
        if !self.said.is_empty() {
            let spot = egui::Rect::from_min_size(ui.ctx().content_rect().min, egui::Vec2::splat(1.0));
            let said = ui.interact(spot, ui.make_persistent_id("said"), egui::Sense::hover());
            let _ = ui.ctx().accesskit_node_builder(said.id, |node| {
                node.set_role(egui::Role::Label);
                node.set_value(self.said.as_str());
                node.set_live(egui::accesskit::Live::Polite);
            });
        }
        if self.diag.drawn(start, [size.x, size.y]) {
            ui.ctx().request_repaint();
        }
    }
}

/// The socket thread: sends what the window queued, hands what arrives to the window.
fn pump(mut ws: WebSocket<TcpStream>, rx: Receiver<String>, tx: Sender<Option<String>>, ctx: egui::Context) {
    use std::io::ErrorKind::{TimedOut, WouldBlock};
    let gone = || {
        let _ = tx.send(None);
        ctx.request_repaint();
    };
    loop {
        loop {
            match rx.try_recv() {
                Ok(text) => {
                    if let Err(e) = ws.send(Message::from(text)) {
                        eprintln!("uikit-native:send: {e}");
                        return gone();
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
        // shortcut: waits up to 5 ms for incoming data before it sends again (200 wake-ups per second when idle),
        // upgrade to separate sending and receiving if either matters
        match ws.read() {
            Ok(Message::Close(_)) => return gone(),
            Ok(msg) if msg.is_text() => {
                let _ = tx.send(Some(msg.to_text().unwrap_or("").to_string()));
                ctx.request_repaint();
            }
            Ok(_) => {}
            Err(tungstenite::Error::Io(e)) if matches!(e.kind(), WouldBlock | TimedOut) => {}
            Err(e) => {
                eprintln!("uikit-native:connection lost: {e}");
                return gone();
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
    eprintln!("uikit-native:{message}");
    std::process::exit(code)
}

/// System fonts for egui; the first file found of each list.
fn fonts() -> egui::FontDefinitions {
    let load = |paths: &[&str]| paths.iter().find_map(|p| std::fs::read(p).ok());
    let Some(sans) = load(SANS) else {
        die(1, &format!("no usable font found; looked for:\n  {}\nInstall one of them (Linux: e.g. fonts-dejavu-core).", SANS.join("\n  ")));
    };
    let mut fonts = egui::FontDefinitions::empty();
    fonts.font_data.insert("sans".into(), Arc::new(egui::FontData::from_owned(sans)));
    let mut text = vec!["sans".to_string()];
    if let Some(bytes) = load(SYMBOLS) {
        fonts.font_data.insert("symbols".into(), Arc::new(egui::FontData::from_owned(bytes)));
        text.push("symbols".into());
    }
    let mut mono = text.clone();
    if let Some(bytes) = load(MONO) {
        fonts.font_data.insert("mono".into(), Arc::new(egui::FontData::from_owned(bytes)));
        mono.insert(0, "mono".into());
    }
    fonts.families.insert(egui::FontFamily::Proportional, text);
    fonts.families.insert(egui::FontFamily::Monospace, mono);
    fonts
}

fn main() {
    if let Some(arg) = std::env::args_os().nth(1) {
        if arg == "--version" {
            println!("uikit-native {}", env!("CARGO_PKG_VERSION"));
        } else {
            println!("{USAGE}");
        }
        return;
    }
    let start = Instant::now();
    let url = std::env::var("UIKIT_URL").unwrap_or_else(|_| die(1, "UIKIT_URL is not set. This program is started by a uikit application (see --help)."));
    let host = host_of(&url).unwrap_or_else(|| die(1, &format!("UIKIT_URL must start with http:// or ws://, got '{url}'")));
    let fonts = fonts(); // before connecting: without a font there is nothing to show
    let stream = TcpStream::connect(host).unwrap_or_else(|e| die(1, &format!("cannot connect to {host}: {e}")));
    let _ = stream.set_nodelay(true); // small messages leave at once; without it they only leave later
    let (mut ws, _) = tungstenite::client(format!("ws://{host}/ws").as_str(), stream)
        .unwrap_or_else(|e| die(1, &format!("WebSocket handshake with {host} failed: {e}")));
    let connected = Instant::now();

    let mut hello = json!({"type": "hello", "protocol": 1, "renderer": "native",
        "token": std::env::var("UIKIT_TOKEN").unwrap_or_default()});
    let lang: String = std::env::var("LANG").unwrap_or_default().chars().take(2).collect();
    if lang.len() == 2 && lang.chars().all(|c| c.is_ascii_lowercase()) {
        hello["lang"] = json!(lang);
    }
    ws.send(Message::from(hello.to_string())).unwrap_or_else(|e| die(1, &format!("send: {e}")));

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
    let (tx_out, rx_out) = channel();
    let (tx_in, rx_in) = channel();
    let code = Rc::new(std::cell::Cell::new(0));
    let mut rt = Rt::new(tx_out, rx_in, code.clone());
    rt.diag.origin.set(start);
    rt.diag.mark("connected", connected);
    if let Err((code, message)) = rt.build(&first) {
        let _ = ws.send(Message::from(json!({"type": "error", "code": code, "message": message}).to_string()));
        let _ = ws.close(None);
        let _ = ws.flush();
        die(2, &format!("{code}: {message}"));
    }
    rt.title = rt.txt(&rt.nodes[0].el["title"]);

    if let Err(e) = ws.get_ref().set_read_timeout(Some(Duration::from_millis(5))) {
        die(1, &format!("socket: {e}"));
    }
    // the socket thread starts at once (it sends the first rows requests) and gets the
    // window's context as soon as the window exists, to wake it up
    let (ctx_tx, ctx_rx) = channel::<egui::Context>();
    let socket = std::thread::spawn(move || {
        if let Ok(ctx) = ctx_rx.recv() {
            pump(ws, rx_out, tx_in, ctx);
        }
    });
    let options = eframe::NativeOptions {
        viewport: egui::ViewportBuilder::default()
            .with_title(rt.title.clone())
            .with_inner_size([1100.0, 750.0])
            .with_app_id("uikit")
            .with_visible(rt.nodes[0].el["hidden"] != true), // R3.47: until app.window(visible=True)
        ..Default::default()
    };
    let result = eframe::run_native(
        "uikit",
        options,
        Box::new(move |cc| {
            cc.egui_ctx.set_fonts(fonts);
            let _ = ctx_tx.send(cc.egui_ctx.clone());
            Ok(Box::new(rt))
        }),
    );
    if let Err(e) = result {
        eprintln!("uikit-native:window: {e}");
        code.set(1);
    }
    // the window and with it the channel are gone, which ends the socket thread
    let _ = socket.join();
    std::process::exit(code.get());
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
    fn shortcuts_follow_r3_32() {
        use egui::Key;
        assert_eq!(key_spec("Ctrl+S"), Some((true, false, false, Key::S)));
        assert_eq!(key_spec("Ctrl+Alt+Shift+1"), Some((true, true, true, Key::Num1)));
        assert_eq!(key_spec("F1"), Some((false, false, false, Key::F1)));
        assert_eq!(key_spec("Delete"), Some((false, false, false, Key::Delete)));
        assert_eq!(key_spec("Ctrl+Enter"), Some((true, false, false, Key::Enter)));
        // R3.45: Escape, arrows and page keys also alone, Tab with Ctrl or Alt
        assert_eq!(key_spec("Escape"), Some((false, false, false, Key::Escape)));
        assert_eq!(key_spec("Alt+Shift+ArrowUp"), Some((false, true, true, Key::ArrowUp)));
        assert_eq!(key_spec("PageDown"), Some((false, false, false, Key::PageDown)));
        assert_eq!(key_spec("Ctrl+Tab"), Some((true, false, false, Key::Tab)));
        // letters, digits, Enter and Tab need Ctrl or Alt; no other keys or modifiers
        for bad in ["S", "Enter", "Shift+S", "Tab", "Shift+Tab", "F13", "Ctrl+s", "Meta+S", "Ctrl+Space", "Up", "Ctrl+", ""] {
            assert_eq!(key_spec(bad), None, "{bad}");
        }
    }

    #[test]
    fn navigation_keys_stay_within_the_table() {
        assert_eq!(next_row(None, 1, 5), Some(0)); // no selection: down is the first row
        assert_eq!(next_row(None, -1, 5), Some(0));
        assert_eq!(next_row(Some(1), 1, 5), Some(2));
        assert_eq!(next_row(Some(1), 8, 5), Some(4)); // page past the end
        assert_eq!(next_row(Some(3), -8, 5), Some(0));
        assert_eq!(next_row(None, 1, 0), None);
    }

    #[test]
    fn windows_are_kept_on_the_screen() {
        let (v, p) = (egui::vec2, egui::pos2);
        let screen = Some(v(1920.0, 1080.0));
        assert_eq!(keep_on_screen(v(100.0, 200.0), v(400.0, 300.0), screen), p(100.0, 200.0));
        // the pointer at the lower right corner: the window opens left of and above it
        assert_eq!(keep_on_screen(v(1900.0, 1000.0), v(400.0, 300.0), screen), p(1520.0, 780.0));
        assert_eq!(keep_on_screen(v(-50.0, -5.0), v(400.0, 300.0), screen), p(0.0, 0.0));
        // bigger than the screen: top left; monitor unknown: as asked, but not negative
        assert_eq!(keep_on_screen(v(10.0, 10.0), v(3000.0, 300.0), screen), p(0.0, 10.0));
        assert_eq!(keep_on_screen(v(5000.0, -1.0), v(400.0, 300.0), None), p(5000.0, 0.0));
    }

    #[test]
    fn images_only_from_png_or_jpeg_data_urls_and_sized_as_object_fit() {
        let png = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=";
        assert_eq!(decode_image(png).map(|p| p.resolution()), Some([1, 1]));
        for bad in ["data:image/svg+xml;base64,PHN2Zz4=", "data:image/png;base64,!!", ""] {
            assert!(decode_image(bad).is_none(), "{bad}");
        }
        let v = egui::vec2;
        let full = egui::Rect::from_min_max(egui::pos2(0.0, 0.0), egui::pos2(1.0, 1.0));
        // 200x100 picture in a 50x50 box: contain shows it 50x25, cover fills and shows the middle half
        assert_eq!(image_box(v(200.0, 100.0), Some(50.0), Some(50.0), false), (v(50.0, 50.0), v(50.0, 25.0), full));
        let (_, shown, uv) = image_box(v(200.0, 100.0), Some(50.0), Some(50.0), true);
        assert_eq!((shown, uv), (v(50.0, 50.0), egui::Rect::from_min_max(egui::pos2(0.25, 0.0), egui::pos2(0.75, 1.0))));
        // only the width: the height follows the aspect ratio; nothing given: natural size
        assert_eq!(image_box(v(200.0, 100.0), Some(80.0), None, false).0, v(80.0, 40.0));
        assert_eq!(image_box(v(24.0, 24.0), None, None, false).0, v(24.0, 24.0));
    }

    #[test]
    fn context_menu_entries_are_worked_out_before_drawing() {
        let state = json!({"on": false});
        let items = json!([
            {"text": "Open", "on_click": "open"},
            {"separator": true},
            {"text": "Ping", "on_click": "ping", "enabled": {"path": "on", "eq": true}},
            {"text": "Gone", "on_click": "gone", "visible": {"path": "on", "eq": true}},
            {"text": "More", "items": [{"text": "Sub", "on_click": "sub"}]},
            {"text": "Dark", "on_click": "dark", "checked": "{!on}", "csv": "devices"}
        ]);
        let got = context_items(items.as_array().unwrap(), &J::Null, &state, rules::region(""));
        assert_eq!(got.len(), 5); // "Gone" is hidden
        assert_eq!(got[0], json!({"text": "Open", "enabled": true, "on_click": "open"}));
        assert_eq!(got[1], json!({"separator": true}));
        assert_eq!(got[2]["enabled"], false);
        assert_eq!(got[3]["items"][0]["on_click"], "sub");
        assert_eq!(got[4]["csv"], "devices");
        assert_eq!(got[4]["checked"], true); // R3.48: only entries with `checked` get one
    }

    #[test]
    fn tray_pixels_are_argb() {
        let picture = egui::ColorImage::from_rgba_unmultiplied([2, 1], &[10, 20, 30, 255, 1, 2, 3, 0]);
        assert_eq!(argb(&picture), [255, 10, 20, 30, 0, 0, 0, 0]);
    }

    #[test]
    fn filter_patterns_become_extensions() {
        assert_eq!(extensions("*.png; *.jpg"), ["png", "jpg"]);
        assert_eq!(extensions("*.ui.json,*.json"), ["ui.json", "json"]);
        assert!(extensions("*").is_empty());
        assert!(extensions("").is_empty());
    }

    #[test]
    fn hidden_active_tab_gives_way_to_the_first_visible_one() {
        assert_eq!(shown_tab(1, &[true, true, true]), Some(1));
        assert_eq!(shown_tab(1, &[false, false, true]), Some(2));
        assert_eq!(shown_tab(0, &[false, true, true]), Some(1));
        assert_eq!(shown_tab(7, &[true, true]), Some(0)); // index past the end
        assert_eq!(shown_tab(0, &[false, false]), None);
    }

    #[test]
    fn paged_rows_are_asked_for_once_and_only_asked_pages_are_taken() {
        let (tx, rx) = channel();
        let mut paged = Paged::new(tx, Rc::new(diagnostics::Recorder::new()), "log");
        paged.request(0);
        paged.request(0);
        assert_eq!(rx.try_iter().count(), 1);
        paged.fill(&json!({"id": "log", "offset": 300, "total": 500, "rows": [{"a": 1}]}));
        assert_eq!(paged.total, 0); // nobody asked for offset 300
        paged.fill(&json!({"id": "log", "offset": 0, "total": 500, "rows": [{"a": 1}, {"a": 2}]}));
        assert_eq!(paged.total, 500);
        assert_eq!(paged.row(1), Some(&json!({"a": 2})));
        assert_eq!(paged.row(250), None); // empty for now, and the page is requested
        assert_eq!(paged.row(260), None); // same page: not asked again
        let asked: Vec<J> = rx.try_iter().map(|m| serde_json::from_str(&m).unwrap()).collect();
        assert_eq!(asked.len(), 1);
        assert_eq!(asked[0]["offset"], 200);
        paged.sort = json!({"key": "a", "dir": "desc"});
        paged.fill(&json!({"id": "log", "reset": true, "offset": 0, "total": 0, "rows": []}));
        assert_eq!(paged.peek(1), None);
        let again: J = serde_json::from_str(&rx.try_iter().last().unwrap()).unwrap();
        assert_eq!((again["offset"].clone(), again["sort"]["dir"].clone()), (json!(0), json!("desc")));
    }

    #[test]
    fn badges_follow_the_web_rule() {
        let map = json!({"online": "success", "offline": "danger"});
        let pairs = |v: J| badges(Some(&v), &map).into_iter().map(|(t, c)| format!("{t}:{c}")).collect::<Vec<_>>();
        assert_eq!(pairs(json!("online")), ["online:success"]);
        assert_eq!(pairs(json!(["offline", null, "", "x", 3])), ["offline:danger", "x:neutral", "3:neutral"]);
        assert!(pairs(json!(null)).is_empty() && badges(None, &map).is_empty());
        // R14.30: free colours; what is no colour, or no map at all, is neutral
        let free = json!({"a": "#3366cc", "b": "#36c", "c": "pink", "d": 5, "e": "#aéaaa", "f": "#+1+1+1"});
        let colors = |map: &J| badges(Some(&json!(["a", "b", "c", "d", "e", "f"])), map).into_iter().map(|(_, c)| c).collect::<Vec<_>>();
        assert_eq!(colors(&free), ["#3366cc", "neutral", "neutral", "neutral", "neutral", "neutral"]);
        for map in [json!(null), json!("red"), json!([1])] {
            assert_eq!(colors(&map), ["neutral"; 6]);
        }
    }

    /// R14.30: marks take their colours from the state.
    #[test]
    fn badges_with_colours_from_the_state_are_shown() {
        let table = json!({"type": "table", "id": "t", "rows": "{rows}", "columns": [{"key": "kind", "title": "Kind", "badges": "{colors}"}]});
        for colors in [json!({"work": "#3366cc"}), json!(null)] {
            let (h, _sent) = shown(json!([table]), json!({"rows": [{"id": 1, "kind": ["work", "home"]}], "colors": colors}));
            seen(&h, "work");
            seen(&h, "home");
        }
    }

    /// R14.30: opening the picker writes nothing, a picked colour arrives as `#rrggbb`.
    #[test]
    fn color_field_writes_only_what_was_picked() {
        let (mut h, sent) = shown(
            json!([{"type": "input", "id": "c", "label": "Colour", "kind": "color", "value": "{c}", "on_change": "picked"}]),
            json!({"c": null}),
        );
        h.get_by_role(egui::Role::ColorWell).click();
        h.run();
        assert!(told(&sent).is_empty());
        // the red value of the picker, typed
        h.get_all_by_role(egui::Role::SpinButton).next().expect("the picker is open").click();
        h.run();
        h.event(egui::Event::Text("51".into()));
        h.run();
        press(&mut h, egui::Key::Enter);
        let got = told(&sent);
        let color = got.first().and_then(|m| m[2].as_str()).expect("a change").to_string();
        assert!(hex(&color).is_some() && color.ends_with("0000") && color != "#000000", "{color}");
        assert_eq!(got[..2], [json!(["change", "c", color]), json!(["picked", {"value": color}])]);
    }

    #[test]
    fn stat_tint_only_for_known_variants_and_mixes_14_percent() {
        let palette = json!({"danger": "#ff0000", "surface": "#ffffff"});
        let (c, bg) = stat_tint("danger", &palette).unwrap();
        assert_eq!((c, bg), (egui::Color32::from_rgb(255, 0, 0), egui::Color32::from_rgb(255, 219, 219)));
        assert!(stat_tint("neutral", &palette).is_none() && stat_tint("", &palette).is_none() && stat_tint("pink", &palette).is_none());
    }

    #[test]
    fn growing_children_share_what_the_others_leave() {
        // nothing grows: natural sizes, whatever the space
        assert_eq!(distribute(500.0, 8.0, &[(30.0, 0.0), (40.0, 0.0)]), [30.0, 40.0]);
        // 500 - 30 - 40 - 2 gaps of 8 = 414 for the one that grows
        assert_eq!(distribute(500.0, 8.0, &[(30.0, 0.0), (999.0, 1.0), (40.0, 0.0)]), [30.0, 414.0, 40.0]);
        // shares by grow 1:3
        assert_eq!(distribute(408.0, 8.0, &[(0.0, 1.0), (0.0, 3.0)]), [100.0, 300.0]);
        // too little space: the growing one gets nothing, the others keep their size
        assert_eq!(distribute(50.0, 0.0, &[(60.0, 0.0), (10.0, 2.0)]), [60.0, 0.0]);
        assert!(distribute(100.0, 8.0, &[]).is_empty());
    }

    #[test]
    fn theme_colours_reach_egui_and_bad_ones_turn_grey() {
        assert_eq!(color(&json!("#2563eb")), egui::Color32::from_rgb(0x25, 0x63, 0xeb));
        assert_eq!(color(&json!("blue")), egui::Color32::GRAY);
        assert_eq!(color(&json!(null)), egui::Color32::GRAY);
        let theme = json!({"radius": 6, "light": {"background": "#f4f4f5", "selection": "#2563eb", "border": "#d4d4d8", "border_input": "#8a8a94"},
            "dark": {"background": "#18181b", "border": "#3f3f46"}});
        let light = visuals(&theme, false);
        // fields get the stronger border, dividers keep the subtle one; without it both use `border`
        assert_eq!(light.widgets.inactive.bg_stroke.color, egui::Color32::from_rgb(0x8a, 0x8a, 0x94));
        assert_eq!(light.widgets.noninteractive.bg_stroke.color, egui::Color32::from_rgb(0xd4, 0xd4, 0xd8));
        assert_eq!(visuals(&theme, true).widgets.inactive.bg_stroke.color, egui::Color32::from_rgb(0x3f, 0x3f, 0x46));
        assert_eq!(light.panel_fill, egui::Color32::from_rgb(0xf4, 0xf4, 0xf5));
        assert_eq!(light.selection.bg_fill, egui::Color32::from_rgb(0x25, 0x63, 0xeb));
        assert_eq!(light.widgets.inactive.corner_radius, egui::CornerRadius::same(6));
        let dark = visuals(&theme, true);
        assert!(dark.dark_mode);
        assert_eq!(dark.panel_fill, egui::Color32::from_rgb(0x18, 0x18, 0x1b));
    }

    #[test]
    fn divider_follows_the_pointer_within_ten_to_ninety_percent() {
        // 406 px with the divider leave 400 for the panes; pointer on the divider's middle at 163 → 160:240
        assert_eq!(drag_ratio(163.0, 406.0), 0.4);
        assert_eq!(drag_ratio(-50.0, 406.0), 0.1);
        assert_eq!(drag_ratio(900.0, 406.0), 0.9);
        // a split smaller than its divider must not divide by zero
        assert_eq!(drag_ratio(3.0, 0.0), 0.1);
    }

    #[test]
    fn dialog_children_are_validated_with_the_dialog() {
        let root = json!({"type": "window", "children": [
            {"type": "input", "id": "a"},
            {"type": "dialog", "children": [{"type": "input", "id": "b"}]}
        ]});
        let mut nodes = Vec::new();
        flatten(&root, 0, &mut nodes);
        let scopes: Vec<usize> = nodes.iter().map(|n| n.scope).collect();
        assert_eq!(scopes, [0, 0, 0, 2]);
        assert_eq!(nodes[2].kids, [3]);
        assert!(nodes[2].el.get("children").is_none());
    }

    #[test]
    fn repeat_entries_come_after_the_template_and_follow_the_list() {
        let root = json!({"type": "window", "children": [
            {"type": "dialog", "children": [{"type": "repeat", "items": "{rows}", "children": [{"type": "row", "children": [{"type": "input", "value": "{.name}"}]}]}]},
            {"type": "text", "text": "after"}
        ]});
        let mut nodes = Vec::new();
        flatten(&root, 0, &mut nodes);
        assert_eq!(nodes.len(), 4); // window, dialog, repeat, text: the pattern is no node
        let state = json!({"rows": [{"name": "a"}, {"name": "b"}]});
        assert_eq!(lengths(&nodes, &state), [2]);
        let grown = entries(&nodes, 4, &state);
        assert_eq!(grown[3].el["text"], "after");
        assert_eq!(grown[2].kids, [4, 6]);
        assert_eq!(grown[5].el["value"], "{rows.0.name}");
        assert_eq!(grown[7].el["value"], "{rows.1.name}");
        assert_eq!(grown[7].el["_index"], 1);
        assert_eq!(grown[7].scope, 1); // validated with the dialog
        let shrunk = entries(&grown, 4, &json!({"rows": []}));
        assert_eq!((shrunk.len(), shrunk[2].kids.len()), (4, 0));
        assert_eq!(lengths(&nodes, &json!({"rows": 5})), [0]);
    }

    #[test]
    fn nested_repeat_gets_entries_per_outer_entry() {
        let root = json!({"type": "window", "children": [
            {"type": "repeat", "items": "{c}", "children": [{"type": "column", "children": [
                {"type": "repeat", "items": "{.p}", "children": [{"type": "button", "text": "{.n}"}]}]}]}
        ]});
        let mut nodes = Vec::new();
        flatten(&root, 0, &mut nodes);
        let state = json!({"c": [{"p": [{"n": "a"}, {"n": "b"}]}, {"p": []}]});
        let grown = entries(&nodes, 2, &state);
        assert_eq!(lengths(&grown, &state), [2, 2, 0]); // outer, then each entry's inner repeat
        let buttons: Vec<&J> = grown.iter().filter(|n| n.el["type"] == "button").map(|n| &n.el).collect();
        assert_eq!(buttons.len(), 2);
        assert_eq!(buttons[1]["text"], "{c.0.p.1.n}");
        assert_eq!(buttons[1]["_indexes"], json!([0, 1]));
        let more = json!({"c": [{"p": [{"n": "a"}, {"n": "b"}]}, {"p": [{"n": "x"}]}]});
        assert_ne!(lengths(&grown, &more), lengths(&grown, &state)); // an inner list grew: rebuild
    }

    #[test]
    fn tabs_and_table_in_an_entry_are_bound_to_it_and_events_carry_its_index() {
        let root = json!({"type": "window", "children": [
            {"type": "repeat", "items": "{c}", "children": [{"type": "tabs", "value": "{.tab}", "children": [
                {"type": "tab", "title": "x", "children": [{"type": "table", "rows": "{.inv}", "selected": "{.sel}", "on_select": "pick",
                    "columns": [{"key": "no", "title": "@no"}]}]}]}]}
        ]});
        let mut nodes = Vec::new();
        flatten(&root, 0, &mut nodes);
        let grown = entries(&nodes, 2, &json!({"c": [{}, {}]}));
        let tabs: Vec<&J> = grown.iter().filter(|n| n.el["type"] == "tabs").map(|n| &n.el).collect();
        assert_eq!(tabs[1]["value"], "{c.1.tab}");
        let table = &grown.iter().rfind(|n| n.el["type"] == "table").unwrap().el;
        assert_eq!((&table["rows"], &table["selected"], &table["columns"][0]["key"]), (&json!("{c.1.inv}"), &json!("{c.1.sel}"), &json!("no")));
        assert_eq!(indexed(table, Some(json!({"row_key": 7}))), Some(json!({"row_key": 7, "index": 1, "indexes": [1]})));
        assert_eq!(indexed(&json!({"type": "table"}), None), None); // outside a repeat: unchanged
    }

    #[test]
    fn date_picker_opens_on_the_field_date_or_today() {
        assert_eq!(picker_date(" 2024-02-29 ").to_string(), "2024-02-29");
        let today = jiff::ZonedDateTime::now().date();
        assert_eq!(picker_date(""), today);
        assert_eq!(picker_date("2024-02-30"), today);
        assert_eq!(picker_date("morgen"), today);
    }

    #[cfg(not(windows))]
    #[test]
    fn region_code_of_a_locale() {
        for (locale, code) in [("de_DE.UTF-8", "de-DE"), ("de_AT@euro", "de-AT"), ("en_DE\n", "en-DE"), ("C", "C"), ("", "")] {
            assert_eq!(region_code(locale), code);
        }
    }

    #[test]
    fn tree_rows_show_open_children_sorted_per_level() {
        let rows = vec![
            json!({"id": "b", "n": 2, "children": [{"id": "b2", "n": 9}, {"id": "b1", "n": 1}]}),
            json!({"id": "a", "n": 1, "children": [{"id": "a1", "n": 5}]}),
        ];
        let ids = |open: &[&str]| {
            let mut out = Vec::new();
            let open = open.iter().map(|k| J::from(*k).to_string()).collect();
            tree_rows(rows.clone(), Some(&("n".to_string(), false)), Some(&open), "id", 0, &mut out);
            out.iter().map(|r| (r["id"].as_str().unwrap().to_string(), r["_depth"].as_u64().unwrap())).collect::<Vec<_>>()
        };
        assert_eq!(ids(&[]), [("a".into(), 0), ("b".into(), 0)]);
        assert_eq!(ids(&["b"]), [("a".into(), 0), ("b".into(), 0), ("b1".into(), 1), ("b2".into(), 1)]);
        let mut out = Vec::new();
        tree_rows(rows.clone(), None, Some(&HashSet::new()), "id", 0, &mut out);
        assert!(out[0].get("children").is_none() && out[0]["_kids"] == true);
        out.clear();
        tree_rows(rows.clone(), None, None, "id", 0, &mut out);
        assert_eq!(out.len(), 5); // None: all open
    }

    #[test]
    fn align_end_and_center_only() {
        assert_eq!(align(&json!({"align": "end"})), Some(egui::Align::Max));
        assert_eq!(align(&json!({"align": "center"})), Some(egui::Align::Center));
        assert_eq!(align(&json!({"align": "start"})), None);
        assert_eq!(align(&json!({})), None);
    }

    #[test]
    fn dialog_size_stays_inside_the_window() {
        assert_eq!(dialog_size(&json!({"width": 560}), "width", 1000.0), Some(560.0));
        assert_eq!(dialog_size(&json!({"width": 560}), "width", 400.0), Some(368.0));
        assert_eq!(dialog_size(&json!({"height": 900}), "height", 700.0), Some(668.0));
        assert_eq!(dialog_size(&json!({}), "width", 1000.0), None);
    }

    /// TaxMe G19: an input that was never drawn (a tab not opened) keeps its value on the next click.
    #[test]
    fn inputs_never_drawn_keep_their_value_and_pass_the_check() {
        let input = json!({"type": "input", "id": "days", "value": "{n.days}", "required": true});
        let init = json!({"protocol": 1, "mode": "light", "lang": "en", "theme": {}, "i18n": {},
            "template": {"uikit": 1, "root": {"type": "window", "title": "t", "children": [input]}},
            "state": {"n": {"days": "0"}}});
        let (tx, sent) = channel();
        let (_incoming, rx) = channel();
        let mut rt = Rt::new(tx, rx, Rc::new(std::cell::Cell::new(0)));
        rt.build(&init).unwrap();
        let nodes = rt.nodes.clone();
        rt.flush(&nodes);
        assert_eq!(rt.state["n"]["days"], "0");
        assert!(sent.try_iter().all(|m| !m.contains("\"change\"")), "no change sent for a field never drawn");
        assert!(rt.validate(&nodes, 0), "checked with the value from the state, not with empty text");
    }

    /// TaxMe G18: a split right inside a split pane fills the pane.
    #[test]
    fn split_in_a_split_pane_fills_it() {
        let text = json!({"type": "text", "text": "x"});
        let inner = json!({"type": "split", "orientation": "vertical", "children": [text.clone(), text.clone()]});
        let outer = json!({"type": "split", "children": [text, inner]});
        let mut nodes = Vec::new();
        flatten(&json!({"type": "window", "children": [outer]}), 0, &mut nodes);
        let splits: Vec<usize> = (0..nodes.len()).filter(|&k| nodes[k].el["type"] == "split").collect();
        assert_eq!(splits.iter().map(|&k| in_split(k, &nodes)).collect::<Vec<_>>(), [false, true]);
    }

    // Click tests (R14.7): real pointer and key events against a window that is not shown.
    use egui_kittest::{kittest::Queryable, Harness, Node as Seen};

    fn shown(children: J, state: J) -> (Harness<'static, Rt>, Receiver<String>) {
        let init = json!({"protocol": 1, "mode": "light", "lang": "en", "i18n": {},
            "theme": serde_json::from_str::<J>(include_str!("../../themes/default.theme.json")).unwrap(),
            "template": {"uikit": 1, "root": {"type": "window", "title": "t", "children": children}},
            "state": state});
        let (tx, sent) = channel();
        let (_incoming, rx) = channel();
        let mut rt = Rt::new(tx, rx, Rc::new(std::cell::Cell::new(0)));
        rt.build(&init).unwrap();
        // sizes settle over some frames; which signs the system's font has is not what is tested here
        let builder = Harness::builder().with_size(egui::vec2(900.0, 600.0)).with_max_steps(30).allow_missing_glyphs();
        let mut h = builder.with_context_setup(|ctx| ctx.set_fonts(fonts())).build_ui_state(
            |ui: &mut egui::Ui, rt: &mut Rt| {
                rt.receive(ui.ctx());
                rt.style(ui.ctx());
                rt.page(ui);
            },
            rt,
        );
        h.run();
        (h, sent)
    }

    /// A button by its label or a text by its content.
    fn seen<'a>(h: &'a Harness<'static, Rt>, text: &'a str) -> Seen<'a> {
        h.query_by_label(text).or_else(|| h.query_by_value(text)).unwrap_or_else(|| panic!("not shown: {text}"))
    }

    fn click_on(h: &mut Harness<'static, Rt>, text: &str) {
        seen(h, text).click();
        h.run();
    }

    fn type_in(h: &mut Harness<'static, Rt>, text: &str) {
        h.get_by_role(egui::Role::TextInput).type_text(text);
        h.run();
    }

    fn press(h: &mut Harness<'static, Rt>, key: egui::Key) {
        h.key_press(key);
        h.run();
    }

    /// The application changes a value.
    fn patch(h: &mut Harness<'static, Rt>, path: &str, value: J) {
        h.state_mut().on_message(&json!({"type": "patch", "ops": [{"path": path, "value": value}]}).to_string());
        h.step(); // no event asks for a frame here
        h.run();
    }

    /// The rows of the only table as it shows them.
    fn table_rows(h: &Harness<'static, Rt>) -> Rc<Vec<J>> {
        let rt = h.state();
        let n = rt.nodes.iter().position(|b| b.el["type"] == "table").unwrap();
        rt.rows(n, &rt.nodes[n].el)
    }

    /// What the application got since the last call: [event, data] or ["change", path, value].
    fn told(sent: &Receiver<String>) -> Vec<J> {
        sent.try_iter()
            .map(|m| serde_json::from_str::<J>(&m).unwrap())
            .map(|m| if m["type"] == "change" { json!(["change", m["path"], m["value"]]) } else { json!([m["name"], m["data"]]) })
            .collect()
    }

    fn open_column(h: &Harness<'static, Rt>) -> Option<String> {
        h.state().editing.as_ref().map(|e| e.column.clone())
    }

    fn parts() -> (J, J) {
        let table = json!({"type": "table", "id": "parts", "rows": "{rows}", "on_select": "picked", "on_edit": "edited", "columns": [
            {"key": "name", "title": "Name", "edit": "text"},
            {"key": "ok", "title": "Checked", "edit": "checkbox"},
            {"key": "unit", "title": "Unit", "edit": "text"},
            {"key": "no", "title": "No", "on_click": "open"},
            {"key": "note", "title": "Note"}]});
        (table, json!({"open": true, "rows": [{"id": 1, "name": "Bolt", "ok": false, "unit": "pcs", "no": "A7", "note": "hello"}]}))
    }

    fn edited(key: &str, value: J) -> J {
        json!(["edited", {"row_key": 1, "key": key, "value": value}])
    }

    #[test]
    fn click_arrives_though_a_message_above_the_button_goes() {
        let (mut h, sent) = shown(
            json!([{"type": "input", "id": "n", "label": "Part", "value": "{n}", "required": true, "message": "needed"},
                {"type": "button", "text": "Save", "on_click": "save", "validate": true}]),
            json!({"n": ""}),
        );
        click_on(&mut h, "Save");
        assert!(told(&sent).is_empty());
        seen(&h, "needed");
        h.get_by_role(egui::Role::TextInput).click();
        h.run();
        type_in(&mut h, "x");
        click_on(&mut h, "Save");
        // the value before the event, and the event although the button moved up
        assert_eq!(told(&sent), [json!(["change", "n", "x"]), json!(["save", null])]);
    }

    /// R14.31
    #[test]
    fn tooltips_show_on_texts_and_fields() {
        // fields with a label: without one egui makes the tooltip their accessible name, there before the pointer is
        for (el, role) in [
            (json!({"type": "text", "text": "here", "tooltip": "{tip}"}), None),
            (json!({"type": "stat", "text": "here", "label": "x", "tooltip": "{tip}"}), None),
            (json!({"type": "input", "id": "i", "label": "x", "value": "{v}", "tooltip": "{tip}"}), Some(egui::Role::TextInput)),
            (json!({"type": "select", "id": "s", "label": "x", "value": "{v}", "options": [{"value": "here"}], "tooltip": "{tip}"}), Some(egui::Role::ComboBox)),
        ] {
            let (mut h, _sent) = shown(json!([el.clone()]), json!({"v": "here", "tip": "more about it"}));
            let there = |h: &Harness<'static, Rt>| h.query_by_label("more about it").or_else(|| h.query_by_value("more about it")).is_some();
            assert!(!there(&h), "{el}");
            let at = role.map_or_else(|| seen(&h, "here"), |r| h.get_by_role(r)).rect().center();
            h.hover_at(at);
            h.run_steps(8);
            assert!(there(&h), "{el}");
        }
    }

    /// R14.32
    #[test]
    fn multiline_field_submits_with_ctrl_enter() {
        use egui::{Key, Modifiers};
        let ctrl = Modifiers { ctrl: true, command: true, ..Modifiers::NONE };
        let field = |more: J| {
            let mut el = json!({"type": "input", "id": "m", "label": "Text", "kind": "multiline", "value": "{m}", "on_submit": "send"});
            el.as_object_mut().unwrap().extend(more.as_object().unwrap().clone());
            let (mut h, sent) = shown(json!([el]), json!({"m": "", "quick": true}));
            h.get_by_role(egui::Role::MultilineTextInput).click();
            h.run();
            (h, sent)
        };
        let write = |h: &mut Harness<'static, Rt>, text: &str| {
            h.get_by_role(egui::Role::MultilineTextInput).type_text(text);
            h.run();
        };
        let (mut h, sent) = field(json!({}));
        write(&mut h, "a");
        press(&mut h, Key::Enter);
        assert!(told(&sent).is_empty(), "Enter makes a new line");
        h.key_press_modifiers(ctrl, Key::Enter);
        h.run();
        assert_eq!(told(&sent), [json!(["change", "m", "a\n"]), json!(["send", null])]);

        let (mut h, sent) = field(json!({"enter_submits": "{quick}"}));
        write(&mut h, "a");
        h.key_press_modifiers(Modifiers::SHIFT, Key::Enter);
        h.run();
        write(&mut h, "b");
        assert!(told(&sent).is_empty(), "Shift+Enter makes a new line");
        press(&mut h, Key::Enter);
        assert_eq!(told(&sent), [json!(["change", "m", "a\nb"]), json!(["send", null])]);
        h.key_press_modifiers(ctrl, Key::Enter);
        h.run();
        assert_eq!(told(&sent), [json!(["send", null])], "the field keeps the focus");
    }

    /// R14.34
    #[test]
    fn single_keys_rest_while_the_user_types() {
        use egui::{Key, Modifiers};
        assert_eq!(single_key(&json!("N")), Some(Key::N));
        assert_eq!(single_key(&json!("7")), Some(Key::Num7));
        assert_eq!(single_key(&json!("/")), Some(Key::Slash));
        for other in ["n", "F1", "Ctrl+N", "Delete", "?", ""] {
            assert_eq!(single_key(&json!(other)), None, "{other}");
        }
        let (mut h, sent) = shown(
            json!([{"type": "input", "id": "i", "label": "Part", "value": "{v}"},
                {"type": "select", "id": "s", "label": "Unit", "value": "{s}", "options": [{"value": "x"}]}]),
            json!({"v": "", "s": "x"}),
        );
        Rc::make_mut(&mut h.state_mut().nodes)[0].el["keys"] =
            json!([{"key": "N", "on_key": "new"}, {"key": "7", "on_key": "seven"}, {"key": "/", "on_key": "find"}]);
        press(&mut h, Key::N);
        assert_eq!(told(&sent), [json!(["new", null])]);
        // Shift+7 is / on the German keyboard
        h.key_press_modifiers(Modifiers::SHIFT, Key::Slash);
        h.run();
        assert_eq!(told(&sent), [json!(["find", null])]);
        for key in [Key::N, Key::Num7] {
            h.key_press_modifiers(Modifiers::SHIFT, key);
            h.run();
        }
        assert!(told(&sent).is_empty(), "not with Shift");
        h.get_by_role(egui::Role::TextInput).click();
        h.run();
        press(&mut h, Key::N);
        assert!(told(&sent).is_empty(), "not in a field");
        press(&mut h, Key::Tab);
        assert!(h.state().select_focus);
        press(&mut h, Key::N);
        assert!(told(&sent).is_empty(), "not on a select");
    }

    /// R14.49
    #[test]
    fn letters_choose_on_a_closed_select() {
        use egui::{Event, Key};
        let options = json!([{"value": 1, "label": "Bolt"}, {"value": 2, "label": "Nut"}, {"value": 3, "label": "bracket"},
            {"value": 4, "label": "Übermaß"}]);
        let letter = |h: &mut Harness<'static, Rt>, t: &str| {
            h.event(Event::Text(t.into()));
            h.run();
        };
        // value bound to the state, and kept by the display program itself
        for bound in [true, false] {
            let mut select = json!({"type": "select", "id": "s", "label": "Part", "options": options, "on_change": "picked"});
            if bound {
                select["value"] = json!("{s}");
            }
            let (mut h, sent) = shown(json!([select]), json!({"s": null}));
            letter(&mut h, "b");
            assert!(told(&sent).is_empty(), "not without the focus");
            press(&mut h, Key::Tab);
            assert!(h.state().select_focus);
            for (typed, value) in [("b", 1), ("b", 3), ("B", 1), ("ü", 4), ("n", 2)] {
                letter(&mut h, typed);
                let picked = json!(["picked", {"value": value}]);
                let expected = if bound { vec![json!(["change", "s", value]), picked] } else { vec![picked] };
                assert_eq!(told(&sent), expected, "{typed}, bound: {bound}");
            }
            for typed in ["n", "x", " "] {
                letter(&mut h, typed);
                assert!(told(&sent).is_empty(), "'{typed}' finds no other option");
            }
            h.get_by_role(egui::Role::ComboBox).click();
            h.run();
            letter(&mut h, "b");
            assert!(told(&sent).is_empty(), "not while the list is open");
        }
    }

    /// R14.35: only what the desktop did not take is shown in the window.
    #[test]
    fn message_for_the_desktop_comes_back_when_it_cannot_be_shown() {
        let (mut h, sent) = shown(json!([{"type": "text", "text": "x"}]), json!({"n": 3}));
        let rt = h.state_mut();
        rt.on_message(&json!({"type": "notify", "level": "info", "text": "{n} done", "desktop": true, "event": "show"}).to_string());
        if cfg!(target_os = "linux") {
            assert!(rt.toast.is_none());
            let note = rt.notes.pop().unwrap();
            assert_eq!(note["text"], "3 done");
            rt.clicks.0.send((note, J::Null)).unwrap();
        }
        let nodes = rt.nodes.clone();
        rt.take_clicks(&nodes);
        assert_eq!(rt.toast.as_ref().unwrap().0, "3 done");
        assert!(told(&sent).is_empty());
        // a click on the message
        rt.clicks.0.send((json!({"on_click": "show"}), J::Null)).unwrap();
        rt.take_clicks(&nodes);
        assert_eq!(told(&sent), [json!(["show", null])]);
    }

    /// R14.19: the application never gets text from a number field.
    #[test]
    fn number_field_sends_a_number_or_null() {
        let (mut h, sent) = shown(
            json!([{"type": "input", "id": "a", "label": "Amount", "value": "{a}", "kind": "number", "message": "no number"},
                {"type": "button", "text": "Save", "on_click": "save", "validate": true}]),
            json!({"a": null}),
        );
        h.state_mut().region = rules::region("de-DE");
        h.get_by_role(egui::Role::TextInput).click();
        h.run();
        type_in(&mut h, "12,5");
        click_on(&mut h, "Save");
        assert_eq!(told(&sent), [json!(["change", "a", 12.5]), json!(["save", null])]);
        h.get_by_role(egui::Role::TextInput).click();
        h.run();
        type_in(&mut h, "x");
        click_on(&mut h, "Save");
        assert_eq!(told(&sent), [json!(["change", "a", null])], "null, and no save");
        seen(&h, "no number (1234,5)");
        assert!(h.state().text[&1].contains('x'), "the text stays for correcting");
    }

    /// R14.53: the field speaks the region, the application gets the neutral value.
    #[test]
    fn date_field_takes_the_form_of_the_region() {
        let (mut h, sent) = shown(
            json!([{"type": "input", "id": "a", "label": "Due", "value": "{a}", "kind": "date"},
                {"type": "button", "text": "Save", "on_click": "save", "validate": true}]),
            json!({"a": ""}),
        );
        h.state_mut().region = rules::region("de-DE");
        h.get_by_role(egui::Role::TextInput).click();
        h.run();
        type_in(&mut h, "1.2.26");
        click_on(&mut h, "Save");
        assert_eq!(told(&sent), [json!(["change", "a", "2026-02-01"]), json!(["save", null])]);
        assert_eq!(h.state().text[&1], "01.02.2026");
        patch(&mut h, "a", json!("2026-12-26"));
        h.run();
        assert_eq!(h.state().text[&1], "26.12.2026");
        h.state_mut().region = rules::region("en-US");
        h.run();
        assert_eq!(h.state().text[&1], "12/26/2026", "another region while the window is open");
        h.get_by_role(egui::Role::TextInput).click();
        h.run();
        type_in(&mut h, "x");
        click_on(&mut h, "Save");
        assert_eq!(told(&sent), [json!(["change", "a", ""])], "nothing instead of the text, and no save");
        seen(&h, "Invalid value (MM/DD/YYYY)");
        patch(&mut h, "b", json!(1));
        h.run();
        assert!(h.state().text[&1].contains('x'), "another value does not matter");
        patch(&mut h, "a", json!(""));
        h.run();
        assert_eq!(h.state().text[&1], "", "Reset empties the field though the state held nothing");
        assert!(h.query_by_label("Invalid value (MM/DD/YYYY)").or_else(|| h.query_by_value("Invalid value (MM/DD/YYYY)")).is_none());
    }

    /// R14.56: a refused text is told once, also when the field was empty, and never the text itself.
    #[test]
    fn refused_text_is_told_once() {
        let (mut h, sent) = shown(
            json!([{"type": "input", "id": "a", "label": "Due", "value": "{a}", "kind": "date", "on_change": "a"},
                {"type": "button", "text": "Save", "on_click": "save", "validate": true}]),
            json!({"a": ""}),
        );
        let enter = |h: &mut Harness<'static, Rt>, text: &str| {
            h.get_by_role(egui::Role::TextInput).click();
            h.run();
            type_in(h, text);
            click_on(h, "Save");
        };
        let nope = json!(["a", {"value": "", "invalid": true}]);
        enter(&mut h, "x");
        assert_eq!(told(&sent), [nope.clone()]);
        click_on(&mut h, "Save");
        assert!(told(&sent).is_empty(), "the same text again");
        enter(&mut h, "y");
        assert_eq!(told(&sent), [nope.clone()], "another one");
        patch(&mut h, "a", json!("2026-12-26"));
        click_on(&mut h, "Save");
        assert_eq!(told(&sent), [json!(["save", null])], "the application has set a value");
        patch(&mut h, "a", json!(""));
        enter(&mut h, "x");
        assert_eq!(told(&sent), [nope]);
        h.get_by_role(egui::Role::TextInput).click();
        h.run();
        press(&mut h, egui::Key::End);
        press(&mut h, egui::Key::Backspace);
        click_on(&mut h, "Save");
        assert_eq!(told(&sent), [json!(["a", {"value": ""}]), json!(["save", null])], "deleted");
    }

    /// R14.57
    #[test]
    fn inputs_take_the_width_that_grow_gives_them() {
        let field = |more: J| {
            let mut el = json!({"type": "input", "label": "f", "value": "{v}"});
            el.as_object_mut().unwrap().extend(more.as_object().unwrap().clone());
            el
        };
        let width = |el: J| {
            let (h, _sent) = shown(json!([el]), json!({"v": "x"}));
            let found = h.query_by_role(egui::Role::TextInput).or_else(|| h.query_by_role(egui::Role::MultilineTextInput));
            found.unwrap().rect().width()
        };
        let lines = field(json!({"kind": "multiline"}));
        assert!(width(field(json!({}))) < 300.0, "one line without grow: as before");
        assert!(width(lines.clone()) > 800.0, "several lines fill a column");
        let row = |el: J| json!({"type": "row", "children": [el, {"type": "button", "text": "Go"}]});
        assert!(width(row(field(json!({})))) < 300.0);
        assert!(width(row(field(json!({"grow": 1})))) > 700.0);
        assert!(width(row(field(json!({"grow": 1, "kind": "date"})))) > 650.0, "less the button of the calendar");
        assert!(width(row(field(json!({"grow": 1, "kind": "multiline"})))) > 700.0);
        assert!(width(row(lines.clone())) < 300.0);
        // a column that does not grow takes no more than its content, so that the button stays in the window
        assert!(width(row(json!({"type": "column", "children": [lines.clone()]}))) < 300.0);
        assert!(width(row(json!({"type": "column", "grow": 1, "children": [lines]}))) > 700.0);
    }

    /// R14.20: saved files carry the local date; without a time zone jiff counts the days in UTC.
    #[test]
    fn local_time_zone_is_known() {
        jiff::tz::TimeZone::try_system().expect("system time zone");
    }

    /// R14.10: what the application changes while the mouse button is down shows after the click.
    #[test]
    fn click_arrives_though_the_window_changes_while_the_button_is_down() {
        let (mut h, sent) = shown(
            json!([{"type": "text", "text": "more", "style": "heading", "visible": "{more}"},
                {"type": "checkbox", "label": "Done", "value": "{done}"}]),
            json!({"more": false, "done": false}),
        );
        let (app, rx) = channel();
        h.state_mut().rx = rx;
        let at = seen(&h, "Done").rect().center();
        h.hover_at(at);
        h.drag_at(at);
        h.step();
        // `done` is older than the click and must not undo it
        let ops = json!([{"path": "more", "value": true}, {"path": "done", "value": false}]);
        app.send(Some(json!({"type": "patch", "ops": ops}).to_string())).unwrap();
        h.step(); // only one: egui takes a press of 0.8 s for no click
        assert!(h.query_by_value("more").or_else(|| h.query_by_label("more")).is_none(), "waits for the release");
        h.drop_at(at);
        h.run();
        assert_eq!(told(&sent), [json!(["change", "done", true])]);
        seen(&h, "more");
        assert_eq!(h.state().state["done"], true);
    }

    /// R14.11: without `height` a dialog is as high as its content, `grow` or not.
    #[test]
    fn growing_table_in_a_dialog_without_height() {
        let (mut table, state) = parts();
        table["grow"] = json!(1);
        for content in [
            table.clone(),
            json!({"type": "column", "grow": 1, "children": [table.clone()]}),
            json!({"type": "tabs", "grow": 1, "children": [{"type": "tab", "title": "T", "children": [table.clone()]}]}),
            json!({"type": "split", "grow": 1, "children": [table.clone(), {"type": "text", "text": "x"}]}),
        ] {
            let (mut h, sent) = shown(
                json!([{"type": "dialog", "title": "Parts", "open": "{open}", "width": 800, "children": [content.clone(), {"type": "button", "text": "After", "on_click": "after"}]}]),
                state.clone(),
            );
            let space = seen(&h, "After").rect().top() - seen(&h, "Bolt").rect().bottom();
            assert!((100.0..300.0).contains(&space), "{space} px below the first row: {content}");
            click_on(&mut h, "After");
            assert_eq!(told(&sent), [json!(["after", null])]);
        }
    }

    /// R14.12, R14.13: a filter opens the tree only while it is there; the CSV file has all rows that pass, sorted.
    #[test]
    fn filter_opens_the_tree_and_the_csv_file_follows_it() {
        let table = json!({"type": "table", "id": "devices", "rows": "{rows}", "tree": true, "filter": "{find}", "selected": "{sel}", "on_select": "picked",
            "columns": [{"key": "name", "title": "Name"}, {"key": "note", "title": "Note", "visible": false}, {"key": "no", "title": "No"}]});
        let rows = json!([
            {"id": 1, "name": "office", "no": 10, "children": [{"id": 2, "name": "zebra", "no": 11}, {"id": 3, "name": "printer", "no": 12, "note": "zeb"}]},
            {"id": 4, "name": "attic", "no": 13}]);
        let (mut h, sent) = shown(json!([table]), json!({"find": "", "sel": null, "rows": rows}));
        let there = |h: &Harness<'static, Rt>, text: &str| h.query_by_label(text).or_else(|| h.query_by_value(text)).is_some();
        assert!(there(&h, "attic") && !there(&h, "zebra"));
        patch(&mut h, "find", json!("ZEB"));
        // "printer" has it only in a hidden column
        assert!(there(&h, "office") && there(&h, "zebra") && !there(&h, "printer") && !there(&h, "attic"));
        click_on(&mut h, "▾");
        assert!(there(&h, "zebra"), "no row closes while filtering");
        told(&sent);
        click_on(&mut h, "zebra");
        assert_eq!(told(&sent), [json!(["change", "sel", 2]), json!(["picked", {"row_key": 2}])]);

        let nodes = h.state().nodes.clone();
        let n = nodes.iter().position(|b| b.el["type"] == "table").unwrap();
        h.state_mut().set_sort(n, Some(("name".to_string(), false)));
        assert_eq!(h.state().csv("devices", &nodes).unwrap(), "\u{feff}Name;No\r\noffice;10\r\nzebra;11\r\n");
        patch(&mut h, "find", json!(""));
        assert!(there(&h, "office") && !there(&h, "zebra"), "closed as before");
        assert_eq!(h.state().state["sel"], 2);
        assert_eq!(h.state().csv("devices", &nodes).unwrap(), "\u{feff}Name;No\r\nattic;13\r\noffice;10\r\nprinter;12\r\nzebra;11\r\n");
        assert!(h.state().csv("nothing", &nodes).is_none());
        patch(&mut h, "find", json!("zeb"));
        assert_eq!(h.state().shown_keys("devices", &nodes), [1, 2]);
        assert!(h.state().shown_keys("nothing", &nodes).is_empty());
    }

    /// R14.39: the rows are kept from frame to frame and worked out again after everything that changes them.
    #[test]
    fn rows_are_kept_until_something_changes() {
        let table = json!({"type": "table", "id": "devices", "rows": "{rows}", "tree": true, "filter": "{find}", "columns": [
            {"key": "name", "title": "Name", "sortable": true}, {"key": "note", "title": "Note", "visible": "{notes}"}]});
        let rows = json!([
            {"id": 1, "name": "office", "children": [{"id": 2, "name": "zebra"}, {"id": 3, "name": "printer", "note": "zeb"}]},
            {"id": 4, "name": "attic"}]);
        let children = json!([{"type": "input", "id": "find", "label": "Find", "value": "{find}"}, table]);
        let (mut h, _sent) = shown(children.clone(), json!({"find": "", "notes": false, "rows": rows}));
        let names = |h: &Harness<'static, Rt>| -> Vec<String> { table_rows(h).iter().map(|d| d["name"].as_str().unwrap().to_string()).collect() };
        assert_eq!(names(&h), ["office", "attic"]);
        let before = table_rows(&h);
        h.step();
        assert!(Rc::ptr_eq(&before, &table_rows(&h)), "worked out again though nothing changed");

        click_on(&mut h, "▸");
        assert_eq!(names(&h), ["office", "zebra", "printer", "attic"]);
        click_on(&mut h, "Name");
        assert_eq!(names(&h), ["attic", "office", "printer", "zebra"]);
        patch(&mut h, "rows.0.name", json!("zoo"));
        assert_eq!(names(&h), ["attic", "zoo", "printer", "zebra"]);
        patch(&mut h, "find", json!("zeb"));
        assert_eq!(names(&h), ["zoo", "zebra"]);
        patch(&mut h, "notes", json!(true)); // the filter looks into visible columns only
        assert_eq!(names(&h), ["zoo", "printer", "zebra"]);
        patch(&mut h, "find", json!(""));
        click_on(&mut h, "▾");
        assert_eq!(names(&h), ["attic", "zoo"]);
        // typed in the window, not sent by the application
        h.get_by_role(egui::Role::TextInput).click();
        h.run();
        type_in(&mut h, "att");
        press(&mut h, egui::Key::Enter); // the field hands over its text when it is left
        assert_eq!(names(&h), ["attic"]);
        let init = json!({"type": "init", "protocol": 1, "mode": "light", "lang": "en", "i18n": {}, "theme": h.state().theme.clone(),
            "template": {"uikit": 1, "root": {"type": "window", "title": "t", "children": children}},
            "state": {"find": "", "notes": false, "rows": [{"id": 9, "name": "new"}]}});
        h.state_mut().on_message(&init.to_string());
        assert_eq!(names(&h), ["new"]);
        patch(&mut h, "rows", json!([]));
        assert!(names(&h).is_empty());
    }

    /// How long a frame takes with kept rows and with rows worked out in every frame (R14.39):
    /// cargo test --release frame_time -- --ignored --nocapture
    #[test]
    #[ignore = "a measurement, not a check"]
    fn frame_time_of_large_tables() {
        for count in [1_000, 5_000, 20_000] {
            let rows: Vec<J> = (0..count)
                .map(|i| json!({"id": i, "name": format!("device {}", (i * 7919) % count), "place": format!("room {}", i % 90), "no": i, "note": "in use"}))
                .collect();
            let table = json!({"type": "table", "id": "t", "rows": "{rows}", "columns": [
                {"key": "name", "title": "Name", "sortable": true}, {"key": "place", "title": "Place"}, {"key": "no", "title": "No"}, {"key": "note", "title": "Note"}]});
            let (mut h, _sent) = shown(json!([table]), json!({"rows": rows}));
            click_on(&mut h, "Name");
            let mut time = |keep: bool| {
                let start = Instant::now();
                for _ in 0..20 {
                    if !keep {
                        h.state_mut().listing.get_mut().clear();
                    }
                    h.step();
                }
                start.elapsed().as_secs_f64() * 1000.0 / 20.0
            };
            let (kept, anew) = (time(true), time(false));
            println!("{count:>6} rows: {kept:.2} ms per frame with kept rows, {anew:.2} ms when worked out each time");
        }
    }

    /// Every word of a JSON value, keys too.
    fn words(value: &J, out: &mut HashSet<String>) {
        match value {
            J::String(s) => {
                out.insert(s.clone());
            }
            J::Array(a) => a.iter().for_each(|v| words(v, out)),
            J::Object(o) => {
                for (k, v) in o {
                    out.insert(k.clone());
                    words(v, out);
                }
            }
            _ => {}
        }
    }

    /// R14.17: "geheim" and 987654321 stand for everything that belongs to the application.
    #[test]
    fn diagnostics_contain_nothing_of_the_application() {
        let (mut h, sent) = shown(
            json!([
                {"type": "button", "id": "geheim_diag", "text": "geheim diag", "diagnostics": true},
                {"type": "text", "text": "{geheim.x}"},
                {"type": "input", "id": "geheim_in", "label": "geheim label", "value": "{geheim.in}", "on_change": "geheim_change"},
                {"type": "button", "id": "geheim_go", "text": "geheim go", "on_click": "geheim_go"},
                {"type": "table", "id": "geheim_t", "rows": "{geheim.rows}", "on_select": "geheim_select", "columns": [
                    {"key": "geheim_key", "title": "geheim title"}, {"key": "id", "title": "geheim id"}]}]),
            json!({"geheim": {"x": "geheim one", "in": "", "rows": [{"id": 987654321, "geheim_key": "geheim cell"}, {"id": "geheim", "geheim_key": "b"}]}}),
        );
        let file = |h: &Harness<'static, Rt>| h.state().diagnostics(&h.state().nodes);
        let bar = |h: &Harness<'static, Rt>| h.query_by_label("Stop and save").is_some();
        assert!(file(&h).is_none() && !bar(&h));
        click_on(&mut h, "geheim diag");
        assert!(bar(&h));

        h.get_by_role(egui::Role::TextInput).click();
        h.run();
        type_in(&mut h, "geheim987654321");
        click_on(&mut h, "geheim go"); // takes over the typed text first
        for msg in [
            json!({"type": "patch", "ops": [{"path": "geheim.x", "value": "geheim 987654321"}]}),
            json!({"type": "geheim", "geheim": "geheim"}),
            json!({"type": "error", "code": "geheim", "message": "geheim"}),
        ] {
            h.state_mut().on_message(&msg.to_string());
            h.run();
        }
        click_on(&mut h, "geheim cell");
        assert!(told(&sent).contains(&json!(["change", "geheim.in", "geheim987654321"])));

        let text = file(&h).unwrap();
        assert!(!text.contains("geheim") && !text.contains("987654321"), "{text}");
        let doc: J = serde_json::from_str(&text).unwrap();
        let mut found = HashSet::new();
        words(&doc, &mut found);
        let known = "uikit renderer os window build longest_frame_ms tables inputs entries init built shown elements table rows \
            columns input type longest_ms t kind element no drawn_ms answer_ms kb ms code native Linux Windows macOS \
            action message button patch error other";
        for word in found {
            assert!(word == env!("CARGO_PKG_VERSION") || known.split_whitespace().any(|w| w == word), "{word} in {text}");
        }
        // and it is of use
        assert_eq!(doc["build"]["elements"], 6);
        assert_eq!(doc["window"], json!([900, 600]));
        assert_eq!(doc["tables"], json!([{"table": 5, "rows": 2, "columns": 2}]));
        assert_eq!((&doc["inputs"][0]["input"], &doc["inputs"][0]["type"]), (&json!(3), &json!("input")));
        let entries = doc["entries"].as_array().unwrap();
        let short: Vec<J> = entries.iter().map(|e| json!([e["kind"], e["element"], e["no"], e["type"]])).collect();
        assert_eq!(short, [
            json!(["action", "button", 4, null]),
            json!(["message", null, null, "patch"]),
            json!(["message", null, null, "other"]),
            json!(["message", null, null, "error"]),
            json!(["action", "table", 5, null]),
        ]);
        assert!(entries.iter().all(|e| e["drawn_ms"].is_number()), "{text}");
        assert!(entries[0]["answer_ms"].is_number());

        click_on(&mut h, "Discard");
        assert!(file(&h).is_none() && !bar(&h));
    }

    /// R14.17: what belongs to typing is not listed, only the longest reaction.
    #[test]
    fn diagnostics_do_not_tell_how_somebody_types() {
        let diag = diagnostics::Recorder::new();
        let patch = json!({"type": "patch", "ops": []});
        diag.start();
        for _ in 0..5 {
            diag.used("input", &json!(3), true);
            diag.handled(diag.arrived(&patch, 100));
            diag.drawn(Instant::now(), [1.0, 1.0]);
        }
        let doc: J = serde_json::from_str(&diag.file(&[]).unwrap()).unwrap();
        assert_eq!(doc["entries"], json!([]));
        assert_eq!(doc["inputs"].as_array().unwrap().len(), 1);
        diag.used("button", &json!(4), false);
        diag.handled(diag.arrived(&patch, 100));
        let doc: J = serde_json::from_str(&diag.file(&[]).unwrap()).unwrap();
        assert_eq!(doc["entries"].as_array().unwrap().len(), 2);
    }

    #[test]
    fn click_on_the_text_of_a_row_selects_it() {
        let (table, state) = parts();
        let (mut h, sent) = shown(json!([table]), state);
        click_on(&mut h, "hello");
        assert_eq!(told(&sent), [json!(["picked", {"row_key": 1}])]);
    }

    #[test]
    fn text_cell_is_taken_over_by_enter_tab_and_leaving() {
        let (table, state) = parts();
        let (mut h, sent) = shown(json!([table]), state);
        click_on(&mut h, "Bolt");
        assert_eq!((told(&sent), open_column(&h)), (vec![json!(["picked", {"row_key": 1}])], Some("name".into())));
        type_in(&mut h, "Nut"); // the old text was selected
        press(&mut h, egui::Key::Enter);
        assert_eq!((told(&sent), open_column(&h)), (vec![edited("name", json!("Nut"))], None));
        // the application has not changed the row, so the old text is there again
        click_on(&mut h, "Bolt");
        type_in(&mut h, "Nail");
        press(&mut h, egui::Key::Tab);
        assert_eq!((told(&sent), open_column(&h)), (vec![edited("name", json!("Nail"))], Some("unit".into())));
        press(&mut h, egui::Key::Tab); // unchanged, and the last text column
        assert_eq!((told(&sent), open_column(&h)), (vec![], None));
        click_on(&mut h, "pcs");
        type_in(&mut h, "kg");
        click_on(&mut h, "hello");
        assert_eq!((told(&sent), open_column(&h)), (vec![edited("unit", json!("kg"))], None));
    }

    /// R14.54: the cell speaks the region, the application gets the neutral value.
    #[test]
    fn cell_with_a_format_takes_the_form_of_the_region() {
        let table = json!({"type": "table", "id": "parts", "rows": "{rows}", "on_edit": "edited", "columns": [
            {"key": "due", "title": "Due", "edit": "text", "format": "date"},
            {"key": "price", "title": "Price", "edit": "text", "format": "number:2"},
            {"key": "note", "title": "Note"}]});
        let (mut h, sent) = shown(json!([table]), json!({"rows": [{"id": 1, "due": "2026-12-26", "price": 1234.5, "note": "hello"}]}));
        h.state_mut().region = rules::region("de-DE");
        h.step();
        h.run();
        let text = |h: &Harness<'static, Rt>| h.state().editing.as_ref().map(|e| e.text.clone());
        click_on(&mut h, "26.12.2026");
        type_in(&mut h, "1.2.27"); // the old text was selected
        press(&mut h, egui::Key::Tab);
        assert_eq!((told(&sent), text(&h)), (vec![edited("due", json!("2027-02-01"))], Some("1234,5".into())));
        type_in(&mut h, "1.234,50"); // the same number
        press(&mut h, egui::Key::Enter);
        assert_eq!((told(&sent), text(&h)), (vec![], None));
        click_on(&mut h, "1.234,50");
        press(&mut h, egui::Key::Backspace);
        press(&mut h, egui::Key::Enter);
        assert_eq!(told(&sent), [edited("price", J::Null)]);

        click_on(&mut h, "26.12.2026");
        type_in(&mut h, "x");
        for key in [egui::Key::Enter, egui::Key::Tab] {
            press(&mut h, key);
            assert_eq!((told(&sent), text(&h)), (vec![], Some("x".into())), "it stays open for correcting");
            assert_eq!(h.state().editing.as_ref().unwrap().wrong, "Invalid value (DD.MM.YYYY)");
        }
        type_in(&mut h, "y");
        assert_eq!(h.state().editing.as_ref().unwrap().wrong, "");
        press(&mut h, egui::Key::Escape);
        assert!(text(&h).is_none() && h.state().toast.is_none());
        click_on(&mut h, "1.234,50");
        type_in(&mut h, "0.125");
        click_on(&mut h, "hello");
        assert_eq!((told(&sent), text(&h)), (vec![], None));
        assert_eq!(h.state().toast.as_ref().unwrap().0, "Input not taken over: Price (1234,5)");
        seen(&h, "1.234,50");
    }

    #[test]
    fn text_of_a_cell_whose_row_is_gone_is_dropped() {
        let (table, state) = parts();
        let (mut h, sent) = shown(json!([table]), state);
        click_on(&mut h, "Bolt");
        type_in(&mut h, "Nut");
        told(&sent);
        patch(&mut h, "rows", json!([]));
        assert_eq!((told(&sent), open_column(&h)), (vec![], None));
    }

    #[test]
    fn escape_drops_the_cell_and_only_then_closes_the_dialog() {
        let (table, state) = parts();
        let (mut h, sent) = shown(json!([{"type": "dialog", "title": "Parts", "open": "{open}", "width": 800, "children": [table]}]), state);
        click_on(&mut h, "Bolt");
        type_in(&mut h, "Nut");
        told(&sent);
        press(&mut h, egui::Key::Escape);
        assert_eq!((told(&sent), open_column(&h)), (vec![], None));
        press(&mut h, egui::Key::Escape);
        assert_eq!(told(&sent), [json!(["change", "open", false])]);
    }

    #[test]
    fn checkbox_and_button_cells_send_their_event_and_select_nothing() {
        let (table, state) = parts();
        let (mut h, sent) = shown(json!([table]), state);
        // twice the same: the application has not changed the row
        for _ in 0..2 {
            h.get_by_role(egui::Role::CheckBox).click();
            h.run();
            assert_eq!(told(&sent), [edited("ok", json!(true))]);
        }
        click_on(&mut h, "No: A7");
        assert_eq!(told(&sent), [json!(["open", {"row_key": 1, "key": "no"}])]);
    }

    fn drag(h: &mut Harness<'static, Rt>, from: egui::Pos2, by: f32) {
        h.hover_at(from);
        h.run();
        h.drag_at(from);
        h.run();
        h.hover_at(from + egui::vec2(by, 0.0));
        h.run();
        h.drop_at(from + egui::vec2(by, 0.0));
        h.run();
    }

    /// R14.15: a dragged column and a sort are kept in `view`, shown again and follow the application.
    #[test]
    fn view_of_a_table_is_kept_shown_and_follows() {
        let table = json!({"type": "table", "id": "t", "rows": "{rows}", "on_sort": "sort", "view": "{me.t}", "columns": [
            {"key": "a", "title": "A", "width": 150, "sortable": true},
            {"key": "b", "title": "B", "width": 100},
            {"key": "c", "title": "C"}]});
        let rows = json!([{"id": 1, "a": "x", "b": "bb", "c": "cc"}, {"id": 2, "a": "y", "b": "b2", "c": "c2"}]);
        // sizes that do not fit are ignored
        let odd = json!({"widths": {"a": 5, "b": "9", "gone": 50}, "sort": {"key": "b", "dir": "asc"}});
        let (mut h, sent) = shown(json!([table.clone()]), json!({"rows": rows.clone(), "me": {"t": odd}}));
        assert!(told(&sent).is_empty());
        let left = |h: &Harness<'static, Rt>, text: &str| seen(h, text).rect().left();
        let b = left(&h, "bb");
        let c = left(&h, "cc");
        // the line between A and B is just left of B's text; egui takes it from 5 px around
        let at = egui::pos2(b - 4.0, seen(&h, "bb").rect().center().y);
        drag(&mut h, at, 60.0);
        let kept = told(&sent);
        assert_eq!((kept.len(), &kept[0][1]), (1, &json!("me.t")), "{kept:?}");
        let width = kept[0][2]["widths"]["a"].as_f64().unwrap();
        assert!((width - 210.0).abs() <= 6.0, "{width}");
        assert!((f64::from(left(&h, "bb") - b) - (width - 150.0)).abs() <= 1.5);
        assert!(kept[0][2]["widths"].get("b").is_none() && kept[0][2]["widths"].get("gone").is_none());
        assert!(left(&h, "cc") > c);

        h.state_mut().state["me"] = json!({"t": {"widths": {"a": 210}}});
        h.run();
        click_on(&mut h, "A");
        let sort = json!({"key": "a", "dir": "asc"});
        assert_eq!(told(&sent), [json!(["change", "me.t", {"widths": {"a": 210}, "sort": sort}]), json!(["sort", sort])]);

        // a new window: as left, and the application is asked once to sort its rows
        let state = json!({"rows": rows, "me": {"t": {"widths": {"a": 210, "c": 90}, "sort": sort}}});
        let (mut h, sent) = shown(json!([table]), state);
        assert_eq!(told(&sent), [json!(["sort", sort])]);
        assert!((left(&h, "bb") - b - 60.0).abs() <= 1.5);
        // reset by the application: as in the template, without an event
        let (app, rx) = channel();
        h.state_mut().rx = rx;
        app.send(Some(json!({"type": "patch", "ops": [{"path": "me.t", "value": {}}]}).to_string())).unwrap();
        h.step();
        h.run();
        assert!((left(&h, "bb") - b).abs() <= 1.5 && h.state().sort.is_empty());
        assert!(told(&sent).is_empty());
    }

    #[test]
    fn view_of_a_paged_table_asks_sorted_from_the_start() {
        let table = json!({"type": "table", "id": "log", "paged": true, "view": "{me.t}", "columns": [{"key": "a", "title": "A", "sortable": true}]});
        let sort = json!({"key": "a", "dir": "desc"});
        let (mut h, sent) = shown(json!([table]), json!({"me": {"t": {"sort": sort}}}));
        let asked = |sent: &Receiver<String>| -> Vec<J> { sent.try_iter().map(|m| serde_json::from_str::<J>(&m).unwrap()).collect() };
        let first = asked(&sent);
        assert_eq!((first.len(), &first[0]["type"], &first[0]["sort"]), (1, &json!("rows_request"), &sort), "{first:?}");
        h.state_mut().on_message(&json!({"type": "patch", "ops": [{"path": "me", "value": {}}]}).to_string());
        let again = asked(&sent);
        assert_eq!((again.len(), again[0].get("sort")), (1, None));
    }

    #[test]
    fn view_of_a_split_keeps_the_dragged_ratio() {
        let split = json!({"type": "split", "view": "{me.s}", "ratio": 0.5, "children": [{"type": "text", "text": "one"}, {"type": "text", "text": "two"}]});
        let (mut h, sent) = shown(json!([split]), json!({"me": {"s": {"ratio": 0.3}}}));
        let two = seen(&h, "two").rect();
        let pad = h.state().space("s");
        drag(&mut h, egui::pos2(two.left() - pad - DIVIDER / 2.0, two.center().y), 90.0);
        let kept = told(&sent);
        assert_eq!((kept.len(), &kept[0][1]), (1, &json!("me.s")), "{kept:?}");
        let ratio = kept[0][2]["ratio"].as_f64().unwrap();
        assert!((0.38..0.43).contains(&ratio), "{ratio}");
        assert!((seen(&h, "two").rect().left() - two.left() - 90.0).abs() <= 3.0);
        // not between 0.1 and 0.9: as in the template
        h.state_mut().state["me"]["s"] = json!({"ratio": 7});
        h.run();
        assert!(seen(&h, "two").rect().left() > two.left() + 120.0);
        assert!(told(&sent).is_empty());
    }

    /// R14.26: a table is one Tab stop with a name; its keys select, activate, edit and open the menu.
    #[test]
    fn table_works_with_the_keyboard() {
        use egui::Key;
        let (mut table, mut state) = parts();
        table["label"] = json!("Stock");
        table["on_activate"] = json!("opened");
        table["context_menu"] = json!([{"text": "Copy", "on_click": "copy"}, {"text": "Remove", "on_click": "remove"}]);
        state["rows"].as_array_mut().unwrap().push(json!({"id": 2, "name": "Screw", "ok": true, "unit": "box", "no": "B2", "note": "long"}));
        let (mut h, sent) = shown(json!([table]), state);
        let picked = |k: i32| json!(["picked", {"row_key": k}]);
        press(&mut h, Key::Tab);
        assert!(h.get_by_label("Stock").is_focused());
        press(&mut h, Key::ArrowDown);
        assert_eq!((told(&sent), h.state().said.as_str()), (vec![picked(1)], "Bolt, pcs, A7, hello"));
        press(&mut h, Key::ArrowDown);
        assert_eq!((told(&sent), h.state().said.as_str()), (vec![picked(2)], "Screw, Checked, box, B2, long"));
        press(&mut h, Key::ArrowDown); // the last row
        assert!(told(&sent).is_empty());
        press(&mut h, Key::Enter);
        assert_eq!(told(&sent), [json!(["opened", {"row_key": 2}])]);

        // the menu: by both keys, round with the arrows, Escape goes back to the table
        press(&mut h, Key::Menu);
        assert!(h.get_by_label("Copy").is_focused());
        press(&mut h, Key::Escape);
        assert!(h.query_by_label("Copy").is_none() && h.get_by_label("Stock").is_focused());
        h.key_press_modifiers(egui::Modifiers::SHIFT, Key::F10);
        h.run();
        press(&mut h, Key::ArrowUp);
        assert!(h.get_by_label("Remove").is_focused());
        press(&mut h, Key::Enter);
        assert_eq!(told(&sent), [json!(["remove", {"row_key": 2}])]);
        assert!(h.query_by_label("Copy").is_none() && h.get_by_label("Stock").is_focused());

        press(&mut h, Key::F2);
        assert_eq!(open_column(&h), Some("name".into()));
        press(&mut h, Key::Escape);
        assert!(open_column(&h).is_none() && h.get_by_label("Stock").is_focused());
        press(&mut h, Key::ArrowUp);
        assert_eq!(told(&sent), [picked(1)]);
    }

    /// R14.27: rows with room for more lines wrap their texts and buttons, and cut what is longer.
    #[test]
    fn lines_give_every_row_room_and_cut_the_rest() {
        let long = "a word and ".repeat(200);
        let data = json!({"name": "one\ntwo\nthree\nfour", "long": long, "go": long, "short": "x"});
        let sizes = |lines: usize| {
            let data = data.clone();
            let mut h = Harness::builder().with_size(egui::vec2(600.0, 200.0)).allow_missing_glyphs().build_ui(move |ui| {
                ui.style_mut().interaction.selectable_labels = false;
                ui.horizontal(|ui| {
                    for (key, align, on_click) in [("name", "start", J::Null), ("long", "end", J::Null), ("go", "center", json!("go")), ("short", "center", J::Null)] {
                        ui.allocate_ui(egui::vec2(120.0, 90.0), |ui| {
                            ui.set_max_width(120.0);
                            cell(ui, &json!({"key": key, "align": align, "on_click": on_click}), "T", &data, &J::Null, lines, rules::region(""), None);
                        });
                    }
                });
            });
            h.run();
            let tall = |label: &str| h.get_by_label(label).rect().height();
            [tall("one\ntwo\nthree\nfour"), tall(&long), tall(&format!("T: {long}")), tall("x")]
        };
        let [name, long, button, short] = sizes(3);
        assert!(name > 2.5 * short && name < 3.5 * short, "{name} {short}");
        assert!(long > 2.5 * short && long < 3.5 * short, "{long} {short}");
        assert!(button > 2.5 * short && button < 90.0, "{button} {short}");
        let [_, long, ..] = sizes(1);
        assert!(long < 1.5 * short, "{long} {short}");
    }

    /// R14.26: right opens a tree row, left closes it.
    #[test]
    fn tree_opens_and_closes_with_the_arrow_keys() {
        use egui::Key;
        let table = json!({"type": "table", "id": "t", "rows": "{rows}", "tree": true, "columns": [{"key": "name", "title": "Name"}, {"key": "no", "title": "No"}]});
        let rows = json!([{"id": 1, "name": "office", "no": 10, "children": [{"id": 2, "name": "printer", "no": 11}]}]);
        let (mut h, _sent) = shown(json!([table]), json!({"rows": rows}));
        let opened = |h: &Harness<'static, Rt>| h.query_by_label("printer").or_else(|| h.query_by_value("printer")).is_some();
        press(&mut h, Key::Tab);
        press(&mut h, Key::ArrowDown);
        press(&mut h, Key::ArrowLeft); // closed already
        assert!(!opened(&h));
        press(&mut h, Key::ArrowRight);
        assert!(opened(&h) && h.state().said == "expanded");
        press(&mut h, Key::ArrowLeft);
        assert!(!opened(&h) && h.state().said == "collapsed");
    }

    /// R14.26: the keys get past the loaded rows of a paged table.
    #[test]
    fn keys_ask_for_the_missing_page() {
        let table = json!({"type": "table", "id": "log", "paged": true, "columns": [{"key": "a", "title": "A"}, {"key": "b", "title": "B"}]});
        let (mut h, sent) = shown(json!([table]), json!({}));
        let rows: Vec<J> = (0..PAGE).map(|i| json!({"id": i, "a": format!("a{i}"), "b": "x"})).collect();
        h.state_mut().on_message(&json!({"type": "rows", "id": "log", "offset": 0, "total": PAGE * 3, "rows": rows}).to_string());
        h.step();
        h.run();
        press(&mut h, egui::Key::Tab);
        h.state_mut().sel.insert(1, json!(PAGE - 1));
        sent.try_iter().for_each(drop);
        press(&mut h, egui::Key::ArrowDown);
        let asked: Vec<J> = sent.try_iter().map(|m| serde_json::from_str::<J>(&m).unwrap()).collect();
        assert!(h.state().paged[&1].asked.contains(&PAGE), "{asked:?}");
        assert!(rules::same(&h.state().sel[&1], &json!(PAGE - 1)), "stays until the page is there");
    }

    /// R14.26: the arrow keys move a focused divider, with Shift further, and `view` keeps it.
    #[test]
    fn divider_moves_with_the_arrow_keys() {
        let split = json!({"type": "split", "view": "{me.s}", "ratio": 0.5, "children": [{"type": "text", "text": "one"}, {"type": "text", "text": "two"}]});
        let (mut h, sent) = shown(json!([split]), json!({"me": {}}));
        press(&mut h, egui::Key::Tab);
        assert!(h.get_by_label("Resize").is_focused());
        h.run(); // from the second frame with the focus on the arrows are the divider's
        press(&mut h, egui::Key::ArrowRight);
        h.key_press_modifiers(egui::Modifiers::SHIFT, egui::Key::ArrowLeft);
        h.run();
        let kept: Vec<f64> = told(&sent).iter().map(|m| m[2]["ratio"].as_f64().unwrap()).collect();
        assert_eq!(kept, [0.51, 0.41]);
        press(&mut h, egui::Key::ArrowDown); // not its direction
        assert!(told(&sent).is_empty());
    }

    /// Drops each tab that holds an element this renderer cannot show, as catalog/app.py does.
    fn native_only(el: &mut J) {
        if el["type"] == "tabs" {
            if let Some(tabs) = el["children"].as_array_mut() {
                tabs.retain(|tab| unsupported(tab).is_empty());
            }
        }
        if let Some(kids) = el["children"].as_array_mut() {
            kids.iter_mut().for_each(native_only);
        }
    }

    /// The native catalog drawn without a window at the default window size: nothing on any tab may be
    /// wider than its space, or the right edge is cut off (as the date picker once did with the contacts).
    #[test]
    fn catalog_fits_the_window_on_every_tab() {
        let read = |s: &str| -> J { serde_json::from_str(s).unwrap() };
        let mut template = read(include_str!("../../catalog/catalog.ui.json"));
        native_only(&mut template["root"]);
        let init = json!({"protocol": 1, "template": template, "mode": "light", "lang": "en",
            "theme": read(include_str!("../../themes/default.theme.json")),
            "i18n": read(include_str!("../../catalog/i18n/en.json")),
            "state": read(include_str!("../../catalog/state.json"))});
        let (tx, _sent) = channel();
        let (_incoming, rx) = channel();
        let mut rt = Rt::new(tx, rx, Rc::new(std::cell::Cell::new(0)));
        rt.build(&init).unwrap();
        let ctx = egui::Context::default();
        ctx.set_fonts(fonts());
        rt.style(&ctx);
        let screen = egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1100.0, 750.0));
        let input = || egui::RawInput { screen_rect: Some(screen), ..Default::default() };
        let overflow = egui::Id::unique("overflow");
        let tabs = rt.nodes.iter().find(|n| n.el["type"] == "tabs").map_or(0, |n| n.kids.len());
        assert!(tabs >= 2, "the native catalog has the inputs and tables tabs");
        // each tab twice: the contacts on their first tab, then on their invoices table (R3.56)
        for i in 0..tabs * 2 {
            rt.state["ui"]["tab"] = json!(i % tabs);
            for c in rt.state["contacts"].as_array_mut().unwrap() {
                c["tab"] = json!(i / tabs);
            }
            // row and column sizes come from the frame before, so a few frames to settle
            for frame in 0..6 {
                if frame == 5 {
                    ctx.data_mut(|d| d.remove_temp::<f32>(overflow));
                }
                // no window takes the font textures, so they are dropped here
                ctx.run_ui(input(), |ui| rt.page(ui)).textures_delta.clear();
            }
            let wider = ctx.data(|d| d.get_temp::<f32>(overflow));
            assert_eq!(wider, None, "tab {} (contacts on tab {}): content wider than its space by this many points", i % tabs, i / tabs);
        }
    }
}
