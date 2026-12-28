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
use egui_kittest::{kittest::{NodeT, Queryable}, Harness, Node as Seen};

fn shown(children: J, state: J) -> (Harness<'static, Rt>, Receiver<String>) {
    shown_checked(children, state, true)
}

/// `named`: every widget must have a name for screen readers.
fn shown_checked(children: J, state: J, named: bool) -> (Harness<'static, Rt>, Receiver<String>) {
    let init = json!({"protocol": 1, "mode": "light", "lang": "en", "i18n": {},
        "theme": serde_json::from_str::<J>(include_str!("../../themes/default.theme.json")).unwrap(),
        "template": {"uikit": 1, "root": {"type": "window", "title": "t", "children": children}},
        "state": state});
    let (tx, sent) = channel();
    let (_incoming, rx) = channel();
    let mut rt = Rt::new(tx, rx, Rc::new(std::cell::Cell::new(0)));
    rt.build(&init).unwrap();
    // sizes settle over some frames; which signs the system's font has is not what is tested here
    let builder = Harness::builder().with_size(egui::vec2(900.0, 600.0)).with_max_steps(30).allow_missing_glyphs().with_accessibility_check(named);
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

/// R14.62: bold letters are wider, so a text that is only marked as bold would be found here.
#[test]
fn bold_text_has_its_own_font() {
    if !fonts().font_data.contains_key("bold") {
        return; // no bold file on this computer: the normal font stays
    }
    let width = |el: J| seen(&shown(json!([{"type": "row", "children": [el]}]), json!({})).0, "Wide words").rect().width();
    let normal = width(json!({"type": "richtext", "text": "Wide words"}));
    assert!(width(json!({"type": "richtext", "text": "**Wide words**"})) > normal + 2.0);
    let larger = width(json!({"type": "text", "style": "subheading", "text": "Wide words"}));
    assert!(larger > normal * 1.15 + 2.0, "more than its larger size: {larger} against {normal}");
}

/// R14.63: a card has the surface of the theme and its spacing around the content.
#[test]
fn card_is_a_surface_with_room_around_its_content() {
    let (h, _sent) = shown(json!([{"type": "column", "title": "Card", "children": [{"type": "text", "text": "inside"}]}]), json!({}));
    let surface = color(&h.state().theme["light"]["surface"]);
    let cards: Vec<egui::Rect> = h
        .output()
        .shapes
        .iter()
        .filter_map(|s| match &s.shape {
            egui::Shape::Rect(r) if r.fill == surface => Some(r.rect),
            _ => None,
        })
        .collect();
    assert_eq!(cards.len(), 1, "{cards:?}");
    let (title, inside) = (seen(&h, "Card").rect(), seen(&h, "inside").rect());
    assert!(cards[0].contains_rect(title) && cards[0].contains_rect(inside));
    let left = title.left() - cards[0].left();
    assert!((7.0..=10.0).contains(&left), "8 points and the border: {left}");
}

/// R14.64: the calendar button says what it is, in the language of the window, and opens the picker.
#[test]
fn calendar_button_has_a_name_and_opens_the_picker() {
    // egui gives the year, month and day lists in its picker no names
    let field = json!([{"type": "input", "label": "Due", "value": "{a}", "kind": "date"}]);
    let (mut h, _sent) = shown_checked(field, json!({"a": "2026-12-28"}), false);
    assert!(h.query_by_label("Cancel").is_none());
    click_on(&mut h, "Calendar");
    seen(&h, "Cancel");
    h.state_mut().lang = "de".into();
    h.step();
    h.run();
    seen(&h, "Kalender");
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

/// A table with a text cell, a select cell and one more text cell.
fn picks() -> (J, J) {
    let table = json!({"type": "table", "id": "parts", "rows": "{rows}", "filter": "{q}", "on_select": "picked", "on_edit": "edited", "columns": [
        {"key": "name", "title": "Name", "edit": "text", "error": "name_error"},
        {"key": "state", "title": "State", "edit": "select", "error": "state_error", "badges": {"new": "primary"},
            "options": [{"value": "new", "label": "Just in"}, {"value": "done", "label": "Finished"}, {"value": "", "label": "None"}]},
        {"key": "unit", "title": "Unit", "edit": "text"},
        {"key": "note", "title": "Note"}]});
    (table, json!({"q": "", "rows": [{"id": 1, "name": "Bolt", "state": "new", "unit": "pcs", "note": "hello"}]}))
}

fn open_list(h: &mut Harness<'static, Rt>) {
    h.get_by_role(egui::Role::ComboBox).click();
    h.run();
}

fn list_open(h: &Harness<'static, Rt>) -> bool {
    h.query_by_label("Finished").is_some()
}

/// R14.58
#[test]
fn select_cell_sends_the_value_of_the_choice() {
    let (table, state) = picks();
    let (mut h, sent) = shown(json!([table]), state);
    open_list(&mut h);
    assert!(list_open(&h));
    assert_eq!(told(&sent), [json!(["picked", {"row_key": 1}])]);
    click_on(&mut h, "Finished");
    assert!(!list_open(&h));
    assert_eq!(told(&sent), [edited("state", json!("done"))]);
    // Escape leaves it as it is
    open_list(&mut h);
    assert!(list_open(&h));
    press(&mut h, egui::Key::Escape);
    assert!(!list_open(&h) && told(&sent).is_empty());
    // a value that is no option is shown as it is
    patch(&mut h, "rows.0.state", json!("lost"));
    assert!(h.get_by_role(egui::Role::ComboBox).accesskit_node().value().unwrap().contains("lost"));
}

/// R14.58: the row may move meanwhile.
#[test]
fn list_of_a_select_cell_stays_open_when_rows_arrive() {
    let (table, state) = picks();
    let (mut h, sent) = shown(json!([table]), state);
    open_list(&mut h);
    told(&sent);
    patch(&mut h, "rows", json!([{"id": 2, "name": "Nut", "state": "", "unit": "", "note": ""}, {"id": 1, "name": "Bolt", "state": "new", "unit": "pcs", "note": "hello"}]));
    assert!(list_open(&h));
    click_on(&mut h, "Finished");
    assert_eq!(told(&sent), [edited("state", json!("done"))]);
    // and it closes when its row goes
    patch(&mut h, "rows", json!([{"id": 1, "name": "Bolt", "state": "new", "unit": "pcs", "note": "hello"}]));
    open_list(&mut h);
    assert!(list_open(&h));
    told(&sent);
    patch(&mut h, "rows", json!([]));
    assert!(!list_open(&h) && told(&sent).is_empty());
}

/// R14.58: F2 and Tab go through the editable cells, letters choose.
#[test]
fn select_cell_by_keyboard() {
    use egui::{Event, Key};
    let (table, state) = picks();
    let (mut h, sent) = shown(json!([table]), state);
    click_on(&mut h, "Bolt");
    told(&sent);
    press(&mut h, Key::Tab);
    assert_eq!(open_column(&h), None);
    assert!(h.get_by_role(egui::Role::ComboBox).is_focused());
    h.event(Event::Text("f".into()));
    h.run();
    assert_eq!(told(&sent), [edited("state", json!("done"))]);
    press(&mut h, Key::Tab);
    assert_eq!((told(&sent), open_column(&h)), (vec![], Some("unit".into())));
    press(&mut h, Key::Tab); // the last one: back to the table
    assert_eq!(open_column(&h), None);
    // reached in the usual order Tab goes on, else nobody gets out of the table
    press(&mut h, Key::Tab);
    assert!(h.get_by_role(egui::Role::ComboBox).is_focused());
    press(&mut h, Key::Tab);
    assert_eq!(open_column(&h), None);
    assert!(!h.get_by_role(egui::Role::ComboBox).is_focused());
}

/// R14.58
#[test]
fn filter_csv_and_reading_out_take_the_label() {
    let (table, state) = picks();
    let (mut h, _sent) = shown(json!([table]), state);
    let nodes = h.state().nodes.clone();
    assert_eq!(h.state().csv("parts", &nodes).unwrap(), "\u{feff}Name;State;Unit;Note\r\nBolt;Just in;pcs;hello\r\n");
    let el = &nodes.iter().find(|b| b.el["type"] == "table").unwrap().el;
    assert_eq!(h.state().spoken(el, &table_rows(&h)[0]), "Bolt, Just in, pcs, hello");
    for (query, count) in [("just", 1), ("new", 0)] {
        patch(&mut h, "q", json!(query));
        assert_eq!(table_rows(&h).len(), count, "{query}");
    }
}

/// R14.59
#[test]
fn refused_edit_shows_and_says_its_reason() {
    let (table, state) = picks();
    let (mut h, sent) = shown(json!([table]), state);
    click_on(&mut h, "Bolt");
    type_in(&mut h, "Nut");
    press(&mut h, egui::Key::Enter);
    told(&sent);
    patch(&mut h, "q", json!("")); // no answer yet
    assert!(h.state().asked.is_some());
    patch(&mut h, "rows.0.name_error", json!("taken"));
    assert_eq!(h.state().said, "Name: taken");
    // the sign in the cell, and what is read out right away
    assert_eq!(h.query_all_by_label("Name: taken").count(), 2);
    click_on(&mut h, "Bolt");
    assert_eq!(h.state().editing.as_ref().unwrap().wrong, "taken");
    press(&mut h, egui::Key::Escape);

    let nodes = h.state().nodes.clone();
    let el = &nodes.iter().find(|b| b.el["type"] == "table").unwrap().el;
    assert!(h.state().spoken(el, &table_rows(&h)[0]).ends_with("hello, taken"));
    // not in the file
    assert!(!h.state().csv("parts", &nodes).unwrap().contains("taken"));

    patch(&mut h, "rows.0.state_error", json!("too early"));
    seen(&h, "State: too early");
    let list = h.get_by_role(egui::Role::ComboBox);
    assert_eq!(list.accesskit_node().description().as_deref(), Some("too early"));
    patch(&mut h, "rows.0.state_error", json!(""));
    assert!(h.query_by_value("State: too early").is_none());
}

/// R14.60
#[test]
fn locked_cells_are_like_any_other() {
    use egui::{Key, Role};
    let row = |id: i64, lock: bool| json!({"id": id, "name": "Bolt", "state": "done", "ok": true, "note": "hello", "lock": lock, "why": if lock { "booked" } else { "" }});
    let table = json!({"type": "table", "id": "parts", "rows": "{rows}", "on_select": "picked", "on_edit": "edited", "on_activate": "go", "columns": [
        {"key": "name", "title": "Name", "edit": "text", "locked": "lock", "error": "why"},
        {"key": "state", "title": "State", "edit": "select", "locked": "lock", "options": [{"value": "done", "label": "Finished"}, {"value": "new", "label": "Just in"}]},
        {"key": "ok", "title": "Checked", "edit": "checkbox", "locked": "lock"},
        {"key": "note", "title": "Note", "edit": "text"}]});
    for text in ["Bolt", "Finished", ""] {
        let (mut h, sent) = shown(json!([table]), json!({"rows": [row(1, true)]}));
        assert!(h.query_by_role(Role::ComboBox).is_none());
        seen(&h, "Name: booked");
        // through the pointer: a disabled checkbox takes no click of its own
        let at = if text.is_empty() { h.get_by_role(Role::CheckBox) } else { seen(&h, text) }.rect().center();
        h.drag_at(at);
        h.run();
        h.drop_at(at);
        h.run();
        assert_eq!((told(&sent), open_column(&h)), (vec![json!(["picked", {"row_key": 1}])], None), "{text}");
        press(&mut h, Key::F2); // the first one that is not locked
        assert_eq!(open_column(&h), Some("note".into()));
    }

    // locked while somebody types: the text still goes, and Tab leaves the locked ones out
    let (mut h, sent) = shown(json!([table]), json!({"rows": [row(1, false)]}));
    click_on(&mut h, "Bolt");
    type_in(&mut h, "Nut");
    told(&sent);
    patch(&mut h, "rows.0.lock", json!(true));
    press(&mut h, Key::Tab);
    assert_eq!((told(&sent), open_column(&h)), (vec![edited("name", json!("Nut"))], Some("note".into())));

    // locked while its list is open: the list goes, the table has the focus
    let (mut h, sent) = shown(json!([table]), json!({"rows": [row(1, false)]}));
    open_list(&mut h);
    assert!(h.query_by_label("Just in").is_some());
    told(&sent);
    patch(&mut h, "rows.0.lock", json!(true));
    assert!(h.query_by_label("Just in").is_none() && h.state().picking.is_none());
    press(&mut h, Key::Enter);
    assert_eq!(told(&sent), [json!(["go", {"row_key": 1}])]);
}

/// R14.61: the text of a select cell lies where that of any other cell of its column lies.
#[test]
fn select_cell_follows_align_and_lines() {
    let long = "word ".repeat(60);
    let place = |align: &str, lines: i64| {
        let table = json!({"type": "table", "id": "t", "rows": "{rows}", "on_edit": "e", "lines": lines, "columns": [
            {"key": "a", "title": "A", "edit": "select", "align": align, "width": 300, "options": [{"value": 1, "label": "Label"}, {"value": 2, "label": long}]},
            {"key": "b", "title": "B"}]});
        let (h, _sent) = shown(json!([table]), json!({"rows": [{"id": 1, "a": 1}, {"id": 2, "a": 2}]}));
        let long = h.query_all_by_role(egui::Role::Label).filter(|l| l.accesskit_node().value().is_some_and(|v| v.starts_with("word"))).map(|l| l.rect().height()).fold(0.0, f32::max);
        // the list has the label as its value too
        let short = h.query_all_by_role(egui::Role::Label).find(|l| l.accesskit_node().value().as_deref() == Some("Label")).unwrap().rect();
        (short.left(), long)
    };
    let (start, one) = place("start", 1);
    let (center, _) = place("center", 1);
    let (end, three) = place("end", 3);
    assert!(start + 50.0 < center && center + 50.0 < end, "{start} {center} {end}");
    assert!(three > 2.0 * one, "{one} {three}");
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
                        cell(ui, &json!({"key": key, "align": align, "on_click": on_click}), "T", &data, &J::Null, lines, rules::region(""), None, None);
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
