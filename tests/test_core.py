import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from lmrunner.lm_runner_core import LMRunner


class CoreTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.config_dir = self.directory / "config"
        self.config_dir.mkdir()
        home = patch.dict(os.environ, {"HOME": str(self.directory)})
        home.start()
        self.addCleanup(home.stop)
        config = patch("lmrunner.lm_runner_core.appdirs.user_config_dir", return_value=str(self.config_dir))
        config.start()
        self.addCleanup(config.stop)

    def test_model_edit_and_delete_persist_in_json(self):
        config = self.config_dir / "llm_config.json"
        config.write_text('[{"name":"Local","model":"local.gguf","port":"4000"}]')
        core = LMRunner()
        core.edit_llm_conf("Local", "port", "5000")
        self.assertEqual(json.loads(config.read_text())[0]["port"], "5000")
        core.create_new_llm_config("Mine")
        core.delete_llm_config("Local")
        self.assertEqual([m["name"] for m in LMRunner().get_endpoints()], ["Mine"])
        self.assertEqual([m["name"] for m in json.loads(config.read_text())], ["Mine"])
        self.assertEqual(core.get_llm_config_path(), config)

    def test_saved_parameters_reach_endpoint_and_server_config_reloads(self):
        core = LMRunner()
        model = self.directory / "local.gguf"
        model.touch()
        core.import_models([{"name": "Local", "model": str(model), "port": "4010", "no-mmap": "False"}])
        with patch.object(core, "create_process") as start:
            ok, _ = core.create_endpoint("Local")
        self.assertTrue(ok)
        self.assertIn("4010", start.call_args.args)
        self.assertNotIn("--no-mmap", start.call_args.args)
        server = self.config_dir / "llm_server_config.json"
        data = json.loads(server.read_text())
        data["llama-server-path"] = "/custom/llama-server"
        server.write_text(json.dumps(data))
        core.refresh_config()
        self.assertEqual(str(core.target_server_app), "/custom/llama-server")

    def test_timeout_force_stops_entire_process_group(self):
        core = LMRunner()
        process = Mock(pid=12345)
        process.poll.return_value = None
        process.wait.side_effect = [subprocess.TimeoutExpired("llama-server", 5), None]
        core.processes["Local"] = process
        with patch("lmrunner.lm_runner_core.os.getpgid", return_value=12345), patch(
            "lmrunner.lm_runner_core.os.killpg"
        ) as kill_group:
            ok, _ = core.stop_process("Local")
        self.assertTrue(ok)
        self.assertEqual(kill_group.call_count, 2)
        self.assertEqual(core.processes, {})

    def test_endpoint_child_output_goes_to_private_named_log_not_terminal(self):
        core = LMRunner()
        script = self.directory / "server.sh"
        script.write_text("#!/bin/sh\necho server-ready\necho server-error >&2\n")
        script.chmod(0o700)
        core.target_server_app = script
        self.assertTrue(core.create_process("Local", script))
        core.processes["Local"].wait(timeout=5)
        log = core.endpoint_log_path("Local")
        self.assertIn("server-ready", log.read_text())
        self.assertIn("server-error", log.read_text())
        self.assertEqual(log.stat().st_mode & 0o077, 0)
        self.assertFalse((self.config_dir / "endpoints.log").exists())

    def test_exited_endpoint_can_start_again_without_manual_stop(self):
        core = LMRunner()
        script = self.directory / "short.sh"
        script.write_text("#!/bin/sh\necho started\n")
        script.chmod(0o700)
        core.target_server_app = script
        self.assertTrue(core.create_process("Local", script))
        core.processes["Local"].wait(timeout=5)
        self.assertTrue(core.create_process("Local", script))
        core.processes["Local"].wait(timeout=5)
        self.assertEqual(core.endpoint_log_path("Local").read_text().count("started"), 2)

    def test_simultaneous_endpoint_logs_are_isolated_and_restart_appends(self):
        core = LMRunner()
        first = self.directory / "first.sh"
        second = self.directory / "second.sh"
        first.write_text("#!/bin/sh\necho first-out\necho first-error >&2\n")
        second.write_text("#!/bin/sh\necho second-out\necho second-error >&2\n")
        first.chmod(0o700)
        second.chmod(0o700)
        core.target_server_app = first
        self.assertTrue(core.create_process("First", first))
        self.assertTrue(core.create_process("Second", second))
        core.processes["First"].wait(timeout=5)
        core.processes["Second"].wait(timeout=5)
        self.assertIn("first-error", core.endpoint_log_path("First").read_text())
        self.assertNotIn("second-out", core.endpoint_log_path("First").read_text())
        self.assertIn("second-out", core.endpoint_log_path("Second").read_text())
        self.assertNotIn("first-out", core.endpoint_log_path("Second").read_text())
        core.stop_process("First")
        self.assertTrue(core.create_process("First", first))
        core.processes["First"].wait(timeout=5)
        self.assertEqual(core.endpoint_log_path("First").read_text().count("first-out"), 2)

    def test_endpoint_log_name_cannot_escape_configuration_directory(self):
        core = LMRunner()
        path = core.endpoint_log_path("../outside")
        self.assertEqual(path.parent, self.config_dir)
        self.assertNotIn("..", path.name)

    @unittest.skipUnless(hasattr(os, "O_NOFOLLOW"), "requires symlink-safe open")
    def test_endpoint_refuses_symlink_log_without_touching_its_target(self):
        core = LMRunner()
        script = self.directory / "server.sh"
        script.write_text("#!/bin/sh\necho output\n")
        script.chmod(0o700)
        core.target_server_app = script
        outside = self.directory / "outside"
        outside.write_text("keep")
        core.endpoint_log_path("Local").symlink_to(outside)
        with self.assertRaises(OSError):
            core.create_process("Local", script)
        self.assertEqual(outside.read_text(), "keep")


if __name__ == "__main__":
    unittest.main()
