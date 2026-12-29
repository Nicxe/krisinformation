"""Build or verify the flat Krisinformation HACS release without changing the source."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import stat
from tempfile import NamedTemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components/krisinformation"
ARCHIVE = COMPONENT.with_suffix(".zip")
CARD = "www/krisinformation-alert-card.js"
FILES = (
    "__init__.py",
    "api.py",
    "binary_sensor.py",
    "brand/icon.png",
    "brand/icon@2x.png",
    "card_files.py",
    "card_health.py",
    "config_flow.py",
    "const.py",
    "content_revision.py",
    "coordinator.py",
    "diagnostics.py",
    "event_tracker.py",
    "frontend.py",
    "health.py",
    "helpers.py",
    "manifest.json",
    "models.py",
    "municipalities.py",
    "retry.py",
    "revision_history.py",
    "runtime_data.py",
    "sensor.py",
    "strings.json",
    "translations/en.json",
    "translations/sv.json",
    "vma.py",
    CARD,
)
NUMBER = r"(?:0|[1-9][0-9]*)"
VERSION = re.compile(rf"{NUMBER}\.{NUMBER}\.{NUMBER}(?:-(?:beta|dev)\.{NUMBER})?")


def payload(component: Path, version: str) -> dict[str, bytes]:
    """Fail closed on missing runtime files or a new module omitted from the list."""
    if not VERSION.fullmatch(version):
        raise ValueError(f"Unexpected release version {version!r}")
    candidates = {
        file.relative_to(component).as_posix()
        for file in component.rglob("*")
        if file.suffix in {".js", ".json", ".png", ".py"}
        and file.relative_to(component).parts[0] != "tests"
        and not any(part.startswith(".") for part in file.relative_to(component).parts)
    }
    if candidates != set(FILES):
        raise ValueError(
            f"Review the runtime file list: {sorted(candidates ^ set(FILES))}"
        )

    files = {}
    for name in FILES:
        path = component / name
        if not path.is_file() or path.is_symlink() or path.parent.is_symlink():
            raise ValueError(f"Expected a regular file: {name}")
        content = path.read_bytes()
        if not content.strip():
            raise ValueError(f"Empty runtime file: {name}")
        if name.endswith(".json"):
            data = json.loads(content)
            if not isinstance(data, dict) or not data:
                raise ValueError(f"Invalid JSON object: {name}")
            if name == "manifest.json":
                if data.get("domain") != "krisinformation":
                    raise ValueError("Unexpected integration domain")
                data["version"] = version
                content = (
                    json.dumps(data, ensure_ascii=False, indent=2) + "\n"
                ).encode()
        elif name == CARD and not re.search(
            rb"""\bcustomElements\.define\s*\(\s*(['"])krisinformation-alert-card\1\s*,""",
            content,
        ):
            raise ValueError("Missing card registration")
        files[name] = content
    return files


def verify(component: Path, archive: Path, version: str) -> str:
    """Check all member names, regular file types, CRC and exact runtime bytes."""
    expected = payload(component, version)
    with ZipFile(archive) as zf:
        if sorted(zf.namelist()) != sorted(FILES):
            raise ValueError("Unexpected, missing or duplicate archive entries")
        for entry in zf.infolist():
            content = expected[entry.filename]
            if (
                not stat.S_ISREG(entry.external_attr >> 16)
                or entry.file_size != len(content)
                or zf.read(entry) != content
            ):
                raise ValueError(f"Incorrect packaged file: {entry.filename}")
    return hashlib.sha256(archive.read_bytes()).hexdigest()


def build(component: Path, archive: Path, version: str) -> str:
    """Replace the output only after reading back a complete, verified archive."""
    files = payload(component, version)
    with NamedTemporaryFile(dir=archive.parent, delete=False) as handle:
        temporary = Path(handle.name)
    try:
        with ZipFile(temporary, "w") as zf:
            for name, content in files.items():
                entry = ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                entry.create_system = 3
                entry.external_attr = (stat.S_IFREG | 0o644) << 16
                zf.writestr(entry, content, compress_type=ZIP_DEFLATED)
        digest = verify(component, temporary, version)
        temporary.replace(archive)
        return digest
    finally:
        temporary.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version")
    parser.add_argument("--archive", type=Path, default=ARCHIVE)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    hacs = json.loads((ROOT / "hacs.json").read_bytes())
    if hacs.get("zip_release") is not True or hacs.get("filename") != ARCHIVE.name:
        raise ValueError("The HACS asset name or ZIP setting has changed")
    operation = verify if args.verify_only else build
    digest = operation(COMPONENT, args.archive, args.version)
    print(f"Verified {len(FILES)} runtime files for {args.version}")
    print(f"{digest}  {args.archive.name}")


if __name__ == "__main__":
    main()
