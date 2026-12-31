//! A page downloads a file: it goes to a folder of TGZR's own first, then "Save the file" asks
//! where it belongs. (The web engines want a place at once: they cannot wait for a dialog.)
use crate::{Settings, platform, tell};
use serde_json::json;
use std::path::{Path, PathBuf};
use std::sync::Mutex;
use std::sync::atomic::{AtomicUsize, Ordering};
use tauri::webview::DownloadEvent;
use tauri::{Manager, Webview};

#[derive(Default)]
pub struct Downloads {
    count: AtomicUsize,
    under_way: Mutex<Vec<(url::Url, PathBuf)>>,
}

pub fn handle(view: Webview, event: DownloadEvent<'_>) -> bool {
    let downloads = view.state::<Downloads>();
    match event {
        DownloadEvent::Requested { url, destination } => {
            let name = destination.file_name().map_or("download".into(), |n| n.to_owned());
            let n = downloads.count.fetch_add(1, Ordering::Relaxed);
            let folder = view.state::<Settings>().downloads.join(n.to_string());
            if let Err(e) = std::fs::create_dir_all(&folder) {
                tell("failed", json!({ "command": "download", "error": e.to_string() }));
                return false;
            }
            *destination = folder.join(name);
            downloads.under_way.lock().unwrap().push((url, destination.clone()));
            true
        }
        DownloadEvent::Finished { url, success, .. } => {
            let found = {
                let mut list = downloads.under_way.lock().unwrap();
                list.iter().position(|(u, _)| *u == url).map(|i| list.remove(i).1)
            };
            let Some(file) = found else { return true };
            if success {
                platform::ask_where_to_save(&view.window(), file, |file, target| finish(&file, target.as_deref()));
            } else {
                finish(&file, None);
                tell("failed", json!({ "command": "download", "error": "the download did not finish" }));
            }
            true
        }
        _ => true,
    }
}

/// Moves the file to `target`, or drops it (None: the user cancelled).
fn finish(file: &Path, target: Option<&Path>) {
    if let Some(target) = target {
        // Another disk: a rename is refused there.
        let moved = std::fs::rename(file, target).or_else(|_| std::fs::copy(file, target).map(|_| ()));
        match moved {
            Ok(()) => tell("saved", json!({ "path": target })),
            Err(e) => tell("failed", json!({ "command": "download", "error": format!("{}: {e}", target.display()) })),
        }
    }
    if let Some(folder) = file.parent() {
        let _ = std::fs::remove_dir_all(folder);
    }
}
