"""The NiceApp and its pages: the stories (``/apps/discover``) and one story
(``/apps/discover/<story id>?slide=N``)."""

from __future__ import annotations

from nicegui import Client
from tgzr.edge.nice_client.address import push_address
from tgzr.edge.nice_client.apps import NiceApp, Panel, ShellLayout

from .views import parse_slide, stories_page, story_page

app = NiceApp(
    "discover",
    title="Discover TGZR",
    description="Interactive stories that present TGZR: press F to present.",
    icon="slideshow",
    client_api=">=4,<5",  # 3: app.context.set_presenting
    # The deck needs the width; the only drawer page is the stories (its toggle stays).
    layout=ShellLayout(left_drawer=Panel(open=False)),
)


class ClientHost:
    """The deck in the client's shell: presenting hides the header and drawers."""

    fills_window = False

    def set_presenting(self, on: bool) -> None:
        app.context.set_presenting(on)

    def url(self, path: str) -> str:
        return app.url(path)

    def replace_address(self, client: Client, url: str) -> None:
        push_address(url, replace=True, client=client)


@app.page("/", title="Stories")
def stories() -> None:
    stories_page(ClientHost())


@app.page("/{story_id}")
def story(story_id: str, slide: str = "1") -> None:
    story_page(ClientHost(), story_id, parse_slide(slide))
