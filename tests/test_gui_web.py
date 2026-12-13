import http.client
from html.parser import HTMLParser
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from lmrunner.lm_runner_core import LMRunner
from lmrunner.gui_web import start_web


class ViewParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.sections = {}
        self.links = []
        self.ids = set()
        self.text = []
        self.language = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "html":
            self.language = attrs.get("lang")
        self.ids.add(attrs.get("id"))
        if tag == "section":
            self.sections[attrs.get("id")] = attrs
        if tag == "a" and attrs.get("href", "").startswith("#"):
            self.links.append(attrs["href"])

    def handle_data(self, data):
        self.text.append(data)


class WebTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        home = patch.dict(os.environ, {"HOME": str(self.directory)})
        home.start()
        self.addCleanup(home.stop)
        config = patch("lmrunner.lm_runner_core.appdirs.user_config_dir", return_value=str(self.directory / "config"))
        config.start()
        self.addCleanup(config.stop)
        self.runner = LMRunner()
        self.runner.model_store.save({"name": "Local", "port": "4010", "api-key": "secret"})
        self.lock = threading.RLock()
        self.server = start_web(self.runner, self.lock)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.close_server)

    def close_server(self):
        self.server.shutdown()
        self.thread.join(timeout=3)
        self.server.server_close()

    def request(self, method, path, data=None, headers=None):
        port = self.server.server_port
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        body = json.dumps(data) if data is not None else None
        common = {"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json"} if method == "POST" else {}
        common.update(headers or {})
        conn.request(method, path, body, headers=common)
        response = conn.getresponse()
        result = response.read()
        status = response.status
        conn.close()
        return status, json.loads(result) if result else None

    def test_state_and_action_manage_real_runner(self):
        status, state = self.request("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertEqual(state["models"][0]["name"], "Local")
        self.assertEqual(state["running"], {})
        executable = self.directory / "server"
        executable.write_text("#!/bin/sh\nsleep 30\n")
        executable.chmod(0o755)
        self.runner.save_server_config({"llama-server-path": str(executable),
                                        "use-llama-server-python": "False", "autostart-endpoint": ""})
        status, result = self.request("POST", "/api/action", {"action": "start", "name": "Local"})
        self.assertEqual(status, 200, result)
        self.assertTrue(result["ok"], result)
        self.assertIn("Local", self.request("GET", "/api/state")[1]["running"])
        status, result = self.request("POST", "/api/action", {"action": "stop-all"})
        self.assertEqual(status, 200, result)
        self.assertEqual(self.request("GET", "/api/state")[1]["running"], {})

    def test_models_raw_and_form_edits_validate_without_data_loss(self):
        before = self.runner.get_llm_config_path().read_bytes()
        self.assertEqual(self.request("POST", "/api/models/raw", {"text": '[{"name":"X"},{"name":"X"}]'})[0], 400)
        self.assertEqual(self.runner.get_llm_config_path().read_bytes(), before)
        status, _ = self.request("POST", "/api/models", {"action": "save", "name": "Local",
                                                        "model": {"name": "Local", "port": "4020", "api-key": "secret"}})
        self.assertEqual(status, 200)
        self.assertEqual(self.runner.model_store.get("Local")["port"], "4020")
        self.assertEqual(self.request("POST", "/api/models", {"action": "rename", "name": "Local", "new_name": "New"})[0], 200)
        self.assertIsNotNone(self.runner.model_store.get("New"))
        self.assertEqual(self.request("POST", "/api/models/raw", {"text": '[{"name":"Raw"}]'})[0], 200)
        self.assertEqual(self.runner.get_endpoints(), [{"name": "Raw"}])
        self.assertIn('"Raw"', self.request("GET", "/api/models/raw")[1]["text"])

    def test_catalog_only_imports_selected_names(self):
        catalog = [{"name": "Local", "port": "7777"}, {"name": "Other"}]
        with patch.object(self.runner, "get_model_catalog", return_value=catalog):
            self.assertEqual(self.request("GET", "/api/catalog")[1]["models"], catalog)
        self.assertEqual(self.runner.model_store.get("Local")["port"], "4010")
        self.assertEqual(self.request("POST", "/api/import", {"names": ["Other"]})[0], 200)
        self.assertEqual(self.runner.model_store.get("Local")["port"], "4010")
        self.assertIsNotNone(self.runner.model_store.get("Other"))
        self.assertEqual(self.request("POST", "/api/import", {"names": ["Unknown"]})[0], 400)

    def test_settings_validate_autostart_and_reload(self):
        before = self.runner.get_llm_server_config_path().read_bytes()
        self.assertEqual(self.request("POST", "/api/settings", {"autostart-endpoint": "Unknown",
            "llama-server-path": "/bin/sh", "use-llama-server-python": "False"})[0], 400)
        self.assertEqual(self.runner.get_llm_server_config_path().read_bytes(), before)
        status, _ = self.request("POST", "/api/settings", {"autostart-endpoint": "Local",
            "llama-server-path": "/bin/sh", "use-llama-server-python": "True"})
        self.assertEqual(status, 200)
        self.assertEqual(self.runner.autostart_endpoint, "Local")
        self.assertTrue(self.runner.use_python_server_lib)

    def test_log_tail_is_bounded_and_symlinks_are_not_followed(self):
        name = "Local"
        log = self.runner.endpoint_log_path(name)
        log.write_bytes(b"old" * 30000 + b"latest")
        status, result = self.request("GET", "/api/log?name=Local")
        self.assertEqual(status, 200)
        self.assertTrue(result["text"].endswith("latest"))
        self.assertLessEqual(len(result["text"]), 65536)
        self.assertEqual(self.request("GET", "/api/log?name=NotSaved")[0], 400)
        log.unlink()
        secret = self.directory / "secret"
        secret.write_text("private")
        log.symlink_to(secret)
        self.assertNotIn("private", self.request("GET", "/api/log?name=Local")[1].get("text", ""))

    def test_foreign_host_origin_and_missing_origin_cannot_write(self):
        before = self.runner.get_llm_config_path().read_bytes()
        payload = {"action": "delete", "name": "Local"}
        for headers in ({"Host": "evil.example"}, {"Origin": "https://evil.example"}, {"Origin": ""}):
            with self.subTest(headers=headers):
                self.assertNotEqual(self.request("POST", "/api/models", payload, headers)[0], 200)
                self.assertEqual(self.runner.get_llm_config_path().read_bytes(), before)
        self.assertNotEqual(self.request("GET", "/api/state", headers={"Host": "evil.example"})[0], 200)

    def test_browser_assets_are_served_but_other_files_are_not(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        for path, mime, marker in (
            ("/", "text/html", b"LMRunner"),
            ("/app.js", "javascript", b"textContent"),
            ("/style.css", "text/css", b"body"),
        ):
            with self.subTest(path=path):
                conn.request("GET", path)
                response = conn.getresponse()
                self.assertEqual(response.status, 200)
                self.assertIn(mime, response.getheader("Content-Type"))
                self.assertIn(marker, response.read())
        conn.request("GET", "/../../llm_server_config.json")
        response = conn.getresponse()
        self.assertEqual(response.status, 404)
        response.read()
        conn.close()

    def test_initial_overview_is_the_only_visible_view(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        conn.request("GET", "/")
        response = conn.getresponse()
        self.assertEqual(response.status, 200)
        page = ViewParser()
        page.feed(response.read().decode())
        conn.close()
        self.assertEqual(page.links[:4], ["#overview", "#endpoints", "#models", "#settings"])
        self.assertEqual(set(page.sections), {"overview", "endpoints", "models", "settings"})
        self.assertNotIn("hidden", page.sections["overview"])
        for name in ("endpoints", "models", "settings"):
            self.assertIn("hidden", page.sections[name])
        self.assertIn("overview-running", page.ids)
        self.assertIn("LMRunner Control Panel", " ".join(page.text))
        self.assertNotIn("Deine Modelle", " ".join(page.text))
        self.assertNotIn("Nur lokal erreichbar", " ".join(page.text))
        self.assertIn("about", page.ids)

    def test_delivered_gui_uses_english_for_controls_and_messages(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        conn.request("GET", "/")
        page = ViewParser()
        page.feed(conn.getresponse().read().decode())
        conn.request("GET", "/app.js")
        script = conn.getresponse().read().decode()
        conn.close()
        text = " ".join(page.text)
        self.assertEqual(page.language, "en")
        for label in ("LMRunner Control Panel", "Overview", "Endpoints", "Models", "Settings",
                      "Start", "Stop all", "Save parameters", "Import selected", "Save server settings"):
            with self.subTest(label=label):
                self.assertIn(label, text + script)
        for german in ("Gespeichert", "Fertig", "Modell", "Wähle", "Einstellungen", "Abbrechen",
                       "Über LMRunner", "Noch kein", "Vorhanden", "überschrieben", "Keiner"):
            with self.subTest(german=german):
                self.assertNotIn(german, text + script)

    def test_refresh_reads_external_server_configuration(self):
        path = self.runner.get_llm_server_config_path()
        settings = json.loads(path.read_text())
        settings["llama-server-path"] = "/another/path"
        path.write_text(json.dumps(settings))
        self.assertEqual(self.request("POST", "/api/action", {"action": "refresh"})[0], 200)
        self.assertEqual(self.runner.target_server_app, Path("/another/path"))
