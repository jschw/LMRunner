import os
import http.client
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch
try:
    import tomllib
except ModuleNotFoundError:
    tomllib = None

from lmrunner.lm_runner_core import LMRunner
from lmrunner.lmrunner_gui import main, make_menu


class TrayTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = patch.dict(os.environ, {"HOME": temp.name})
        home.start()
        self.addCleanup(home.stop)
        config = patch("lmrunner.lm_runner_core.appdirs.user_config_dir", return_value=temp.name)
        config.start()
        self.addCleanup(config.stop)
        self.runner = LMRunner()
        self.runner.import_models([{"name": "Local"}, {"name": "Other"}])

    def test_menu_rebuilds_start_and_running_submenus(self):
        menu = make_menu(self.runner, threading.RLock(), "http://127.0.0.1:5000/", lambda: None)
        entries = list(menu)
        self.assertEqual([item.text for item in entries if item.text in ("Start Endpoint", "Running",
                          "Configuration", "About", "Quit")],
                         ["Start Endpoint", "Running", "Configuration", "About", "Quit"])
        self.assertEqual([item.text for item in entries[0].submenu], ["Local", "Other"])
        self.assertEqual([item.text for item in entries[1].submenu], ["Stop all"])
        class Process:
            pid = 77
            def poll(self):
                return None
        self.runner.processes["Local"] = Process()
        self.assertEqual([item.text for item in entries[1].submenu], ["Local", "Stop all"])
        with patch.object(self.runner, "stop_process", return_value=[True, "stopped"]) as stop:
            list(entries[1].submenu)[0](None)
        stop.assert_called_once_with("Local")
        self.runner.processes.clear()

    def test_start_menu_remains_visible_without_saved_models(self):
        self.runner.model_store.replace_all([])
        menu = make_menu(self.runner, threading.RLock(), "http://127.0.0.1:5000/", lambda: None)
        entries = list(menu)
        self.assertEqual(entries[0].text, "Start Endpoint")
        self.assertFalse(list(entries[0].submenu)[0].enabled)
        self.assertEqual(list(entries[0].submenu)[0].text, "No models saved")

    def test_web_changes_refresh_cached_native_menu(self):
        script = Path(os.environ["HOME"]) / "server"
        script.write_text("#!/bin/sh\nsleep 30\n")
        script.chmod(0o755)
        self.runner.save_server_config({"llama-server-path": str(script),
                                        "use-llama-server-python": "False",
                                        "autostart-endpoint": ""})
        outer = self

        class Icon:
            def __init__(self, name, image, title, menu):
                self.menu = menu
                self.condition = threading.Condition()
                self.running = []
                self.starts = []
                self.update_menu()

            def update_menu(self):
                items = list(self.menu)
                with self.condition:
                    self.starts = [item.text for item in items[0].submenu]
                    self.running = [item.text for item in items[1].submenu]
                    self.condition.notify_all()

            def wait_for(self, predicate):
                with self.condition:
                    return self.condition.wait_for(predicate, timeout=4)

        # Simulate a platform that caches menu contents until update_menu().
        from lmrunner.gui_web import start_web
        lock = threading.RLock()
        server = start_web(self.runner, lock)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(worker.join)
        self.addCleanup(server.shutdown)
        icon = Icon("", None, "", make_menu(self.runner, lock, "", lambda _: None))

        def post(path, body):
            port = server.server_port
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
            conn.request("POST", path, json.dumps(body), {"Origin": f"http://127.0.0.1:{port}",
                                                         "Content-Type": "application/json"})
            response = conn.getresponse()
            result = json.loads(response.read())
            conn.close()
            outer.assertEqual(response.status, 200, result)
            return result

        from lmrunner.lmrunner_gui import watch_menu
        stopped = threading.Event()
        watcher = threading.Thread(target=watch_menu, args=(icon, self.runner, lock, stopped, lambda action: action()))
        watcher.start()
        try:
            self.assertTrue(post("/api/action", {"action": "start", "name": "Local"})["ok"])
            self.assertTrue(icon.wait_for(lambda: "Local" in icon.running), icon.running)
            self.assertTrue(post("/api/action", {"action": "stop", "name": "Local"})["ok"])
            self.assertTrue(icon.wait_for(lambda: "Local" not in icon.running), icon.running)
            self.assertTrue(post("/api/action", {"action": "start", "name": "Local"})["ok"])
            self.assertTrue(icon.wait_for(lambda: "Local" in icon.running), icon.running)
            self.runner.processes["Local"].terminate()
            self.runner.processes["Local"].wait(timeout=3)
            self.assertTrue(icon.wait_for(lambda: "Local" not in icon.running), icon.running)
            post("/api/models", {"action": "create", "name": "New"})
            self.assertTrue(icon.wait_for(lambda: "New" in icon.starts), icon.starts)
        finally:
            stopped.set()
            watcher.join(timeout=3)
            self.runner.stop_all_processes()
        self.assertFalse(watcher.is_alive())

    def test_main_starts_and_stops_menu_watcher(self):
        class Icon:
            def __init__(self, name, image, title, menu):
                self.menu = menu
                self.updated = threading.Event()
                self.setup_thread = None

            def update_menu(self):
                self.updated.set()

            def run(self, setup=None):
                if setup:
                    self.setup_thread = threading.Thread(target=setup, args=(self,))
                    self.setup_thread.start()
                try:
                    if not self.updated.wait(3):
                        raise AssertionError("The native menu was not refreshed")
                finally:
                    list(self.menu)[-1](self)

            def stop(self):
                if self.setup_thread:
                    self.setup_thread.join(timeout=3)
                    if self.setup_thread.is_alive():
                        raise AssertionError("The menu watcher did not stop")

        mac_dispatch = (patch("PyObjCTools.AppHelper.callAfter", side_effect=lambda action: action())
                        if sys.platform == "darwin" else nullcontext())
        with patch("lmrunner.lmrunner_gui.LMRunner", return_value=self.runner), patch(
            "lmrunner.lmrunner_gui.pystray.Icon", Icon
        ), mac_dispatch as dispatch:
            self.assertEqual(main([]), 0)
        if sys.platform == "darwin":
            dispatch.assert_called()

    def test_configuration_opens_browser_and_quit_cleans_up_once(self):
        class Server:
            server_port = 12345
            def __init__(self):
                self.closed = threading.Event()
                self.calls = 0
            def serve_forever(self):
                self.closed.wait(3)
            def shutdown(self):
                self.calls += 1
                self.closed.set()
            def server_close(self):
                pass
        server = Server()
        class Icon:
            stopped = False
            def __init__(self, name, image, title, menu):
                self.menu = menu
            def run(self, setup=None):
                entries = list(self.menu)
                next(item for item in entries if item.text == "Configuration")(self)
                entries[-1](self)
            def stop(self):
                self.stopped = True
        with patch("lmrunner.lmrunner_gui.LMRunner", return_value=self.runner), patch(
            "lmrunner.lmrunner_gui.start_web", return_value=server
        ), patch("lmrunner.lmrunner_gui.pystray.Icon", Icon), patch(
            "lmrunner.lmrunner_gui.webbrowser.open"
        ) as browser, patch.object(self.runner, "stop_all_processes", return_value=[]) as stop:
            self.assertEqual(main([]), 0)
        browser.assert_called_once_with("http://127.0.0.1:12345/")
        stop.assert_called_once()
        self.assertEqual(server.calls, 1)

    def test_tray_initialization_failure_still_stops_autostart_and_http_server(self):
        class Server:
            server_port = 12345
            def __init__(self):
                self.stopped = threading.Event()
            def serve_forever(self):
                self.stopped.wait(3)
            def shutdown(self):
                self.stopped.set()
            def server_close(self):
                pass
        server = Server()
        with patch("lmrunner.lmrunner_gui.LMRunner", return_value=self.runner), patch(
            "lmrunner.lmrunner_gui.start_web", return_value=server
        ), patch("lmrunner.lmrunner_gui.pystray.Icon", side_effect=RuntimeError("no tray")
        ), patch.object(self.runner, "stop_all_processes", return_value=[]) as stop:
            with self.assertRaisesRegex(RuntimeError, "no tray"):
                main([])
        self.assertTrue(server.stopped.is_set())
        stop.assert_called_once()

    def test_http_server_startup_failure_stops_autostart(self):
        with patch("lmrunner.lmrunner_gui.LMRunner", return_value=self.runner), patch(
            "lmrunner.lmrunner_gui.start_web", side_effect=OSError("port unavailable")
        ), patch.object(self.runner, "stop_all_processes", return_value=[]) as stop:
            with self.assertRaisesRegex(OSError, "port unavailable"):
                main([])
        stop.assert_called_once()

    def test_direct_script_help_does_not_start_gui(self):
        script = Path(__file__).resolve().parents[1] / "src/lmrunner/lmrunner_gui.py"
        result = subprocess.run([sys.executable, str(script), "--help"], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("LMRunner", result.stdout)

    @unittest.skipUnless(tomllib, "tomllib requires Python 3.11")
    def test_headless_cli_install_does_not_require_tray_dependencies(self):
        config = tomllib.loads((Path(__file__).resolve().parents[1] / "pyproject.toml").read_text())
        dependencies = config["project"]["dependencies"]
        self.assertFalse(any(dep.lower().startswith(("pystray", "pillow")) for dep in dependencies))
        self.assertTrue(any(dep.lower().startswith("pystray") for dep in
                            config["project"]["optional-dependencies"]["gui"]))
