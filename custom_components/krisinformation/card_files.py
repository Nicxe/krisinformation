"""Prepare the local dashboard card in a single executor job."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import stat
from tempfile import NamedTemporaryFile

from .const import CARD_FILENAME, CARD_WWW_DIR

_CARD_REGISTRATION = re.compile(
    rb"""\bcustomElements\.define\s*\(\s*(['"])krisinformation-alert-card\1\s*,"""
)


@dataclass(frozen=True, slots=True)
class PreparedCard:
    """Verified bundle and cache key for resource registration."""

    source: Path
    cache_key: str
    created_www: bool


def _cache_key(root: Path, bundle: bytes) -> str:
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    version = manifest.get("version") if isinstance(manifest, dict) else None
    if not isinstance(version, str) or not re.fullmatch(
        r"[0-9]+\.[0-9]+\.[0-9]+(?:[a-zA-Z+-][a-zA-Z0-9.+-]*)?", version
    ):
        raise ValueError("Invalid card manifest version")
    suffix = int.from_bytes(hashlib.sha256(bundle).digest()[:8], "big")
    return f"{version}-{suffix}"


def _destination_identity(target: Path) -> tuple[int, int, int, int] | None:
    """Refuse symlinks, including dangling links, and other special files."""
    try:
        info = target.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("Card destination is not a regular file")
    return info.st_dev, info.st_ino, info.st_size, info.st_ctime_ns


def _install(target: Path, bundle: bytes) -> None:
    identity = _destination_identity(target)
    if identity is not None:
        previous = target.read_bytes()
        if previous == bundle:
            return
        if not _CARD_REGISTRATION.search(previous):
            raise ValueError("Card destination contains an unmanaged file")

    temporary = NamedTemporaryFile(
        dir=target.parent, prefix=f".{target.name}.", suffix=".tmp", delete=False
    )
    path = Path(temporary.name)
    try:
        with temporary:
            temporary.write(bundle)
        if _destination_identity(target) != identity:
            raise ValueError("Card destination changed during installation")
        path.replace(target)
    finally:
        path.unlink(missing_ok=True)


def prepare_card(target: Path) -> PreparedCard:
    """Validate all inputs before creating www or replacing a managed card."""
    root = Path(__file__).resolve().parent
    source = root / CARD_WWW_DIR / CARD_FILENAME
    if not stat.S_ISREG(source.stat().st_mode):
        raise ValueError("Bundled card is not a regular file")
    bundle = source.read_bytes()
    if not _CARD_REGISTRATION.search(bundle):
        raise ValueError("Bundled card is empty or missing its registration")
    cache_key = _cache_key(root, bundle)
    created_www = not target.parent.is_dir()
    if created_www:
        target.parent.mkdir(parents=True, exist_ok=True)
    _install(target, bundle)
    return PreparedCard(source, cache_key, created_www)
