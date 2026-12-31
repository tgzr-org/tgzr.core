//! What Tauri does not offer on Windows: full screen for a page, permissions, file dialogs,
//! notifications.
use crate::{pages, tell, text, tray, windows_of_tgzr};
use serde_json::{Value, json};
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use tauri::webview::WebviewBuilder;
use tauri::{AppHandle, Manager, Webview, Window, Wry};
use webview2_com::Microsoft::Web::WebView2::Win32::{
    COREWEBVIEW2_PERMISSION_KIND_CLIPBOARD_READ, COREWEBVIEW2_PERMISSION_KIND_UNKNOWN_PERMISSION,
    COREWEBVIEW2_PERMISSION_STATE_ALLOW, COREWEBVIEW2_PERMISSION_STATE_DENY,
};
use webview2_com::{
    ContainsFullScreenElementChangedEventHandler, NavigationStartingEventHandler, PermissionRequestedEventHandler,
};
use windows::Win32::UI::Shell::{NIF_INFO, NIIF_NONE, NIM_MODIFY, NOTIFYICONDATAW, Shell_NotifyIconW};
use windows::Win32::UI::WindowsAndMessaging::{GetForegroundWindow, SetForegroundWindow};
use windows::core::{BOOL, PWSTR};

pub fn prepare() {}

/// Not Tauri's own setting: it gives the clipboard to every frame. `rules` answers.
pub fn clipboard(builder: WebviewBuilder<Wry>) -> WebviewBuilder<Wry> {
    builder
}

/// The text WebView2 hands over (it is ours to free).
unsafe fn taken(read: impl FnOnce(*mut PWSTR) -> windows::core::Result<()>) -> String {
    let mut text = PWSTR::null();
    match read(&mut text) {
        Ok(()) => webview2_com::take_pwstr(text),
        Err(_) => String::new(),
    }
}

/// The clipboard for the page's own client, no other permission; no frame of another address
/// (WebView2 does not give the frames to `on_navigation`); full screen, which WebView2 only
/// reports (Escape leaves it).
pub fn rules(app: &AppHandle, view: &Webview, origin: Arc<Mutex<String>>) {
    let (app, label) = (app.clone(), view.label().to_string());
    let _ = view.with_webview(move |native| {
        // SAFETY: called on the window's thread, with the live view.
        unsafe {
            let Ok(core) = native.controller().CoreWebView2() else { return };
            let mut token = 0;
            let own = origin.clone();
            let permission = PermissionRequestedEventHandler::create(Box::new(move |_, args| {
                let Some(args) = args else { return Ok(()) };
                let mut kind = COREWEBVIEW2_PERMISSION_KIND_UNKNOWN_PERMISSION;
                args.PermissionKind(&mut kind)?;
                let asks = pages::origin(&taken(|t| args.Uri(t)));
                let own = !asks.is_empty() && asks == *own.lock().unwrap();
                args.SetState(if own && kind == COREWEBVIEW2_PERMISSION_KIND_CLIPBOARD_READ {
                    COREWEBVIEW2_PERMISSION_STATE_ALLOW
                } else {
                    COREWEBVIEW2_PERMISSION_STATE_DENY
                })
            }));
            let _ = core.add_PermissionRequested(&permission, &mut token);
            let page = label.clone();
            let frame = NavigationStartingEventHandler::create(Box::new(move |_, args| {
                let Some(args) = args else { return Ok(()) };
                let address = taken(|t| args.Uri(t));
                let inside = url::Url::parse(&address).is_ok_and(|u| pages::may_load(&origin.lock().unwrap(), &u));
                if !inside {
                    args.SetCancel(true)?;
                    tell("outside", json!({ "page": page, "url": address }));
                }
                Ok(())
            }));
            let _ = core.add_FrameNavigationStarting(&frame, &mut token);
            let handler = ContainsFullScreenElementChangedEventHandler::create(Box::new(move |core, _| {
                let mut on = BOOL::default();
                if let Some(core) = core {
                    core.ContainsFullScreenElement(&mut on)?;
                }
                // Not inside WebView2's own event: resizing its view there waits for it.
                let (app, label, on) = (app.clone(), label.clone(), on.as_bool());
                std::thread::spawn(move || windows_of_tgzr::page_fullscreen(&app, &label, on));
                Ok(())
            }));
            let _ = core.add_ContainsFullScreenElementChanged(&handler, &mut token);
        }
    });
}

