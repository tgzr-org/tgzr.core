//! The TGZR desktop's window. It decides nothing: `tgzr.edge.desktop_rust` (Python) sends one
//! JSON command per line on the standard input, and gets one JSON event per line on the
//! standard output. When the input ends, the program ends.
//!
//! A window has one panel (a page of TGZR's own, shipped here: the rail, Manage, status texts,
//! dialogs) and the orgs' pages. An org's page has its own profile folder, may only go to its
//! client's address, and can call nothing here.
#![cfg_attr(windows, windows_subsystem = "windows")]

mod downloads;
mod pages;
#[cfg_attr(windows, path = "windows.rs")]
#[cfg_attr(target_os = "linux", path = "linux.rs")]
mod platform;
mod tray;
mod windows_of_tgzr;

use serde_json::{Value, json};
use std::io::{BufRead, Write};
use std::path::{Path, PathBuf};
use tauri::{AppHandle, Manager};

/// One event line for Python.
pub fn tell(event: &str, mut fields: Value) {
    fields["event"] = event.into();
    let mut out = std::io::stdout().lock();
    let _ = writeln!(out, "{fields}").and_then(|()| out.flush());
}

/// What a panel's page did (a click...): passed on with the window it happened in.
#[tauri::command]
fn panel(webview: tauri::Webview, data: Value) {
    if let Some(window) = webview.label().strip_prefix("panel-") {
        tell("panel", json!({ "window": window, "data": data }));
    }
}

fn text<'a>(command: &'a Value, key: &str) -> &'a str {
    command[key].as_str().unwrap_or_default()
}

fn flag(command: &Value, key: &str) -> bool {
    command[key].as_bool().unwrap_or(false)
}

fn act(app: &AppHandle, command: &Value) -> Result<(), String> {
    let window = text(command, "window");
    match text(command, "do") {
        "window" => windows_of_tgzr::open(app, window, command),
        "close" => windows_of_tgzr::close(app, window),
        "show" => windows_of_tgzr::show(app, window),
        "hide" => windows_of_tgzr::hide(app, window),
        "title" => windows_of_tgzr::title(app, window, text(command, "title")),
        "layout" => windows_of_tgzr::layout(app, window, text(command, "panel"), command["page"].as_str()),
        "draw" => windows_of_tgzr::draw(app, window, &command["view"]),
        "message" => windows_of_tgzr::message(app, window, text(command, "text"), command["seconds"].as_f64()),
        "page" => pages::load(app, command),
        "forget" => pages::forget(app, text(command, "page")),
        "tray" => tray::update(app, command),
        "notify" => platform::notify(app, text(command, "title"), text(command, "body")),
        "open_url" => open_url(text(command, "url")),
        "reveal" => reveal(Path::new(text(command, "folder"))),
        "pick" => {
            platform::pick(app, command);
            Ok(())
        }
        "quit" => {
            app.exit(0);
            Ok(())
        }
        other => Err(format!("unknown command {other:?}")),
    }
}

/// Only what a browser opens: never a file or a program.
fn open_url(url: &str) -> Result<(), String> {
    let address = url::Url::parse(url).map_err(|e| e.to_string())?;
    if !matches!(address.scheme(), "http" | "https" | "mailto") {
        return Err(format!("not a web address: {url}"));
    }
    open::that_detached(address.as_str()).map_err(|e| e.to_string())
}

/// Only a folder: opening a file would run it.
fn reveal(folder: &Path) -> Result<(), String> {
    if !folder.is_dir() {
        return Err(format!("not a folder: {}", folder.display()));
    }
    open::that_detached(folder).map_err(|e| e.to_string())
}

/// The commands, one after the other, away from the window's thread: making a web view waits for it.
fn listen(app: AppHandle, lines: impl Iterator<Item = std::io::Result<String>>) {
    for line in lines.map_while(Result::ok) {
        if line.trim().is_empty() {
            continue;
        }
        let command: Value = serde_json::from_str(&line).unwrap_or(Value::Null);
        if let Err(error) = act(&app, &command) {
            tell("failed", json!({ "command": command["do"], "page": command["page"], "error": error }));
        }
    }
    app.exit(0); // Python is gone
}

/// The folder where downloads wait for their place, from the first line.
pub struct Settings {
    pub downloads: PathBuf,
}

fn main() {
    platform::prepare();
    if let Err(error) = tauri::webview_version() {
        tell("no_web_engine", json!({ "error": error.to_string() }));
        std::process::exit(3);
    }
    let mut input = std::io::BufReader::new(std::io::stdin());
    let mut first = String::new();
    let _ = input.read_line(&mut first);
    let first: Value = serde_json::from_str(&first).unwrap_or(Value::Null);
    if text(&first, "do") != "start" {
        eprintln!("tgzr-desktop-window is started by the TGZR desktop: run tgzr");
        std::process::exit(2);
    }
    let settings = Settings { downloads: PathBuf::from(text(&first, "downloads")) };
    let _ = std::fs::remove_dir_all(&settings.downloads); // what a crash left

    tauri::Builder::default()
        .manage(settings)
        .manage(windows_of_tgzr::Windows::default())
        .manage(pages::Pages::default())
        .manage(downloads::Downloads::default())
        .invoke_handler(tauri::generate_handler![panel])
        .setup(|app| {
            let handle = app.handle().clone();
            std::thread::spawn(move || {
                tell("started", json!({ "tray": platform::has_tray(), "engine": tauri::webview_version().ok() }));
                listen(handle, input.lines());
            });
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("the window could not start")
        .run(|app, event| match event {
            // Closing the last window is not quitting: TGZR stays in the tray.
            tauri::RunEvent::ExitRequested { api, code: None, .. } => api.prevent_exit(),
            tauri::RunEvent::Exit => {
                let _ = std::fs::remove_dir_all(&app.state::<Settings>().downloads);
            }
            _ => {}
        });
}
