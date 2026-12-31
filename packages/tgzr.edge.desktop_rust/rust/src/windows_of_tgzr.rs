//! The windows: main, pop-outs, dialogs, "Closing TGZR". Each has one panel and shows at most
//! one org page beside it.
use crate::{flag, pages, platform, tell};
use serde_json::{Value, json};
use std::collections::HashMap;
use std::sync::Mutex;
use tauri::webview::WebviewBuilder;
use tauri::window::{Color, WindowBuilder};
use tauri::{AppHandle, LogicalPosition, LogicalSize, Manager, WebviewUrl, Window, WindowEvent};

const RAIL: f64 = 132.0; // ui/panel.css: --rail
const BACKGROUND: Color = Color(24, 24, 27, 255);

#[derive(Default)]
pub struct Windows(Mutex<HashMap<String, Layout>>);

#[derive(Clone, Default)]
struct Layout {
    rail: bool,           // the panel keeps its rail beside the page
    page: Option<String>, // None: the panel fills the window
    fullscreen: bool,     // the page asked for the whole screen
    told: Value,          // its last "state" event
}

pub fn panel_label(window: &str) -> String {
    format!("panel-{window}")
}

fn get(app: &AppHandle, window: &str) -> Result<Window, String> {
    app.get_window(window).ok_or_else(|| format!("no window {window:?}"))
}

fn said<T>(result: tauri::Result<T>) -> Result<T, String> {
    result.map_err(|e| e.to_string())
}

pub fn open(app: &AppHandle, name: &str, command: &Value) -> Result<(), String> {
    let size = LogicalSize::new(command["width"].as_f64().unwrap_or(1200.0), command["height"].as_f64().unwrap_or(800.0));
    app.state::<Windows>().0.lock().unwrap().insert(name.into(), Layout::default());
    let small = flag(command, "dialog");
    let window = said(
        WindowBuilder::new(app, name)
            .title(command["title"].as_str().unwrap_or("TGZR"))
            .inner_size(size.width, size.height)
            .center()
            .resizable(!small)
            .always_on_top(small)
            .background_color(BACKGROUND)
            .visible(false)
            .build(),
    )?;
    let panel = WebviewBuilder::new(panel_label(name), WebviewUrl::App("panel.html".into()))
        .background_color(BACKGROUND)
        .on_navigation(|u| matches!(u.scheme(), "tauri") || u.host_str() == Some("tauri.localhost"));
    said(window.add_child(panel, LogicalPosition::new(0.0, 0.0), size))?;
    let (app, name) = (app.clone(), name.to_string());
    window.on_window_event(move |event| match event {
        WindowEvent::Resized(_) | WindowEvent::ScaleFactorChanged { .. } => {
            arrange(&app, &name);
            tell_state(&app, &name);
        }
        WindowEvent::Focused(_) => tell_state(&app, &name),
        WindowEvent::CloseRequested { api, .. } => {
            api.prevent_close(); // Python decides
            tell("close", json!({ "window": name, "tray": platform::has_tray() }));
        }
        _ => {}
    });
    Ok(())
}

pub fn state(app: &AppHandle, name: &str) -> Value {
    let Some(w) = app.get_window(name) else { return Value::Null };
    json!({
        "window": name,
        "visible": w.is_visible().unwrap_or(false),
        "minimized": w.is_minimized().unwrap_or(false),
        "active": platform::is_active(&w),
    })
}

fn tell_state(app: &AppHandle, name: &str) {
    let state = state(app, name);
    if let Some(l) = app.state::<Windows>().0.lock().unwrap().get_mut(name)
        && !state.is_null()
        && l.told != state
    {
        l.told = state.clone();
        tell("state", state);
    }
}

pub fn close(app: &AppHandle, name: &str) -> Result<(), String> {
    app.state::<Windows>().0.lock().unwrap().remove(name);
    said(get(app, name)?.destroy())
}

pub fn show(app: &AppHandle, name: &str) -> Result<(), String> {
    let window = get(app, name)?;
    said(window.unminimize())?;
    said(window.show())?;
    platform::to_front(&window);
    arrange(app, name);
    tell_state(app, name);
    Ok(())
}

