## What it is for

Festive effects for a moment worth celebrating: a first sign-in, a finished checklist, a delivered shot.
One `Juice` per page draws the particles on a canvas over the whole window (above dialogs, under
notifications) and springs the page's own elements. Nothing it draws takes a click, so the page stays usable
while an effect plays.

- **Full effects**: `fireworks()`, `poppers()`, `wave(origin, targets)` (each target hops and shines as a
  ring spreads from `origin`, then stars fall from it).
- **Small effects** for a tick or a click: `burst(element, "sparks" | "stars" | "popper")`, `bounce(element)`
  (squash and stretch), `hop(element)` (jump and shine), `squash(element)` (the wind-up before an effect).

With reduced motion (the system's setting, unless `reduced` is set) every effect is a short glow.

## Usage

```python
from nicegui import ui
from tgzr.libs.nice.tools.juice import juice


def done(e):
    if e.value:
        juice().bounce(box)
        juice().burst(box, "sparks")


box = ui.checkbox("Shot approved", on_change=done)
ui.button("Celebrate", on_click=lambda: juice().fireworks())
```

`juice()` returns the page's one, made on first use. Combine effects freely: `squash(clock)`, then
`wave(clock, "[data-tile]")` and `fireworks()` is the home screen's welcome.

## Notes

- Effects are meant to be rare: keep them for moments, not for every click.
- Drawing stays cheap (cached glows, batched sparks, a particle budget); an effect keeps real time even when
  frames are slow, so replays never pile up.
