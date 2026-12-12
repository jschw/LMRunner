import json
import os
import tempfile
import unittest
from pathlib import Path

from lmrunner.model_store import ModelStore


class ModelStoreTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)

    def test_legacy_migrates_once_and_remains_untouched(self):
        legacy = self.directory / "llm_config.json"
        original = '[{"name":"Local","model":"mine.gguf"}]'
        legacy.write_text(original)
        self.assertEqual(ModelStore(self.directory).get("Local")["model"], "mine.gguf")
        legacy.write_text('[{"name":"Other"}]')
        self.assertIsNone(ModelStore(self.directory).get("Other"))

    def test_invalid_legacy_and_import_batches_write_nothing_partial(self):
        legacy = self.directory / "llm_config.json"
        legacy.write_text(json.dumps([{"name": "Good"}, {"name": ""}]))
        with self.assertRaises(ValueError):
            ModelStore(self.directory)
        self.assertFalse((self.directory / "models.sqlite3").exists())
        legacy.unlink()
        store = ModelStore(self.directory)
        with self.assertRaises(ValueError):
            store.import_models([{"name": "Good"}, {"name": ""}])
        self.assertEqual(store.list_models(), [])

    def test_catalog_replaces_only_selected_record(self):
        store = ModelStore(self.directory)
        store.save({"name": "Local", "model": "mine.gguf", "port": "4000"})
        store.save({"name": "Other", "model": "keep.gguf"})
        self.assertEqual(store.import_models([{"name": "Local", "hf-repo": "remote"}]), 1)
        self.assertEqual(store.get("Local"), {"name": "Local", "hf-repo": "remote"})
        self.assertEqual(store.get("Other")["model"], "keep.gguf")

    @unittest.skipUnless(os.name == "posix", "POSIX permissions")
    def test_database_with_api_key_is_private(self):
        store = ModelStore(self.directory)
        store.save({"name": "Local", "api-key": "secret"})
        self.assertEqual(store.db_path.stat().st_mode & 0o077, 0)


if __name__ == "__main__":
    unittest.main()
