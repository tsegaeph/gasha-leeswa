"""Every module in the project must import."""

import importlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PACKAGES = ["engine", "gasha", "zebegna", "shared", "training", "mock_dashboard"]
MODULES = sorted(
    ".".join(p.relative_to(ROOT).with_suffix("").parts).removesuffix(".__init__")
    for pkg in PACKAGES
    for p in (ROOT / pkg).rglob("*.py")
)


def test_found_modules():
    assert "engine.classify" in MODULES and "gasha.main" in MODULES


@pytest.mark.parametrize("name", MODULES)
def test_import(name):
    importlib.import_module(name)


def test_start_text_from_content():
    from shared.content import text

    assert text("commands.start", "en") == "Recipe menu"
    assert text("summary.header", "en", n=2).endswith("2 message(s):")


def test_missing_token_exits(monkeypatch, tmp_path):
    from shared.botutil import require_token

    monkeypatch.delenv("GASHA_TOKEN", raising=False)
    with pytest.raises(SystemExit) as exc:
        require_token("GASHA_TOKEN", "Gasha", env_path=tmp_path / ".env")
    assert "GASHA_TOKEN is not set" in str(exc.value)
