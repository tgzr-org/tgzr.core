//! What Tauri does not offer on Linux: full screen for a page, permissions, file dialogs,
//! notifications, whether there is a tray.
use crate::{tell, text, windows_of_tgzr};
use gtk::gio;
use gtk::glib::variant::ToVariant;
use gtk::prelude::*;
use serde_json::{Value, json};
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use tauri::webview::WebviewBuilder;
use tauri::{AppHandle, Manager, Webview, Window, Wry};
use webkit2gtk::{PermissionRequestExt, SettingsExt, WebViewExt};

pub fn prepare() {
    // WebKitGTK's painting on the graphics card leaves pieces of one tile in another (seen with
    // 2.52.6). Paint on the processor; the card still assembles the page. Read by WebKit when it
    // starts; a value set outside wins, to compare.
    if std::env::var_os("WEBKIT_SKIA_ENABLE_CPU_RENDERING").is_none() {
        // SAFETY: the first thing main() does, before any other thread.
        unsafe { std::env::set_var("WEBKIT_SKIA_ENABLE_CPU_RENDERING", "1") };
    }
}

/// Lets the page's Copy buttons write; `rules` answers for reading.
pub fn clipboard(builder: WebviewBuilder<Wry>) -> WebviewBuilder<Wry> {
    builder.enable_clipboard_access()
}

/// The clipboard for the page's own client, no other permission. A frame of another address
/// cannot ask: WebKitGTK gives `on_navigation` the frames too, so it never loads.
/// Full screen: WebKitGTK does it by itself, and Escape leaves it: the page only needs the room.
pub fn rules(app: &AppHandle, view: &Webview, _origin: Arc<Mutex<String>>) {
    let (app, label) = (app.clone(), view.label().to_string());
    let _ = view.with_webview(move |native| {
        let native = native.inner();
        if !fullscreen_works() && let Some(settings) = WebViewExt::settings(&native) {
            settings.set_enable_fullscreen(false);
        }
        native.connect_permission_request(|_, request| {
            if request.type_().name() == "WebKitClipboardPermissionRequest" {
                request.allow();
            } else {
                request.deny();
            }
            true
        });
        let (entering, name) = (app.clone(), label.clone());
        native.connect_enter_fullscreen(move |_| {
            windows_of_tgzr::page_fullscreen(&entering, &name, true);
            false
        });
        native.connect_leave_fullscreen(move |_| {
            windows_of_tgzr::page_fullscreen(&app, &label, false);
            false
        });
    });
}

/// WebKitGTK 2.50.4 of Ubuntu 22.04 stops the whole program when a page goes full screen, even in
/// a bare window without TGZR; 2.52.6 does not. Before 2.52 a page is told there is no full screen.
fn fullscreen_works() -> bool {
    let version = tauri::webview_version().unwrap_or_default();
    let mut parts = version.split('.').map(|p| p.parse::<u32>().unwrap_or(0));
    (parts.next().unwrap_or(0), parts.next().unwrap_or(0)) >= (2, 52)
}

pub fn set_fullscreen(_window: &Window, _on: bool) {} // done by WebKitGTK

pub fn is_active(window: &Window) -> bool {
    window.is_focused().unwrap_or(false)
}

pub fn to_front(window: &Window) {
    let w = window.clone();
    let _ = window.run_on_main_thread(move || {
        if let Ok(native) = w.gtk_window() {
            native.present();
        }
    });
}

fn session_call(name: &str, path: &str, interface: &str, method: &str, args: Option<gtk::glib::Variant>) -> Option<gtk::glib::Variant> {
    let bus = gio::bus_get_sync(gio::BusType::Session, gio::Cancellable::NONE).ok()?;
    bus.call_sync(Some(name), path, interface, method, args.as_ref(), None, gio::DBusCallFlags::NONE, 1000, gio::Cancellable::NONE)
        .ok()
}

