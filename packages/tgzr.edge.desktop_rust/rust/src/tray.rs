//! The tray icon and its menu, as Python describes it.
use crate::{flag, tell, text, windows_of_tgzr};
use serde_json::{Value, json};
use tauri::menu::{CheckMenuItem, Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Wry};

pub const ID: &str = "tgzr";

pub fn update(app: &AppHandle, command: &Value) -> Result<(), String> {
    let menu = menu(app, command).map_err(|e| e.to_string())?;
    if let Some(tray) = app.tray_by_id(ID) {
        return tray.set_menu(Some(menu)).map_err(|e| e.to_string());
    }
    let icon = app.default_window_icon().cloned().ok_or("no icon")?;
    TrayIconBuilder::with_id(ID)
        .icon(icon)
        .tooltip("TGZR")
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_menu_event(|_, event| tell("tray", json!({ "item": event.id().as_ref() })))
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click { button: MouseButton::Left, button_state: MouseButtonState::Up, .. } = event {
                tell("state", windows_of_tgzr::state(tray.app_handle(), "main"));
                tell("tray_click", json!({}));
            }
        })
        .build(app)
        .map_err(|e| e.to_string())?;
    Ok(())
}

fn menu(app: &AppHandle, command: &Value) -> tauri::Result<Menu<Wry>> {
    let menu = Menu::new(app)?;
    for item in command["items"].as_array().into_iter().flatten() {
        let (id, label) = (text(item, "id"), text(item, "text").replace('&', "&&"));
        if id.is_empty() {
            menu.append(&PredefinedMenuItem::separator(app)?)?;
        } else if item["checked"].is_boolean() {
            menu.append(&CheckMenuItem::with_id(app, id, label, true, flag(item, "checked"), None::<&str>)?)?;
        } else {
            menu.append(&MenuItem::with_id(app, id, label, true, None::<&str>)?)?;
        }
    }
    Ok(menu)
}
