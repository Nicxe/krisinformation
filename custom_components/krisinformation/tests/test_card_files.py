"""Verify bundled card preparation in isolated directories."""

from __future__ import annotations

import os
from pathlib import Path
import re

import pytest

from custom_components.krisinformation import card_files
from custom_components.krisinformation.const import CARD_FILENAME

_CURRENT = b'customElements.define("krisinformation-alert-card",Card);'
_LEGACY = (
    b"customElements.define('krisinformation-alert-card', KrisinformationAlertCard);"
)


def test_shipped_card_registers_and_updates_a_legacy_install(tmp_path: Path) -> None:
    """Keep the bundled registration compatible with future automatic upgrades."""
    target = tmp_path / CARD_FILENAME
    target.write_bytes(_LEGACY)
    prepared = card_files.prepare_card(target)
    assert prepared.source.is_absolute()
    assert target.read_bytes() == prepared.source.read_bytes()


@pytest.fixture
def paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    root = tmp_path / "component"
    source = root / "www" / CARD_FILENAME
    source.parent.mkdir(parents=True)
    source.write_bytes(_CURRENT)
    (root / "manifest.json").write_text('{"version":"2.6.0-beta.1"}')
    monkeypatch.setattr(card_files, "__file__", str(root / "card_files.py"))
    return source, tmp_path / "config" / "www" / CARD_FILENAME


def test_install_and_cache_by_content(paths) -> None:
    """Unchanged bytes skip writes, including after a file timestamp change."""
    source, target = paths
    first = card_files.prepare_card(target)
    assert first.created_www
    assert first.source == source.resolve()
    assert re.fullmatch(r"2\.6\.0-beta\.1-[0-9]+", first.cache_key)
    assert target.read_bytes() == _CURRENT

    installed = target.stat()
    os.utime(source, (1000, 1000))
    second = card_files.prepare_card(target)
    assert not second.created_www
    assert second.cache_key == first.cache_key
    assert target.stat().st_ino == installed.st_ino
    assert target.stat().st_mtime_ns == installed.st_mtime_ns

    source.write_bytes(_CURRENT + b"\n// updated")
    os.utime(source, (1000, 1000))
    assert card_files.prepare_card(target).cache_key != second.cache_key
    assert target.read_bytes() == source.read_bytes()


def test_update_legacy_card_preserves_neighbor_files(paths) -> None:
    source, target = paths
    target.parent.mkdir(parents=True)
    target.write_bytes(_LEGACY)
    neighbor = target.with_suffix(".js.tmp")
    neighbor.write_bytes(b"other file")
    assert not card_files.prepare_card(target).created_www
    assert target.read_bytes() == source.read_bytes()
    assert neighbor.read_bytes() == b"other file"


@pytest.mark.parametrize("data", [None, b"", b" \n", b"unrelated script"])
def test_missing_or_invalid_bundle_never_creates_target(paths, data) -> None:
    source, target = paths
    if data is None:
        source.unlink()
    else:
        source.write_bytes(data)
    with pytest.raises((OSError, ValueError)):
        card_files.prepare_card(target)
    assert not target.parent.exists()


@pytest.mark.parametrize("manifest", ["{", "[]", "{}", '{"version":"2?query"}'])
def test_invalid_manifest_preserves_installed_card(paths, manifest) -> None:
    source, target = paths
    (source.parent.parent / "manifest.json").write_text(manifest)
    target.parent.mkdir(parents=True)
    target.write_bytes(_LEGACY)
    with pytest.raises(ValueError):
        card_files.prepare_card(target)
    assert target.read_bytes() == _LEGACY


def test_preserve_unmanaged_destination(paths) -> None:
    _, target = paths
    target.parent.mkdir(parents=True)
    other = b"import './krisinformation-alert-card.js';"
    target.write_bytes(other)
    with pytest.raises(ValueError):
        card_files.prepare_card(target)
    assert target.read_bytes() == other


@pytest.mark.parametrize("dangling", [False, True])
def test_preserve_symlink_and_referent(paths, dangling) -> None:
    _, target = paths
    target.parent.mkdir(parents=True)
    referent = target.parent / "elsewhere.js"
    if not dangling:
        referent.write_bytes(_LEGACY)
    target.symlink_to(referent)
    with pytest.raises(ValueError):
        card_files.prepare_card(target)
    assert target.is_symlink()
    if dangling:
        assert not referent.exists()
    else:
        assert referent.read_bytes() == _LEGACY


def test_failed_replacement_preserves_old_card_and_cleans_up(
    paths, monkeypatch
) -> None:
    source, target = paths
    target.parent.mkdir(parents=True)
    target.write_bytes(_LEGACY)

    def deny_replace(temporary: Path, destination: Path) -> None:
        assert destination == target
        assert temporary.parent == target.parent
        assert temporary.read_bytes() == source.read_bytes()
        raise PermissionError

    monkeypatch.setattr(Path, "replace", deny_replace)
    with pytest.raises(PermissionError):
        card_files.prepare_card(target)
    assert target.read_bytes() == _LEGACY
    assert list(target.parent.iterdir()) == [target]


def test_concurrent_user_edit_is_preserved(paths, monkeypatch) -> None:
    _, target = paths
    target.parent.mkdir(parents=True)
    target.write_bytes(_LEGACY)
    create_temp = card_files.NamedTemporaryFile

    def concurrent_edit(**kwargs):
        target.write_bytes(b"edited by user")
        return create_temp(**kwargs)

    monkeypatch.setattr(card_files, "NamedTemporaryFile", concurrent_edit)
    with pytest.raises(ValueError):
        card_files.prepare_card(target)
    assert target.read_bytes() == b"edited by user"
    assert list(target.parent.iterdir()) == [target]
