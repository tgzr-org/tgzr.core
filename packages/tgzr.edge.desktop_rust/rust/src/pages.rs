//! The orgs' pages. Each org has its own profile folder: cookies ignore the port, so in a shared
//! one each org's client would receive the other orgs' cookies.
use crate::{downloads, platform, tell, text, windows_of_tgzr};
use serde_json::{Value, json};
use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use tauri::webview::{NewWindowResponse, PageLoadEvent, WebviewBuilder};
use tauri::{AppHandle, LogicalPosition, LogicalSize, Manager, WebviewUrl};

#[derive(Default)]
pub struct Pages(Mutex<HashMap<String, Page>>);

struct Page {
    window: String,
    origin: Arc<Mutex<String>>, // the only one it may load; a restarted client has a new one
    loaded: bool,
    waiting: Vec<String>, // scripts of TGZR's own, for when it is loaded
}

pub fn origin(address: &str) -> String {
    url::Url::parse(address).map(|u| u.origin().ascii_serialization()).unwrap_or_default()
}

/// An address the page of `allowed` may load by itself.
pub fn may_load(allowed: &str, address: &url::Url) -> bool {
    matches!(address.scheme(), "about" | "data" | "blob") || (!allowed.is_empty() && address.origin().ascii_serialization() == allowed)
}

pub fn of_window(app: &AppHandle, window: &str) -> Vec<String> {
    let pages = app.state::<Pages>();
    let pages = pages.0.lock().unwrap();
    pages.iter().filter(|(_, p)| p.window == window).map(|(label, _)| label.clone()).collect()
}

/// Shows an address in the page, made the first time.
pub fn load(app: &AppHandle, command: &Value) -> Result<(), String> {
    let (label, window) = (text(command, "page"), text(command, "window"));
    if !label.starts_with("page-") {
        return Err(format!("not a page's name: {label:?}")); // "panel-" names have rights
    }
    let address: url::Url = text(command, "url").parse().map_err(|_| "a bad address")?;
    let allowed = origin(text(command, "origin"));
    if !may_load(&allowed, &address) {
        return Err("the address is not the client's".into());
    }
    let known = {
        let pages = app.state::<Pages>();
        let mut pages = pages.0.lock().unwrap();
        pages.get_mut(label).map(|p| {
            p.loaded = false;
            *p.origin.lock().unwrap() = allowed.clone();
        })
    };
    if known.is_some() {
        let view = app.get_webview(label).ok_or("no such page")?;
        return view.navigate(address).map_err(|e| e.to_string());
    }
    let holder = app.get_window(window).ok_or_else(|| format!("no window {window:?}"))?;
    let current = Arc::new(Mutex::new(allowed));
    app.state::<Pages>().0.lock().unwrap().insert(
        label.into(),
        Page { window: window.into(), origin: current.clone(), loaded: false, waiting: vec![] },
    );
    let (going, opening, loading) = (label.to_string(), label.to_string(), label.to_string());
    let rules = current.clone();
    // Empty first: the org's page only comes when all of the platform's rules are in place.
    let empty = WebviewUrl::External("about:blank".parse().expect("an address"));
    let builder = WebviewBuilder::new(label, empty)
        .data_directory(PathBuf::from(text(command, "profile")))
        .disable_drag_drop_handler() // else Tauri takes the drags the pages use
        .on_navigation(move |u| {
            let allowed = may_load(&current.lock().unwrap(), u);
            if !allowed {
                tell("outside", json!({ "page": going, "url": u.as_str() }));
            }
            allowed
        })
        .on_new_window(move |u, _| {
            tell("outside", json!({ "page": opening, "url": u.as_str() }));
            NewWindowResponse::Deny
        })
        .on_download(downloads::handle)
        .on_page_load(move |view, load| {
            if load.event() == PageLoadEvent::Finished && load.url().scheme() != "about" {
                loaded(view.app_handle(), &loading);
            }
        });
    let builder = platform::clipboard(builder);
    let made = holder.add_child(builder, LogicalPosition::new(0.0, 0.0), LogicalSize::new(1.0, 1.0));
    match made {
        Ok(view) => {
            platform::rules(app, &view, rules);
            view.navigate(address).map_err(|e| e.to_string())?;
        }
        Err(e) => {
            app.state::<Pages>().0.lock().unwrap().remove(label);
            return Err(e.to_string());
        }
    }
    windows_of_tgzr::arrange(app, window);
    windows_of_tgzr::focus(app, window);
    Ok(())
}

fn loaded(app: &AppHandle, label: &str) {
    let waiting = {
        let pages = app.state::<Pages>();
        let mut pages = pages.0.lock().unwrap();
        let Some(page) = pages.get_mut(label) else { return };
        page.loaded = true;
        std::mem::take(&mut page.waiting)
    };
    if let Some(view) = app.get_webview(label) {
        for script in waiting {
            let _ = view.eval(script);
        }
    }
    tell("loaded", json!({ "page": label }));
}

pub fn run_when_loaded(app: &AppHandle, label: &str, script: String) -> Result<(), String> {
    {
        let pages = app.state::<Pages>();
        let mut pages = pages.0.lock().unwrap();
        let page = pages.get_mut(label).ok_or("no such page")?;
        if !page.loaded {
            page.waiting.push(script);
            return Ok(());
        }
    }
    app.get_webview(label).ok_or("no such page")?.eval(script).map_err(|e| e.to_string())
}

pub fn forget(app: &AppHandle, label: &str) -> Result<(), String> {
    let window = app.state::<Pages>().0.lock().unwrap().remove(label).map(|p| p.window);
    if let Some(view) = app.get_webview(label) {
        view.close().map_err(|e| e.to_string())?;
    }
    if let Some(window) = window {
        windows_of_tgzr::arrange(app, &window);
    }
    Ok(())
}
