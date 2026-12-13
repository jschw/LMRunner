import json
import os
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from lmrunner.model_store import ModelStore, load_catalog


class ModelStoreTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.path = self.directory / "llm_config.json"

    def test_absent_json_starts_empty_and_ignores_sqlite(self):
        database = self.directory / "models.sqlite3"
        database.write_bytes(b"do not touch")
        store = ModelStore(self.directory)
        self.assertEqual(store.config_path, self.path)
        self.assertEqual(store.list_models(), [])
        self.assertEqual(database.read_bytes(), b"do not touch")
        self.assertFalse(self.path.exists())

    def test_manual_json_edits_are_visible_with_all_parameters(self):
        store = ModelStore(self.directory)
        self.path.write_text('[{"name":"Local","ctx-size":"32768","custom-option":"yes"}]')
        self.assertEqual(store.get("Local")["custom-option"], "yes")
        self.path.write_text('[{"name":"Other","threads":"4"}]')
        self.assertEqual(store.list_models(), [{"name": "Other", "threads": "4"}])

    def test_save_delete_and_rename_persist_as_json(self):
        store = ModelStore(self.directory)
        store.save({"name": "Local", "ctx-size": "8192"})
        self.assertEqual(json.loads(self.path.read_text()), [{"name": "Local", "ctx-size": "8192"}])
        self.assertTrue(store.rename("Local", "Renamed"))
        self.assertIsNone(ModelStore(self.directory).get("Local"))
        self.assertEqual(ModelStore(self.directory).get("Renamed")["ctx-size"], "8192")
        self.assertTrue(store.delete("Renamed"))
        self.assertEqual(json.loads(self.path.read_text()), [])

    def test_catalog_replaces_only_selected_record(self):
        store = ModelStore(self.directory)
        store.save({"name": "Local", "model": "mine.gguf", "port": "4000"})
        store.save({"name": "Other", "model": "keep.gguf"})
        self.assertEqual(store.import_models([{"name": "Local", "hf-repo": "remote"}]), 1)
        self.assertEqual(store.get("Local"), {"name": "Local", "hf-repo": "remote"})
        self.assertEqual(store.get("Other")["model"], "keep.gguf")

    def test_catalog_download_validates_before_selected_import(self):
        store = ModelStore(self.directory)
        store.import_models([{"name": "Keep", "port": "9"}, {"name": "Replace", "port": "1"}])
        with patch("urllib.request.urlopen", return_value=BytesIO(
            b'[{"name":"Replace","port":"2"},{"name":"New","port":"3"}]'
        )) as fetch:
            catalog = load_catalog()
        self.assertIn("raw.githubusercontent.com/jschw/LMRunner/main/", fetch.call_args.args[0])
        self.assertEqual(store.get("Replace")["port"], "1")
        store.import_models([catalog[0]])
        self.assertEqual(store.get("Replace")["port"], "2")
        self.assertEqual(store.get("Keep")["port"], "9")
        self.assertIsNone(store.get("New"))

    def test_catalog_download_failure_does_not_touch_config(self):
        store = ModelStore(self.directory)
        store.save({"name": "Keep"})
        before = self.path.read_bytes()
        for body in (b'{"bad":true}', b'[{"name":"A"},{"name":"A"}]', b'[' + b'x' * (2 * 1024 * 1024 + 1)):
            with self.subTest(body=body[:20]), patch("urllib.request.urlopen", return_value=BytesIO(body)):
                with self.assertRaises(ValueError):
                    load_catalog()
                self.assertEqual(self.path.read_bytes(), before)
        with patch("urllib.request.urlopen", side_effect=OSError("offline")):
            with self.assertRaises(OSError):
                load_catalog()
        self.assertEqual(self.path.read_bytes(), before)

    def test_invalid_json_or_duplicate_names_are_rejected_without_rewrite(self):
        store = ModelStore(self.directory)
        for text in ("not json", '[{"name":"Local"},{"name":"Local"}]'):
            with self.subTest(text=text):
                self.path.write_text(text)
                with self.assertRaises(ValueError):
                    store.save({"name": "Other"})
                self.assertEqual(self.path.read_text(), text)

    def test_invalid_import_batch_does_not_change_json(self):
        store = ModelStore(self.directory)
        store.save({"name": "Local"})
        original = self.path.read_bytes()
        with self.assertRaises(ValueError):
            store.import_models([{"name": "Other"}, {"name": ""}])
        self.assertEqual(self.path.read_bytes(), original)

    def test_failed_replacement_leaves_existing_json_intact(self):
        store = ModelStore(self.directory)
        store.save({"name": "Local"})
        original = self.path.read_bytes()
        with patch("lmrunner.model_store.os.replace", side_effect=OSError("disk error")):
            with self.assertRaises(OSError):
                store.save({"name": "Other"})
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(sorted(p.name for p in self.directory.iterdir()), ["llm_config.json"])

    @unittest.skipUnless(os.name == "posix", "POSIX permissions")
    def test_json_with_api_key_is_private_after_rewrite(self):
        self.path.write_text('[{"name":"Local","api-key":"secret"}]')
        self.path.chmod(0o644)
        store = ModelStore(self.directory)
        store.save({"name": "Other"})
        self.assertEqual(self.path.stat().st_mode & 0o077, 0)

    @unittest.skipUnless(os.name == "posix", "POSIX permissions")
    def test_existing_json_with_api_key_is_private_on_read(self):
        self.path.write_text('[{"name":"Local","api-key":"secret"}]')
        self.path.chmod(0o644)
        self.assertEqual(ModelStore(self.directory).get("Local")["api-key"], "secret")
        self.assertEqual(self.path.stat().st_mode & 0o077, 0)


if __name__ == "__main__":
    unittest.main()