/// A tray that shows icons (KDE, and GNOME with its extension).
pub fn has_tray() -> bool {
    let watcher = "org.kde.StatusNotifierWatcher";
    session_call(
        watcher,
        "/StatusNotifierWatcher",
        "org.freedesktop.DBus.Properties",
        "Get",
        Some((watcher, "IsStatusNotifierHostRegistered").to_variant()),
    )
    .and_then(|answer| answer.child_value(0).as_variant())
    .and_then(|v| v.get::<bool>())
    .unwrap_or(false)
}

pub fn notify(_app: &AppHandle, title: &str, body: &str) -> Result<(), String> {
    let service = "org.freedesktop.Notifications";
    let path = "/org/freedesktop/Notifications";
    let markup = session_call(service, path, service, "GetCapabilities", None)
        .and_then(|v| v.child_value(0).get::<Vec<String>>())
        .is_some_and(|c| c.iter().any(|c| c == "body-markup"));
    let body = if markup { body.replace('&', "&amp;").replace('<', "&lt;") } else { body.to_string() };
    let hints = gtk::glib::VariantDict::new(None);
    hints.insert("desktop-entry", "tgzr");
    let args = gtk::glib::Variant::tuple_from_iter([
        "TGZR".to_variant(),
        0u32.to_variant(),
        "".to_variant(),
        title.to_variant(),
        body.to_variant(),
        Vec::<String>::new().to_variant(),
        hints.end(),
        (-1i32).to_variant(),
    ]);
    session_call(service, path, service, "Notify", Some(args)).map(|_| ()).ok_or("no notification service".into())
}

/// The dialog on the window's thread; `done` gets the chosen paths (none: cancelled).
fn choose(
    window: &Window,
    title: String,
    action: gtk::FileChooserAction,
    set: impl FnOnce(&gtk::FileChooserNative) + Send + 'static,
    done: impl FnOnce(Vec<PathBuf>) + Send + 'static,
) {
    let w = window.clone();
    let _ = window.run_on_main_thread(move || {
        let parent = w.gtk_window().ok();
        let dialog = gtk::FileChooserNative::new(Some(&title), parent.as_ref(), action, None, None);
        set(&dialog);
        let done = std::cell::Cell::new(Some(done));
        let kept = std::cell::RefCell::new(Some(dialog.clone())); // alive until it is answered
        dialog.connect_response(move |d, answer| {
            let chosen = if answer == gtk::ResponseType::Accept { d.filenames() } else { vec![] };
            if let Some(done) = done.take() {
                done(chosen);
            }
            kept.borrow_mut().take();
        });
        dialog.show();
    });
}

pub fn pick(app: &AppHandle, command: &Value) {
    let id = command["id"].clone();
    let Some(window) = app.get_window("main") else { return };
    let kind = text(command, "kind").to_string();
    let filters = command["filters"].clone();
    let action = if kind == "folder" { gtk::FileChooserAction::SelectFolder } else { gtk::FileChooserAction::Open };
    let many = kind == "files";
    choose(
        &window,
        text(command, "title").into(),
        action,
        move |dialog| {
            dialog.set_select_multiple(many);
            for filter in filters.as_array().into_iter().flatten() {
                let one = gtk::FileFilter::new();
                one.set_name(Some(text(filter, "name")));
                for pattern in filter["patterns"].as_array().into_iter().flatten().filter_map(Value::as_str) {
                    one.add_pattern(pattern);
                }
                dialog.add_filter(one);
            }
        },
        move |paths| tell("picked", json!({ "id": id, "paths": paths })),
    );
}

pub fn ask_where_to_save(window: &Window, file: PathBuf, done: fn(PathBuf, Option<PathBuf>)) {
    let name = file.file_name().unwrap_or_default().to_string_lossy().into_owned();
    let folder = window.path().download_dir().or_else(|_| window.path().home_dir()).ok();
    choose(
        window,
        "Save the file".into(),
        gtk::FileChooserAction::Save,
        move |dialog| {
            dialog.set_do_overwrite_confirmation(true);
            if let Some(folder) = folder {
                dialog.set_current_folder(folder);
            }
            dialog.set_current_name(&name);
        },
        move |paths| done(file, paths.into_iter().next()),
    );
}
