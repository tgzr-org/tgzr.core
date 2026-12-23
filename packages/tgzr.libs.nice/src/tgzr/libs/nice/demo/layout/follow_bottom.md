## Keep a scroll area at its bottom

`FollowBottom` goes in a `ui.scroll_area`, after the content. The area starts at the bottom and
stays there while the content grows or the area resizes: new rows, images that load after
they are drawn, an area that was hidden. It all happens in the browser, after layout, so it is
never a frame too early.

```python
from nicegui import ui
from tgzr.libs.nice.layout.follow_bottom import FollowBottom

with ui.scroll_area():
    rows()  # a refreshable: FollowBottom stays after it
    follow = FollowBottom()

follow.stick()  # to the bottom, and follow again (a conversation opened, one's own message)
follow.release()  # stop following (before scrolling to an older message)
```

When the reader scrolls up, it stops following; scrolling back to the bottom (within 40 px)
follows again. Call `release()` before scrolling to something else yourself, or a late image
could pull the view back down.
