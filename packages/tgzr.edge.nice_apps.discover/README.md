# tgzr.edge.nice_apps.discover

**Discover TGZR**: interactive story decks that present TGZR. A NiceApp (client API 3), and
also a standalone web page for people who have not installed TGZR yet.

Each story is a slide deck: the stories page lists them (title, who it is for, how long), a
story's page shows it slide by slide on a 16:9 stage scaled to the screen.

| Keys | |
|---|---|
| → Space PageDown, or a click on the right two thirds | next step, then next slide |
| ← Shift+Space PageUp, or a click on the left third | back |
| Home / End | first / last slide |
| F, or the button at the top right | present: fullscreen, without the header and drawers |
| Escape | stop presenting |
| B or `.` | black screen (again to come back) |
| N | speaker notes and outline, beside the slide |

The button with the grid icon, at the top right, goes back to the stories.

Presentation remotes send PageDown / PageUp: they work. The slide number is in the URL
(`?slide=N`), so a reload comes back to it. In the TGZR desktop, presenting makes the window
fullscreen and hides the org rail.

The stories:

- **intro** (Discover TGZR): a five minute introduction for everyone;
- **artists**, **managers** (production managers), **devs** (developers and TDs), **it** and
  **indie** (small teams and communities): one user journey each, three to four minutes;
- **overview** (TGZR Tech Overview): how TGZR works on one schema that grows slide after slide
  (Alice's and Bob's workstations, the cloud), framed chapter by chapter: the org, TGZR, what
  members share, automation. Hover or click a part of the schema for its connections and what it
  is; a step can open a part for presenting with a remote. Its world (parts and links) is
  `overview/world.py`, the schema `overview/schema.py`;
- **deepdive** (TGZR Tech Deep Dive): every concept in nine chapters, from installing TGZR down to
  the event store: how it is used, how it is built, how developers use it. Diagrams explain their
  boxes on hover; the speaker notes (N) carry the details. Its chapters are modules (`ch1` ...
  `ch9`) and `dkit.py` has its slide parts (chapter dividers, concept columns, code boxes, diagrams).

## Standalone

Without TGZR (the packages are on the TGZR index):

```sh
uvx --index https://pi.public.tgzr.net/tgzr/beta --from "tgzr.edge.nice_apps.discover[standalone]" tgzr-discover
```

In the workspace: `uv run --with nicegui tgzr-discover` (`--port`, `--no-show`, `--host`).

## Writing a story

A story is a folder under `stories/`: `story.py` defines `STORY`, a `Story` of `Slide`s (title,
speaker notes, number of steps, a `render(s: SlideContext)` function), and `symbols/` holds
the story's own SVG symbols. Add it to `STORIES` in `stories/__init__.py`. `stories/kit.py` has
the parts the stories share: cover, tagline, listing, message cards, a before/after comparison,
a row of steps, the closing slide.

A slide is built in a 1920 x 1080 frame: `s.title()`, `s.text()`, `s.symbol()`, `s.logo()`,
`s.icon()`, `s.image()`, `s.art()` (free SVG), and `s.box()` for any NiceGUI elements (interactive by default: clicks in
it do not change the slide). `step=N` reveals an element at the slide's step N (`s.reveal(el, N)` for an element inside a box).

Symbols: one `.svg` file per symbol. The shared bank is `symbols/` (`s.symbol("person", ...)`);
a story's own are named `<story id>.<file stem>` (`s.symbol(".plug", ...)` from the intro).
Draw them with `currentColor` and the theme's colors (`var(--q-primary)`,
`var(--q-accent)`...), never fixed colors, and without `id` attributes: they then follow
every theme, light or dark.

The deck engine (`deck/`) does not use the TGZR client: the app's pages give it a host
that hides the shell while presenting; the standalone page gives it one that does nothing.
