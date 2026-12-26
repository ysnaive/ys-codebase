"""Dual-gate bundle sync verification between extension_src/ and assets/extension/."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import unittest

from dev.testing import LogicalTestFixture

_MOD_ROOT = Path(__file__).resolve().parent.parent
_EXT_SRC_DIR = _MOD_ROOT / "extension_src" / "src"
_ASSETS_EXT_DIR = _MOD_ROOT / "assets" / "extension"
_MAX_BUNDLE_BYTES = 200 * 1024


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class TestExtensionBundleSync(LogicalTestFixture):
    """Verify assets/extension/dist/extension.js stays in sync with extension_src/src/*.ts."""

    def test_bundle_manifest_matches_ts_sources_and_size_cap(self) -> None:
        dist_path = _ASSETS_EXT_DIR / "dist" / "extension.js"
        manifest_path = _ASSETS_EXT_DIR / "bundle_manifest.json"
        self.assertTrue(dist_path.is_file(), f"Missing precompiled extension bundle: {dist_path}")
        self.assertTrue(manifest_path.is_file(), f"Missing bundle manifest: {manifest_path}")

        dist_bytes = dist_path.read_bytes()
        self.assertGreater(len(dist_bytes), 0)
        self.assertLess(
            len(dist_bytes),
            _MAX_BUNDLE_BYTES,
            f"dist/extension.js ({len(dist_bytes)}B) exceeds 200 KiB limit",
        )

        bm = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(bm.get("protocol_version"), 1)
        self.assertEqual(bm.get("dist_sha256"), hashlib.sha256(dist_bytes).hexdigest())

        if not _EXT_SRC_DIR.is_dir():
            return  # Packaged release without extension_src/ skips source-tree hash diff

        actual_sources = {
            p.relative_to(_EXT_SRC_DIR).as_posix(): _sha256(p)
            for p in sorted(_EXT_SRC_DIR.rglob("*.ts"))
        }
        self.assertEqual(
            bm.get("sources"),
            actual_sources,
            "extension_src/src/*.ts drifted from assets/extension/bundle_manifest.json; run extension_src/build.mjs",
        )


if __name__ == "__main__":
    unittest.main()
