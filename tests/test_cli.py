import io
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from lmrunner.lm_runner import main_app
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
        ), redirect_stdout(io.StringIO()):
            main_app()
        self.assertIsNotNone(LMRunner().model_store.get("Gemma4_E2B"))
        self.assertIsNotNone(LMRunner().model_store.get("Gemma4_E4B"))

    def test_direct_script_uses_source_instead_of_older_installed_package(self):
        other = self.directory / "installed" / "lmrunner"
        other.mkdir(parents=True)
        (other / "__init__.py").write_text("")
        (other / "lm_runner_core.py").write_text(
            "class LMRunner:\n    def __init__(self, termux_paths=False): pass\n"
        )
        script = Path(__file__).resolve().parents[1] / "src/lmrunner/lm_runner.py"
        result = subprocess.run(
            [sys.executable, str(script)], input="/updatemodels\n\n/exit\n",
            text=True, capture_output=True,
            env={**os.environ, "PYTHONPATH": str(other.parent)}, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Gemma4_E2B", result.stdout)


if __name__ == "__main__":
    unittest.main()
