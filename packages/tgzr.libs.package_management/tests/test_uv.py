from pathlib import Path

import pytest
from tgzr.libs.package_management import UvNotFound, uv_executable
from tgzr.libs.package_management import uv as uv_mod


def test_explicit_env_wins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = tmp_path / "uv"
    fake.write_text("")
    monkeypatch.setenv("TGZR_UV", str(fake))
    monkeypatch.setattr(uv_mod, "_bundled_uv", lambda: "/bundled/uv")
    assert uv_executable() == str(fake)


def test_explicit_env_missing_is_an_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TGZR_UV", str(tmp_path / "nope"))
    with pytest.raises(UvNotFound, match="TGZR_UV"):
        uv_executable()


def test_bundled_before_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TGZR_UV", raising=False)
    monkeypatch.setattr(uv_mod, "_bundled_uv", lambda: "/bundled/uv")
    monkeypatch.setattr(uv_mod.shutil, "which", lambda name: "/on/path/uv")
    assert uv_executable() == "/bundled/uv"


def test_path_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TGZR_UV", raising=False)
    monkeypatch.setattr(uv_mod, "_bundled_uv", lambda: None)
    monkeypatch.setattr(uv_mod.shutil, "which", lambda name: "/on/path/uv")
    assert uv_executable() == "/on/path/uv"


def test_not_found_names_every_option(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TGZR_UV", raising=False)
    monkeypatch.setattr(uv_mod, "_bundled_uv", lambda: None)
    monkeypatch.setattr(uv_mod.shutil, "which", lambda name: None)
    with pytest.raises(UvNotFound, match="TGZR_UV.*'uv' package.*PATH"):
        uv_executable()


def test_bundled_uv_is_found() -> None:
    # uv is a dependency of this package, so its binary is installed beside it.
    found = uv_mod._bundled_uv()
    assert found is not None and Path(found).is_file()
