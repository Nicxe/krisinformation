"""Offline checks for the exact archive consumed by HACS and manual installs."""

import json
from pathlib import Path
import shutil
import tempfile
import unittest
from zipfile import ZipFile

from release_package import CARD, FILES, build, verify

VERSION = "3.0.0-beta.1"


class PackageTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.archive = self.root / "krisinformation.zip"
        self.component = self.root / "krisinformation"
        repo = Path(__file__).resolve().parents[1]
        shutil.copytree(
            repo / "custom_components/krisinformation",
            self.component,
            ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"),
        )

    def test_exact_runtime_files(self):
        original = (self.component / "manifest.json").read_bytes()
        (self.component / "local-note.md").write_text("private", encoding="utf-8")
        build(self.component, self.archive, VERSION)
        first = self.archive.read_bytes()
        with ZipFile(self.archive) as zf:
            self.assertEqual(len(zf.namelist()), len(FILES))
            self.assertIn("__init__.py", zf.namelist())
            self.assertEqual(json.loads(zf.read("manifest.json"))["version"], VERSION)
            self.assertEqual(
                json.loads(zf.read("manifest.json"))["categories"],
                ["weather_alerts.public_warnings"],
            )
            for name, size in (("brand/icon.png", 256), ("brand/icon@2x.png", 512)):
                image = zf.read(name)
                self.assertEqual(image, (self.component / name).read_bytes())
                self.assertEqual(image[:8], b"\x89PNG\r\n\x1a\n")
                self.assertEqual(image[16:24], size.to_bytes(4, "big") * 2)
            for name in (
                CARD,
                "strings.json",
                "translations/sv.json",
                "translations/en.json",
            ):
                self.assertEqual(zf.read(name), (self.component / name).read_bytes())
            self.assertFalse(
                any("test" in name or name.endswith(".md") for name in zf.namelist())
            )
        build(self.component, self.archive, VERSION)
        self.assertEqual(first, self.archive.read_bytes())
        self.assertEqual(original, (self.component / "manifest.json").read_bytes())

    def test_invalid_inputs_leave_previous_archive_intact(self):
        build(self.component, self.archive, "3.0.0")
        original = self.archive.read_bytes()
        for version in ("", "v3.0.0", "03.0.0", "3.0", "3.0.0-beta.", "3.0.0\n"):
            with self.subTest(version=version), self.assertRaises(ValueError):
                build(self.component, self.archive, version)
        unexpected = self.component / "new_platform.py"
        unexpected.touch()
        with self.assertRaises(ValueError):
            build(self.component, self.archive, VERSION)
        unexpected.unlink()
        (self.component / CARD).write_bytes(b"// incomplete")
        with self.assertRaises(ValueError):
            build(self.component, self.archive, VERSION)
        self.assertEqual(original, self.archive.read_bytes())

    def test_missing_or_linked_translation(self):
        translation = self.component / "translations/sv.json"
        translation.unlink()
        with self.assertRaises(ValueError):
            build(self.component, self.archive, VERSION)
        translation.symlink_to(self.component / "translations/en.json")
        with self.assertRaises(ValueError):
            build(self.component, self.archive, VERSION)

    def test_verify_rejects_mismatch_and_unexpected_paths(self):
        build(self.component, self.archive, VERSION)
        with self.assertRaises(ValueError):
            verify(self.component, self.archive, "3.0.0")
        module = self.component / "api.py"
        original = module.read_bytes()
        module.write_bytes(original + b"\n")
        with self.assertRaises(ValueError):
            verify(self.component, self.archive, VERSION)
        module.write_bytes(original)
        with ZipFile(self.archive, "a") as zf:
            zf.writestr("outer/manifest.json", b"{}")
        with self.assertRaises(ValueError):
            verify(self.component, self.archive, VERSION)


if __name__ == "__main__":
    unittest.main()
