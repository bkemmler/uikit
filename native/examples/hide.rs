//! Prototype for package D (R5.17, R3.47): can an eframe window hide and come back?
//! After 2 s the window hides, 3 s later a background thread brings it back (like
//! `app.window(visible=True)` arriving over the socket). Clicking ✕ hides it the same way
//! (like `on_close`). Escape quits. Results go to stderr.
//! Run: cargo run --example hide --manifest-path native/Cargo.toml
use eframe::egui;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};

struct Proto {
    start: Instant,
    hidden_at: Option<Instant>,
    show: Arc<AtomicBool>,
    logic_while_hidden: u32,
    rounds: u32,
    quit: bool,
}

impl Proto {
    fn hide(&mut self, ctx: &egui::Context) {
        ctx.send_viewport_cmd(egui::ViewportCommand::Visible(false));
        self.hidden_at = Some(Instant::now());
        self.rounds += 1;
        eprintln!("hide: round {}", self.rounds);
        let (show, ctx) = (self.show.clone(), ctx.clone());
        std::thread::spawn(move || {
            std::thread::sleep(Duration::from_secs(3));
            show.store(true, Ordering::SeqCst);
            ctx.request_repaint();
        });
    }
}

impl eframe::App for Proto {
    fn logic(&mut self, ctx: &egui::Context, _frame: &mut eframe::Frame) {
        if ctx.input(|i| i.viewport().close_requested()) && !self.quit {
            ctx.send_viewport_cmd(egui::ViewportCommand::CancelClose);
            eprintln!("close requested: cancelled, hiding instead");
            self.hide(ctx);
        }
        if self.hidden_at.is_some() {
            self.logic_while_hidden += 1;
        }
        if self.rounds == 0 && self.start.elapsed() > Duration::from_secs(2) {
            self.hide(ctx);
        }
        if self.show.swap(false, Ordering::SeqCst) {
            ctx.send_viewport_cmd(egui::ViewportCommand::Visible(true));
            ctx.send_viewport_cmd(egui::ViewportCommand::Focus);
            let after = self.hidden_at.take().map(|t| t.elapsed().as_millis()).unwrap_or(0);
            eprintln!("show: after {after} ms, logic ran {} times while hidden", self.logic_while_hidden);
            self.logic_while_hidden = 0;
        }
        if self.rounds == 0 {
            ctx.request_repaint_after(Duration::from_millis(200));
        }
    }

    fn ui(&mut self, ui: &mut egui::Ui, _frame: &mut eframe::Frame) {
        ui.heading("Package D prototype");
        ui.label("Hides after 2 s and comes back 3 s later. ✕ hides too. Escape quits.");
        ui.label(format!("Hidden {} times so far", self.rounds));
        if ui.input(|i| i.key_pressed(egui::Key::Escape)) {
            self.quit = true;
            ui.ctx().send_viewport_cmd(egui::ViewportCommand::Close);
        }
    }
}

fn main() -> eframe::Result {
    let options = eframe::NativeOptions {
        viewport: egui::ViewportBuilder::default().with_title("hide prototype").with_inner_size([480.0, 200.0]),
        ..Default::default()
    };
    eframe::run_native(
        "hide",
        options,
        Box::new(|_cc| {
            Ok(Box::new(Proto {
                start: Instant::now(),
                hidden_at: None,
                show: Arc::new(AtomicBool::new(false)),
                logic_while_hidden: 0,
                rounds: 0,
                quit: false,
            }))
        }),
    )
}
