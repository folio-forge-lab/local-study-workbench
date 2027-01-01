# -*- coding: utf-8 -*-
"""catalog 与官方包源一致性门禁：防止 registry/catalog.json 再次漂移。"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from src.plugins.catalog import load_catalog  # noqa: E402

SYNC_FIELDS = ("id", "version", "host_api", "name", "description")


class CatalogSyncTests(unittest.TestCase):
    def test_official_entries_match_bundle_manifests(self) -> None:
        catalog = load_catalog()
        official = [entry for entry in catalog["plugins"]
                    if entry["source_type"] == "official"]
        self.assertTrue(official)
        for entry in official:
            bundle_manifest = ROOT / entry["bundle_path"] / "plugin.json"
            self.assertTrue(bundle_manifest.is_file(), bundle_manifest)
            manifest = json.loads(
                bundle_manifest.read_text(encoding="utf-8-sig"))
            for key in SYNC_FIELDS:
                self.assertEqual(
                    str(entry.get(key, "")), str(manifest.get(key, "")),
                    f"catalog 与包源漂移：{entry['id']}.{key}")

    def test_every_bundle_has_catalog_entry(self) -> None:
        catalog = load_catalog()
        listed = {entry["id"] for entry in catalog["plugins"]
                  if entry["source_type"] == "official"}
        bundles = {child.name for child in
                   (ROOT / "registry" / "bundles").iterdir()
                   if child.is_dir() and (child / "plugin.json").is_file()}
        self.assertEqual(listed, bundles)


if __name__ == "__main__":
    unittest.main()