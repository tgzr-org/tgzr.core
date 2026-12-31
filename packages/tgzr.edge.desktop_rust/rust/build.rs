fn main() {
    // Only `panel` exists, and only the pages named in capabilities/panel.json may call it.
    tauri_build::try_build(
        tauri_build::Attributes::new().app_manifest(tauri_build::AppManifest::new().commands(&["panel"])),
    )
    .expect("tauri-build failed");
}
