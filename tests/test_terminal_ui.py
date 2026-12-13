import asyncio
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from prompt_toolkit.completion import CompleteEvent
from prompt_toolkit.document import Document
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from lmrunner.lm_runner_cli import HELP, run_fullscreen
from lmrunner.lm_runner_core import LMRunner
from lmrunner.terminal_ui import TerminalUI


class TerminalUITests(unittest.TestCase):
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

    def run_ui(self, ui):
        timeout = threading.Timer(3, ui.close)
        timeout.start()
        try:
            ui.run()
        finally:
            timeout.cancel()

    def test_completion_offers_commands_and_saved_model_names(self):
        self.runner.import_models([{"name": "Local", "port": "4000"}])

        async def dispatch(line):
            pass

        with create_pipe_input() as source:
            ui = TerminalUI(self.runner, dispatch, commands=HELP, input=source, output=DummyOutput())
            commands = list(ui.completer.get_completions(Document("/sta"), CompleteEvent()))
            models = list(ui.completer.get_completions(Document("/startendpoint Lo"), CompleteEvent()))
            log_models = list(ui.completer.get_completions(Document("/logs Lo"), CompleteEvent()))
        self.assertIn("/startendpoint", [item.text for item in commands])
        self.assertIn("Local", [item.text for item in models])
        self.assertIn("Local", [item.text for item in log_models])

    def test_edit_picker_uses_parameters_from_json(self):
        (self.directory / "config" / "llm_config.json").write_text(
            '[{"name":"Local","ctx-size":"8192","custom-option":"old"}]'
        )
        selected = []

        async def choose_one(ui, items, title):
            selected.append(items)
            return ("In der TUI bearbeiten" if title == "Bearbeitungsart auswählen" else
                    "Local" if title == "Modell auswählen" else "custom-option")

        async def ask(ui, title, **kwargs):
            return "new"

        with patch.object(TerminalUI, "choose_one", choose_one), patch.object(TerminalUI, "ask", ask):
            with create_pipe_input() as source:
                source.send_text("/editlmconf\n/exit\n")
                run_fullscreen(self.runner, input=source, output=DummyOutput())
        self.assertEqual(selected, [["In der TUI bearbeiten", "JSON-Datei extern öffnen"],
                                    ["Local"], ["ctx-size", "custom-option"]])
        self.assertEqual(LMRunner().model_store.get("Local")["custom-option"], "new")

    def test_external_choice_opens_existing_json_without_rewriting(self):
        path = self.directory / "config" / "llm_config.json"
        original = b'[{"name":"Local","my-parameter":"value"}]\n'
        path.write_bytes(original)

        async def choose_one(ui, items, title):
            return "JSON-Datei extern öffnen"

        with patch.object(TerminalUI, "choose_one", choose_one), patch(
            "lmrunner.lm_runner_cli.open_in_default_editor"
        ) as opener, create_pipe_input() as source:
            source.send_text("/editlmconf\n/exit\n")
            run_fullscreen(self.runner, input=source, output=DummyOutput())
        opener.assert_called_once_with(path, associated=True)
        self.assertEqual(path.read_bytes(), original)

    def test_external_choice_creates_empty_json_when_missing(self):
        path = self.directory / "config" / "llm_config.json"

        async def choose_one(ui, items, title):
            return "JSON-Datei extern öffnen"

        with patch.object(TerminalUI, "choose_one", choose_one), patch(
            "lmrunner.lm_runner_cli.open_in_default_editor"
        ) as opener, create_pipe_input() as source:
            source.send_text("/editlmconf\n/exit\n")
            run_fullscreen(self.runner, input=source, output=DummyOutput())
        opener.assert_called_once_with(path, associated=True)
        self.assertEqual(path.read_text(), "[]\n")
        self.assertEqual(path.stat().st_mode & 0o077, 0)

    def test_cancelled_edit_choice_creates_nothing(self):
        async def choose_one(ui, items, title):
            return None

        with patch.object(TerminalUI, "choose_one", choose_one), patch(
            "lmrunner.lm_runner_cli.open_in_default_editor"
        ) as opener, create_pipe_input() as source:
            source.send_text("/editlmconf\n/exit\n")
            run_fullscreen(self.runner, input=source, output=DummyOutput())
        opener.assert_not_called()
        self.assertFalse((self.directory / "config" / "llm_config.json").exists())

    def test_logs_command_selects_switches_and_hides_without_losing_prompt(self):
        self.runner.import_models([{"name": "Local"}, {"name": "Other"}])
        self.runner.endpoint_log_path("Local").write_text("local only\n")
        self.runner.endpoint_log_path("Other").write_text("other only\n")
        with create_pipe_input() as source:
            source.send_text("/logs Local\n/logs Other\n/logs Missing\n/exit\n")
            ui = run_fullscreen(self.runner, input=source, output=DummyOutput())
        self.assertEqual(ui.log_name, "Other")
        self.assertIn("Other", ui.transcript.text)
        self.assertIn("nicht gefunden", ui.transcript.text)
        self.assertIn("other only", ui.log_output.text)
        self.assertNotIn("local only", ui.log_output.text)
        self.assertIs(ui.application.layout.current_control, ui.prompt.control)
        with create_pipe_input() as source:
            source.send_text("/logs Local\n/logs\n/exit\n")
            ui = run_fullscreen(self.runner, input=source, output=DummyOutput())
        self.assertIsNone(ui.log_name)

    def test_live_log_area_reads_new_output_without_hiding_other_endpoints(self):
        self.runner.import_models([{"name": "Local"}, {"name": "Other"}])

        async def dispatch(line):
            ui.show_logs("Local")
            self.runner.endpoint_log_path("Other").write_text("other only\n")
            self.runner.endpoint_log_path("Local").write_text("first\n")
            await asyncio.sleep(0.1)
            with self.runner.endpoint_log_path("Local").open("a") as log:
                log.write("second\n")
            await asyncio.sleep(1.1)
            ui.close()

        with create_pipe_input() as source:
            ui = TerminalUI(self.runner, dispatch, commands=HELP, input=source, output=DummyOutput())
            source.send_text("/logs Local\n")
            self.run_ui(ui)
        self.assertIn("first", ui.log_output.text)
        self.assertIn("second", ui.log_output.text)
        self.assertNotIn("other only", ui.log_output.text)
        self.assertIs(ui.application.layout.current_control, ui.prompt.control)

    def test_live_log_area_follows_latest_line_on_open_and_append(self):
        self.runner.import_models([{"name": "Local"}])
        log = self.runner.endpoint_log_path("Local")
        log.write_text("\n".join(f"line {number}" for number in range(40)))
        with create_pipe_input() as source:
            ui = TerminalUI(self.runner, lambda line: None, commands=HELP,
                            input=source, output=DummyOutput())
            ui.show_logs("Local")
            self.assertEqual(ui.log_output.buffer.document.cursor_position_row, 39)
            source.send_text("\x03")
            self.run_ui(ui)
            self.assertGreater(ui.log_output.window.render_info.vertical_scroll, 0)
            with log.open("a") as output:
                output.write("\nnewest")
            ui._refresh_logs()
            self.assertEqual(ui.log_output.buffer.document.cursor_position_row, 40)

    def test_live_log_area_handles_missing_truncated_and_large_logs(self):
        self.runner.import_models([{"name": "Local"}])
        with create_pipe_input() as source:
            ui = TerminalUI(self.runner, lambda line: None, commands=HELP,
                            input=source, output=DummyOutput())
            ui.show_logs("Local")
            ui._refresh_logs()
            self.assertEqual(ui.log_output.text, "")
            log = self.runner.endpoint_log_path("Local")
            log.write_text("x" * 100000 + "last line\n")
            ui._refresh_logs()
            self.assertIn("last line", ui.log_output.text)
            self.assertLessEqual(len(ui.log_output.text), 65536)
            log.write_text("new\n")
            ui._refresh_logs()
            self.assertEqual(ui.log_output.text, "new\n")

    @unittest.skipUnless(hasattr(os, "O_NOFOLLOW"), "requires symlink-safe open")
    def test_live_log_area_does_not_read_symlink_target(self):
        self.runner.import_models([{"name": "Local"}])
        outside = self.directory / "outside"
        outside.write_text("private data")
        self.runner.endpoint_log_path("Local").symlink_to(outside)
        with create_pipe_input() as source:
            ui = TerminalUI(self.runner, lambda line: None, commands=HELP,
                            input=source, output=DummyOutput())
            ui.show_logs("Local")
        self.assertNotIn("private data", ui.log_output.text)

    def test_tab_applies_unique_completion_before_enter(self):
        accepted = []

        async def dispatch(line):
            accepted.append(line)
            ui.close()

        with create_pipe_input() as source:
            ui = TerminalUI(self.runner, dispatch, commands=HELP, input=source, output=DummyOutput())
            source.send_text("/sta\t\r")
            self.run_ui(ui)
        self.assertEqual(accepted, ["/startendpoint"])

    def test_fullscreen_dispatch_lists_saved_models(self):
        self.runner.import_models([{"name": "Local", "port": "4000"}])
        with create_pipe_input() as source:
            source.send_text("/listendpoints\n/exit\n")
            ui = run_fullscreen(self.runner, input=source, output=DummyOutput())
        self.assertIn("Local", ui.transcript.text)
        self.assertIn("4000", ui.transcript.text)

    def test_help_explains_keyboard_dialog_controls(self):
        with create_pipe_input() as source:
            source.send_text("/help\n/exit\n")
            ui = run_fullscreen(self.runner, input=source, output=DummyOutput())
        self.assertIn("Tab", ui.transcript.text)
        self.assertIn("Esc", ui.transcript.text)

    def test_page_up_reaches_earlier_output_without_leaving_prompt(self):
        async def dispatch(line):
            pass

        with create_pipe_input() as source:
            ui = TerminalUI(self.runner, dispatch, commands=HELP, input=source, output=DummyOutput())
            ui.write("\n".join(f"row {number}" for number in range(40)))
            source.send_text("\x1b[5~\x03")
            self.run_ui(ui)
        self.assertLess(ui.transcript.buffer.document.cursor_position_row, 39)

    def test_mouse_wheel_scrolls_transcript_without_stealing_prompt_focus(self):
        class MouseOutput(DummyOutput):
            enabled = False

            def enable_mouse_support(self):
                self.enabled = True

        async def dispatch(line):
            pass

        output = MouseOutput()
        with create_pipe_input() as source:
            ui = TerminalUI(self.runner, dispatch, commands=HELP, input=source, output=output)
            ui.write("\n".join(f"row {number}" for number in range(80)))
            source.send_text("\x1b[<64;11;9M\x03")
            self.run_ui(ui)
        self.assertTrue(output.enabled)
        self.assertLess(ui.transcript.buffer.document.cursor_position_row, 79)
        self.assertIs(ui.application.layout.current_control, ui.prompt.control)

    def test_catalog_dialog_imports_only_marked_models(self):
        catalog = [{"name": f"Test_{i}", "port": str(i)} for i in range(3)]

        async def dispatch(line):
            pending = asyncio.create_task(ui.choose_models(catalog[:3], set()))
            await asyncio.sleep(0)
            source.send_text(" \x1b[B \r")
            selected = await pending
            if selected:
                self.runner.import_models(selected)
            ui.close()

        with create_pipe_input() as source:
            ui = TerminalUI(self.runner, dispatch, commands=HELP, input=source, output=DummyOutput())
            self.assertTrue(callable(ui.choose_models))
            source.send_text("/updatemodels\n")
            self.run_ui(ui)
        self.assertEqual({m["name"] for m in self.runner.get_endpoints()},
                         {catalog[0]["name"], catalog[1]["name"]}, ui.transcript.text)

    def test_catalog_escape_and_delete_cancel_do_not_change_json(self):
        self.runner.import_models([{"name": "Local", "model": "mine.gguf"}])

        async def dispatch(line):
            if line == "/updatemodels":
                pending = asyncio.create_task(ui.choose_models(
                    [{"name": "Local", "model": "other.gguf"}], {"Local"}))
                await asyncio.sleep(0)
                source.send_text("\x1b")
                result = await pending
                if result:
                    self.runner.import_models(result)
            else:
                pending = asyncio.create_task(ui.confirm("Local löschen?"))
                await asyncio.sleep(0)
                source.send_text("\x1b")
                if await pending:
                    self.runner.delete_llm_config("Local")
            ui.close()

        with create_pipe_input() as source:
            ui = TerminalUI(self.runner, dispatch, commands=HELP, input=source, output=DummyOutput())
            self.assertTrue(callable(ui.choose_models))
            source.send_text("/updatemodels\n")
            self.run_ui(ui)
        self.assertEqual(self.runner.model_store.get("Local")["model"], "mine.gguf")

        with create_pipe_input() as source:
            ui = TerminalUI(self.runner, dispatch, commands=HELP, input=source, output=DummyOutput())
            source.send_text("/deleteendpoint\n")
            self.run_ui(ui)
        self.assertEqual(self.runner.model_store.get("Local")["model"], "mine.gguf")
        self.assertNotIn("Fehler:", ui.transcript.text)

    def test_password_dialog_keeps_api_key_out_of_transcript(self):
        self.runner.import_models([{"name": "Local", "api-key": "old-secret"}])

        async def dispatch(line):
            pending = asyncio.create_task(ui.ask("Neuer API-Schlüssel", secret=True))
            await asyncio.sleep(0)
            source.send_text("new-secret\n")
            value = await pending
            if value is not None:
                self.runner.edit_llm_conf("Local", "api-key", value)
            ui.close()

        with create_pipe_input() as source:
            ui = TerminalUI(self.runner, dispatch, commands=HELP, input=source, output=DummyOutput())
            self.assertTrue(callable(ui.ask))
            source.send_text("/editlmconf\n")
            self.run_ui(ui)
        self.assertEqual(self.runner.model_store.get("Local")["api-key"], "new-secret", ui.transcript.text)
        self.assertNotIn("new-secret", ui.transcript.text)

    def test_enter_confirms_focused_model(self):
        chosen = []

        async def dispatch(line):
            pending = asyncio.create_task(ui.choose_one(["Local", "Other"], "Modell wählen"))
            await asyncio.sleep(0)
            source.send_text("\r")
            chosen.append(await pending)
            ui.close()

        with create_pipe_input() as source:
            ui = TerminalUI(self.runner, dispatch, commands=HELP, input=source, output=DummyOutput())
            source.send_text("/editlmconf\n")
            self.run_ui(ui)
        self.assertEqual(chosen, ["Local"], ui.transcript.text)


if __name__ == "__main__":
    unittest.main()
