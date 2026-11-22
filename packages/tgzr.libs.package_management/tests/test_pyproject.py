"""pyproject.toml model and hand-edit-preserving writes."""

from __future__ import annotations

import tomllib

from tgzr.libs.package_management.pyproject import Index, Project, PyProject, Source, dump

HAND_WRITTEN = """\
# The client venv.
[project]
name = "client"
version = "0"
requires-python = "==3.12.*"
dependencies = [
    "a>=1",
    "b",  # needed by a's plugin
    "d",
]

[tool.other]
keep = 1  # not ours

[tool.uv]
package = false
find-links = ["/wheels"]

[[tool.uv.index]]
url = "https://first"

[tool.uv.sources]
x = { path = "/src/x", editable = true }
"""


def test_new_file():
    pp = PyProject(project=Project(name="client", dependencies=["a>=1", "b"]))
    pp.uv.package = False
    pp.uv.index = [Index(url="https://a"), Index(url="https://b", default=True)]
    pp.uv.sources = {"x": Source(path="/p", editable=True)}
    pp.uv.find_links = ["/w"]
    text = dump(pp)
    data = tomllib.loads(text)
    assert data["project"] == {"name": "client", "dependencies": ["a>=1", "b"]}
    assert data["tool"]["uv"] == {
        "package": False,
        "find-links": ["/w"],
        "index": [{"url": "https://a"}, {"url": "https://b", "default": True}],
        "sources": {"x": {"path": "/p", "editable": True}},
    }
    assert "x = {path" in text  # sources are inline tables
    assert "[tool]" not in text  # no empty super-table header
    assert PyProject.parse(text) == pp


def test_parse_typed_and_extra():
    pp = PyProject.parse(HAND_WRITTEN)
    assert pp.project.requires_python == "==3.12.*"
    assert pp.uv.find_links == ["/wheels"]
    assert pp.uv.sources["x"].editable is True
    assert pp.tool.model_extra == {"other": {"keep": 1}}


def test_unchanged_round_trip_is_identical():
    assert dump(PyProject.parse(HAND_WRITTEN), HAND_WRITTEN) == HAND_WRITTEN


def test_edits_keep_comments_and_unknown_tables():
    pp = PyProject.parse(HAND_WRITTEN)
    pp.project.dependencies = ["a>=1", "b", "c"]  # d removed, c added
    pp.uv.index.append(Index(url="https://second", default=True))
    text = dump(pp, HAND_WRITTEN)
    assert "# The client venv." in text
    assert '"b",  # needed by a\'s plugin' in text
    assert "keep = 1  # not ours" in text
    data = tomllib.loads(text)
    assert data["project"]["dependencies"] == ["a>=1", "b", "c"]
    assert [i["url"] for i in data["tool"]["uv"]["index"]] == ["https://first", "https://second"]


def test_removed_keys_and_empty_values():
    pp = PyProject.parse(HAND_WRITTEN)
    pp.uv.find_links = []  # present in the file: kept, empty
    pp.uv.sources = {}
    pp.tool.__pydantic_extra__.pop("other")
    data = tomllib.loads(dump(pp, HAND_WRITTEN))
    assert data["tool"]["uv"]["find-links"] == []
    assert "other" not in data["tool"]
    # a new empty value is not written
    assert "optional-dependencies" not in data["project"]