pub fn set_fullscreen(window: &Window, on: bool) {
    let _ = window.set_fullscreen(on);
}

pub fn is_active(window: &Window) -> bool {
    // Not is_focused(): the keyboard is in the page, a window of its own.
    // SAFETY: takes nothing.
    window.hwnd().is_ok_and(|w| unsafe { GetForegroundWindow() } == w)
}

pub fn to_front(window: &Window) {
    let _ = window.set_focus();
    if let Ok(w) = window.hwnd() {
        // SAFETY: a live window. Allowed: the `tgzr` just started passed its right on (ASFW_ANY).
        let _ = unsafe { SetForegroundWindow(w) };
    }
}

pub fn has_tray() -> bool {
    true
}

fn wide<const N: usize>(text: &str) -> [u16; N] {
    let mut out = [0; N]; // ends with a 0
    let mut at = 0;
    for c in text.chars() {
        let mut units = [0; 2];
        let units = c.encode_utf16(&mut units);
        if at + units.len() >= N {
            break;
        }
        out[at..at + units.len()].copy_from_slice(units);
        at += units.len();
    }
    out
}

/// From the tray icon, as the Qt window does: Windows shows it as TGZR's, nothing to register.
pub fn notify(app: &AppHandle, title: &str, body: &str) -> Result<(), String> {
    let icon = app.tray_by_id(tray::ID).ok_or("no tray icon")?;
    let (title, body) = (wide::<64>(title), wide::<256>(if body.is_empty() { " " } else { body }));
    let sent = icon
        .with_inner_tray_icon(move |inner| {
            let window = inner.window_handle() as isize;
            // Its number is not given out: the first icon of the program is 1.
            (0..4).any(|number| {
                let data = NOTIFYICONDATAW {
                    cbSize: size_of::<NOTIFYICONDATAW>() as u32,
                    hWnd: windows::Win32::Foundation::HWND(window as *mut _),
                    uID: number,
                    uFlags: NIF_INFO,
                    szInfoTitle: title,
                    szInfo: body,
                    dwInfoFlags: NIIF_NONE,
                    ..Default::default()
                };
                // SAFETY: `data` is complete and lives through the call.
                unsafe { Shell_NotifyIconW(NIM_MODIFY, &data) }.as_bool()
            })
        })
        .map_err(|e| e.to_string())?;
    if sent { Ok(()) } else { Err("Windows refused the notification".into()) }
}

pub fn pick(app: &AppHandle, command: &Value) {
    let id = command["id"].clone();
    let mut dialog = rfd::FileDialog::new().set_title(text(command, "title"));
    if let Some(window) = app.get_window("main") {
        dialog = dialog.set_parent(&window);
    }
    for filter in command["filters"].as_array().into_iter().flatten() {
        // Windows wants endings: "*.tar.gz" is "tar.gz", "*" is "*".
        let endings: Vec<&str> = filter["patterns"]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(|p| p.as_str().map(|p| p.strip_prefix("*.").unwrap_or(p)))
            .collect();
        dialog = dialog.add_filter(text(filter, "name"), &endings);
    }
    let kind = text(command, "kind").to_string();
    std::thread::spawn(move || {
        let paths: Vec<PathBuf> = match kind.as_str() {
            "folder" => dialog.pick_folder().into_iter().collect(),
            "files" => dialog.pick_files().unwrap_or_default(),
            _ => dialog.pick_file().into_iter().collect(),
        };
        tell("picked", json!({ "id": id, "paths": paths }));
    });
}

pub fn ask_where_to_save(window: &Window, file: PathBuf, done: fn(PathBuf, Option<PathBuf>)) {
    let name = file.file_name().unwrap_or_default().to_string_lossy().into_owned();
    let mut dialog = rfd::FileDialog::new().set_title("Save the file").set_parent(window).set_file_name(name);
    if let Ok(folder) = window.path().download_dir().or_else(|_| window.path().home_dir()) {
        dialog = dialog.set_directory(folder);
    }
    std::thread::spawn(move || {
        let target = dialog.save_file();
        done(file, target);
    });
}
