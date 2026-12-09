"""The example scheme typed (V3-D64): <type>_<code> folders, checked with the test kit."""

from __future__ import annotations

from tgzr.edge.naming.typed import TypedScheme
from tgzr.libs.naming import DefaultScheme, FileSpec, load_schemes
from tgzr.libs.naming.testing import FakeTree, assert_round_trips


def test_types_tell_siblings_apart():
    tree = FakeTree()
    px = tree.add("project", "PX")
    ep01 = tree.add("episode", "EP01", px)
    shot = tree.add("shot", "SH010", ep01)
    asset = tree.add("asset", "SH010", ep01)  # the same code: one folder under default
    schemes = {"default": DefaultScheme, "typed": TypedScheme}
    assert tree.naming(schemes).check(px.id)
    tree.set_scheme(px.id, "typed")
    naming = tree.naming(schemes)
    assert naming.folder(shot.id) == "PX/episode_EP01/shot_SH010"
    assert naming.file(asset.id, FileSpec(name="model", version=2, ext="blend")) == (
        "PX/episode_EP01/asset_SH010/SH010-model-v002.blend"
    )
    assert naming.check(px.id) == []
    assert_round_trips(naming, [ep01, shot, asset], [FileSpec(name="model", version=2, ext="blend")], scenes=())


def test_installed_on_this_computer():
    assert load_schemes()["typed"] is TypedScheme
