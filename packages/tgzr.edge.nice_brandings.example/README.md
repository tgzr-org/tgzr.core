# tgzr.edge.nice_brandings.example

An example **branding plugin** (D67) for the TGZR NiceGUI applications: the look of a
studio named **MyStudio**, a paint brush and a tablet pen crossed over a canvas badge.
The brush leaves a paint stroke and the pen a trail of pixels, meeting in the middle.

Installed in a TGZR client's venv, it replaces the TGZR branding: the header logo, the
page favicon and the native window icon. The client calls
`tgzr.libs.nice.branding.get_branding()`, which picks the installed branding with the
highest `branding_weight` (TGZR's when none is installed).

## How it is made

```toml
[project.entry-points."tgzr.libs.nice.branding"]
mystudio = "tgzr.edge.nice_brandings.example:MyStudioBranding"
```

`MyStudioBranding` (`src/tgzr/edge/nice_brandings/example/__init__.py`) subclasses
`tgzr.libs.nice.branding.Branding`:

| | |
|---|---|
| `branding_weight = 10` | beats a branding of lower weight installed alongside; two at the highest weight: the first by entry point name is used, with a warning |
| `name = "mystudio"`, `static_folder` | `static/` is served at `/branding/mystudio/`; `static_url("favicon.png")` gives `/branding/mystudio/favicon.png` |
| `favicon()` | `static/favicon.png`: the page favicon and the native window icon |
| `_install()` | once per process: the link to `mystudio.css` |
| `apply()` | in every page: no content padding (the client's shell expects it) |
| `default_theme = "My Studio"` | the theme users start with until they pick another (V3-D41) |
| `logo()`, `side_logo()`, `front_logo()`, `icon()`, `profile_pict()`, `banner_1()`, `banner_2()` | the visuals; the client's header uses `logo()` |

The logo is an inline SVG (no `id`s, so a page may show it several times), so the CSS
can move the tools on hover. Colors, fonts and dark mode are the theme's: a branding never
deals with fonts (the wordmark uses the theme's font).

The package also adds a theme, **My Studio**, to the client (V3-D41): made on Manage →
Themes, exported as JSON (`my_studio_theme.json`) and declared in its own entry point
group; the client lists it next to the built-in themes, read-only:

```toml
[project.entry-points."tgzr.libs.nice.themes"]
mystudio = "tgzr.edge.nice_brandings.example:THEMES"   # THEMES = [load_theme(".../my_studio_theme.json")]
```

`static/favicon.png` and `static/favicon.ico` are renders of `static/mystudio_logo.svg`
(256 px, and 16 to 256 px in the `.ico`); render them again after changing the logo.

## Try it

The showcase page (every visual, light and dark), from the root of the `tgzr.core`
monorepo after `uv sync --all-packages`:

```bash
uv run python -m tgzr.edge.nice_brandings.example.demo   # http://127.0.0.1:8090
```

In a client: `tgzr.edge.nice_client` and its launcher are not in `tgzr.core` yet
(milestone M5). With the V2 launcher, run the client from a development home with
this package among the editables:

```bash
uv run tgzr.edge.launcher --home-dir ~/tgzr_home_dev --org <org URL> --client tgzr.edge.nice_client \
    --editable packages/tgzr.edge.nice_client --editable packages/tgzr.libs.nice \
    --editable packages/tgzr.edge.nice_brandings.example  # + the client's other unpublished siblings
```

For an org's members, the org deploys it like any client package: in its edge requirements.

Requires `tgzr.libs.nice` (`get_branding`, and the themes loading their fonts), provided by the client's venv.

## Tests

From the root of the `tgzr.core` monorepo:

```bash
uv run pytest packages/tgzr.edge.nice_brandings.example
```
