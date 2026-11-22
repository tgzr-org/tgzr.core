from pathlib import Path

ASSETS_URL = "/tgzr_assets"
MEDIAS_URL = "/tgzr_medias"


def register():
    """Serve the bundled assets and medias in NiceGUI's app (once per app)."""
    from nicegui import app

    # Looked up in the app, not a process-wide flag: tests make a new app for each test.
    if any(str(getattr(route, "path", "")).startswith(f"{ASSETS_URL}/") for route in app.routes):
        return

    static_file_path = (Path(__file__) / "..").resolve()

    assets_path = static_file_path / "tgzr_assets"
    app.add_static_files(ASSETS_URL, assets_path)

    medias_path = static_file_path / "tgzr_medias"
    app.add_media_files(MEDIAS_URL, medias_path)


def get_asset_ref(group: str, name: str) -> str:
    return f"tgzr_assets/{group}/{name}"


def get_asset_path(group: str, name: str) -> Path:
    return (Path(__file__) / ".." / "tgzr_assets" / group / name).resolve()


def get_asset_content(group: str, name: str) -> str:
    with open(get_asset_path(group, name)) as fp:
        content = fp.read()
    return content


def get_media_ref(group: str, name: str) -> str:
    return f"tgzr_medias/{group}/{name}"


def get_media_path(group: str, name: str) -> Path:
    return (Path(__file__) / ".." / "tgzr_medias" / group / name).resolve()
