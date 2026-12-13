import io
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from rich.console import Console

from lmrunner.lm_runner_cli import edit_model, main_app, open_in_default_editor
from lmrunner.lm_runner_core import LMRunner


class CliTests(unittest.TestCase):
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

    def test_piped_import_and_cancelled_delete_keep_models(self):
        with patch("sys.argv", ["lmrunner"]), patch(
            "builtins.input", side_effect=["/updatemodels", "1,2", "/deleteendpoint Gemma4_E2B", "no", "/exit"]
        ), patch("urllib.request.urlopen", return_value=io.BytesIO(
            b'[{"name":"Gemma4_E2B"},{"name":"Gemma4_E4B"}]'
        )), redirect_stdout(io.StringIO()):
            main_app()
        self.assertIsNotNone(LMRunner().model_store.get("Gemma4_E2B"))
        self.assertIsNotNone(LMRunner().model_store.get("Gemma4_E4B"))

    def test_config_paths_command_reports_json_file(self):
        output = io.StringIO()
        with patch("sys.argv", ["lmrunner"]), patch(
            "builtins.input", side_effect=["/getconfigpaths", "/exit"]
        ), redirect_stdout(output):
            main_app()
        self.assertIn("llm_config.json", output.getvalue().replace("\n", ""))
        self.assertNotIn("models.sqlite3", output.getvalue())

    def test_edit_model_external_option_opens_json_without_models(self):
        runner = LMRunner()
        path = runner.get_llm_config_path()
        with patch("lmrunner.lm_runner_cli.open_in_default_editor") as opener:
            edit_model(runner, Console(file=io.StringIO()), lambda prompt: "e")
        opener.assert_called_once_with(path, associated=True)
        self.assertEqual(path.read_text(), "[]\n")

    def test_edit_model_cancelled_option_leaves_json_missing(self):
        runner = LMRunner()
        with patch("lmrunner.lm_runner_cli.open_in_default_editor") as opener:
            edit_model(runner, Console(file=io.StringIO()), lambda prompt: "")
        opener.assert_not_called()
        self.assertFalse(runner.get_llm_config_path().exists())

    def test_edit_model_terminal_option_keeps_parameter_editing(self):
        runner = LMRunner()
        runner.import_models([{"name": "Local", "ctx-size": "8192"}])
        answers = iter(["t", "1", "ctx-size", "16384"])
        edit_model(runner, Console(file=io.StringIO()), lambda prompt: next(answers))
        self.assertEqual(runner.model_store.get("Local")["ctx-size"], "16384")

    def test_associated_editor_does_not_force_mac_text_mode(self):
        path = self.directory / "llm_config.json"
        with patch("lmrunner.lm_runner_cli.sys.platform", "darwin"), patch(
            "lmrunner.lm_runner_cli.subprocess.Popen"
        ) as launch:
            open_in_default_editor(path, associated=True)
        launch.assert_called_once_with(["open", str(path)])

    def test_direct_script_uses_source_instead_of_older_installed_package(self):
        other = self.directory / "installed" / "lmrunner"
        other.mkdir(parents=True)
        (other / "__init__.py").write_text("")
        (other / "lm_runner_core.py").write_text(
            "class LMRunner:\n    def __init__(self, termux_paths=False): pass\n"
        )
        script = Path(__file__).resolve().parents[1] / "src/lmrunner/lm_runner_cli.py"
        result = subprocess.run(
            [sys.executable, str(script)], input="/help\n/exit\n",
            text=True, capture_output=True,
            env={**os.environ, "PYTHONPATH": str(other.parent)}, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("/updatemodels", result.stdout)


if __name__ == "__main__":
    unittest.main()
