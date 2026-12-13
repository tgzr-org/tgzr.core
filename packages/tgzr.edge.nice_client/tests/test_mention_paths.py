"""Entity suggestions' paths (V3-D72): each ancestor read once for all the results."""

from __future__ import annotations

from typing import Any

from tgzr.edge.nice_client.mentions import LIMIT, entity_suggestions
from tgzr.orgs.contract.builtins import entities
from tgzr.orgs.contract.builtins.entities import EntityRow


def row(i: str, code: str, path: str, name: str = "") -> EntityRow:
    return EntityRow(
        id=i, type="asset", code=code, name=name, parent_id=None, path=path, depth=0, status="", archived=False
    )


class Session:
    def __init__(self, rows: dict[str, EntityRow], hidden: set[str] = frozenset()) -> None:
        self.rows, self.hidden, self.asked = rows, hidden, []

    def q(self, ref: Any, params: Any) -> Any:
        assert ref.name == entities.get_entity.name
        self.asked.append(params["id"])
        if params["id"] in self.hidden:
            raise PermissionError("not readable")
        return self.rows[params["id"]]


def test_fifty_results_read_each_ancestor_once():
    assert LIMIT == 50
    projects = {f"p{n}": row(f"p{n}", f"proj{n}", f"/p{n}") for n in range(3)}
    chars = {f"c{n}": row(f"c{n}", "chars", f"/p{n}/c{n}") for n in range(3)}
    results = [row(f"b{n}", f"bob{n}", f"/p{n % 3}/c{n % 3}/b{n}", name="Bob") for n in range(50)]
    session = Session({**projects, **chars})
    found = entity_suggestions(session, results)
    assert sorted(session.asked) == sorted([*projects, *chars])  # 6 reads, not 50 paths
    assert (found[4].id, found[4].label, found[4].detail) == ("entity:b4", "proj1 / chars / bob4", "Bob")


def test_an_unreadable_ancestor_is_left_out():
    session = Session({"p": row("p", "PX", "/p")}, hidden={"c"})
    (found,) = entity_suggestions(session, [row("b", "bob", "/p/c/b")])
    assert found.label == "PX / bob"
