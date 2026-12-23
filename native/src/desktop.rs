//! System messages of the Linux desktop (`notify` with `desktop`, R14.35): the notification service
//! over D-Bus. A thread of its own talks to it, so a slow service never holds up the window. What
//! the service does not take goes back and is shown inside the window.
use eframe::egui;
use serde_json::{json, Value as J};
use std::collections::HashMap;
use std::sync::mpsc::{channel, Sender};
use std::sync::{Arc, Mutex};
use std::time::Duration;
use zbus::blocking::{connection, Proxy};
use zbus::zvariant::Value;

const NAME: &str = "org.freedesktop.Notifications";
const PATH: &str = "/org/freedesktop/Notifications";

struct Bus {
    proxy: Proxy<'static>,
    /// The service reads the text as markup, so its signs must be escaped.
    markup: bool,
    /// Event of each message that can still be clicked, by the number the service gave it.
    waiting: Arc<Mutex<HashMap<u32, String>>>,
}

/// Starts the thread; it takes messages as `Rt::on_message` builds them. `clicks` gets a click as a
/// menu entry with `on_click`, and a message that could not be shown as it came.
pub fn start(clicks: Sender<(J, J)>, ctx: egui::Context) -> Sender<J> {
    let (tx, rx) = channel::<J>();
    std::thread::spawn(move || {
        let mut bus: Option<Bus> = None;
        for note in rx {
            // only the error, never the text of the message
            let failed = |e: zbus::Error| eprintln!("uikit-native: no system message, shown in the window: {e}");
            if bus.is_none() {
                bus = open(&clicks, &ctx).map_err(failed).ok();
            }
            let shown = bus.as_ref().is_some_and(|b| b.show(&note).map_err(failed).is_ok());
            if !shown {
                let _ = clicks.send((note, J::Null));
                ctx.request_repaint();
            }
        }
    });
    tx
}

fn open(clicks: &Sender<(J, J)>, ctx: &egui::Context) -> zbus::Result<Bus> {
    let session = connection::Builder::session()?.method_timeout(Duration::from_secs(5)).build()?;
    let proxy = Proxy::new(&session, NAME, PATH, NAME)?;
    let can: Vec<String> = proxy.call("GetCapabilities", &())?;
    if !can.iter().any(|c| c == "body") {
        return Err(zbus::Error::Failure("the notification service shows titles only".into()));
    }
    let waiting = Arc::new(Mutex::new(HashMap::<u32, String>::new()));
    let signals = proxy.receive_all_signals()?;
    let (events, clicks, ctx) = (waiting.clone(), clicks.clone(), ctx.clone());
    std::thread::spawn(move || {
        for message in signals {
            let header = message.header();
            let body = message.body();
            match header.member().map(|m| m.as_str()) {
                Some("ActionInvoked") => {
                    let Ok((id, _)) = body.deserialize::<(u32, String)>() else { continue };
                    // the service tells every program about every message: only our own count
                    let Some(event) = events.lock().unwrap().remove(&id) else { continue };
                    let _ = clicks.send((json!({"on_click": event}), J::Null));
                    ctx.request_repaint();
                }
                Some("NotificationClosed") => {
                    if let Ok((id, _)) = body.deserialize::<(u32, u32)>() {
                        events.lock().unwrap().remove(&id);
                    }
                }
                _ => {}
            }
        }
    });
    Ok(Bus { proxy, markup: can.iter().any(|c| c == "body-markup"), waiting })
}

impl Bus {
    fn show(&self, note: &J) -> zbus::Result<()> {
        let word = |key: &str| note[key].as_str().unwrap_or("");
        let title = if word("title").is_empty() { "uikit" } else { word("title") };
        let text = if self.markup { escape(word("text")) } else { word("text").to_string() };
        let (icon, urgency) = match word("level") {
            "error" => ("dialog-error", 2u8),
            "warning" => ("dialog-warning", 1),
            _ => ("dialog-information", 1),
        };
        // "default" is a click on the message itself
        let actions: Vec<&str> = if note["event"].is_string() { vec!["default", title] } else { Vec::new() };
        let hints = HashMap::from([("urgency", Value::from(urgency))]);
        // held until the number is known: the click could come first
        let mut waiting = self.waiting.lock().unwrap();
        let id: u32 = self.proxy.call("Notify", &(title, 0u32, icon, title, text.as_str(), actions, hints, expire(note)))?;
        if let Some(event) = note["event"].as_str() {
            waiting.insert(id, event.to_string());
        }
        Ok(())
    }
}

/// Milliseconds the message stays; 0: until it is closed, -1: as the service likes.
fn expire(note: &J) -> i32 {
    match note["timeout"].as_f64() {
        Some(seconds) => (seconds.max(0.0) * 1000.0) as i32,
        None if note["level"] == "error" => 0,
        None => -1,
    }
}

fn escape(text: &str) -> String {
    text.replace('&', "&amp;").replace('<', "&lt;").replace('>', "&gt;")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn text_is_no_markup_and_errors_stay() {
        assert_eq!(escape("<b>R&D</b>"), "&lt;b&gt;R&amp;D&lt;/b&gt;");
        assert_eq!(expire(&json!({"level": "error", "timeout": null})), 0);
        assert_eq!(expire(&json!({"level": "info", "timeout": null})), -1);
        assert_eq!(expire(&json!({"level": "error", "timeout": 2.5})), 2500);
        assert_eq!(expire(&json!({"level": "info", "timeout": -1})), 0);
    }
}