pub fn hide(app: &AppHandle, name: &str) -> Result<(), String> {
    said(get(app, name)?.hide())?;
    tell_state(app, name);
    Ok(())
}

pub fn title(app: &AppHandle, name: &str, title: &str) -> Result<(), String> {
    said(get(app, name)?.set_title(title))
}

/// `panel`: "rail" (beside the page) or "none" (the page alone); without a page it fills the window.
pub fn layout(app: &AppHandle, name: &str, panel: &str, page: Option<&str>) -> Result<(), String> {
    if let Some(l) = app.state::<Windows>().0.lock().unwrap().get_mut(name) {
        l.rail = panel == "rail";
        l.page = page.map(Into::into);
    }
    get(app, name)?;
    arrange(app, name);
    Ok(())
}

/// The page in `label` went full screen, or came back: it alone fills its window.
pub fn page_fullscreen(app: &AppHandle, label: &str, on: bool) {
    let name = {
        let windows = app.state::<Windows>();
        let mut windows = windows.0.lock().unwrap();
        let Some((name, l)) = windows.iter_mut().find(|(_, l)| l.page.as_deref() == Some(label)) else { return };
        l.fullscreen = on;
        name.clone()
    };
    if let Some(window) = app.get_window(&name) {
        platform::set_fullscreen(&window, on);
    }
    arrange(app, &name);
}

/// Puts the panel and the current page at their places; the window's other pages stay hidden, alive.
pub fn arrange(app: &AppHandle, name: &str) {
    let Some(window) = app.get_window(name) else { return };
    let Some(l) = app.state::<Windows>().0.lock().unwrap().get(name).cloned() else { return };
    let (Ok(size), Ok(scale)) = (window.inner_size(), window.scale_factor()) else { return };
    let size = size.to_logical::<f64>(scale);
    let (width, height) = (size.width.max(1.0), size.height.max(1.0));
    // Its page may still be on its way: until then the panel fills the window.
    let page = l.page.as_deref().and_then(|p| app.get_webview(p));
    let rail = if page.is_some() { if l.rail && !l.fullscreen { RAIL.min(width) } else { 0.0 } } else { width };
    if let Some(panel) = app.get_webview(&panel_label(name)) {
        if rail > 0.0 {
            let _ = panel.set_position(LogicalPosition::new(0.0, 0.0));
            let _ = panel.set_size(LogicalSize::new(rail, height));
            let _ = panel.show();
        } else {
            let _ = panel.hide();
        }
    }
    for label in pages::of_window(app, name) {
        let Some(view) = app.get_webview(&label) else { continue };
        if Some(&label) == l.page.as_ref() {
            let _ = view.set_position(LogicalPosition::new(rail, 0.0));
            let _ = view.set_size(LogicalSize::new((width - rail).max(1.0), height));
            let _ = view.show();
        } else {
            let _ = view.hide();
        }
    }
}

/// Gives the keyboard to what the window shows.
pub fn focus(app: &AppHandle, name: &str) {
    let page = app.state::<Windows>().0.lock().unwrap().get(name).and_then(|l| l.page.clone());
    let label = page.filter(|p| app.get_webview(p).is_some()).unwrap_or_else(|| panel_label(name));
    if let Some(view) = app.get_webview(&label) {
        let _ = view.set_focus();
    }
}

pub fn draw(app: &AppHandle, name: &str, view: &Value) -> Result<(), String> {
    // Before its page is ready this does nothing: the page asks for its content when it is.
    let panel = app.get_webview(&panel_label(name)).ok_or_else(|| format!("no window {name:?}"))?;
    said(panel.eval(format!("window.draw?.({view})")))
}

/// A passing message over what the window shows, an org's page included.
pub fn message(app: &AppHandle, name: &str, text: &str, seconds: Option<f64>) -> Result<(), String> {
    let page = app.state::<Windows>().0.lock().unwrap().get(name).and_then(|l| l.page.clone());
    let script = format!("({})({}, {})", include_str!("../ui/message.js"), json!(text), seconds.unwrap_or(10.0));
    match page {
        Some(page) => pages::run_when_loaded(app, &page, script),
        None => said(app.get_webview(&panel_label(name)).ok_or("no window")?.eval(script)),
    }
}
