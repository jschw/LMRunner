"""Full-screen slash prompt and keyboard controls."""

import asyncio
import errno
import os
from io import StringIO

from prompt_toolkit.application import Application
from prompt_toolkit.completion import CompleteEvent, Completer, Completion
from prompt_toolkit.filters import Condition, has_focus
from prompt_toolkit.history import InMemoryHistory
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import ConditionalContainer, Dimension, Float, FloatContainer, FormattedTextControl, HSplit, Layout, Window
from prompt_toolkit.styles import Style
from prompt_toolkit.widgets import Button, CheckboxList, Dialog, Label, RadioList, TextArea
from rich.console import Console


class EndpointCompleter(Completer):
    def __init__(self, runner, commands):
        self.runner = runner
        self.commands = tuple(command.split()[0] for command in commands)

    def get_completions(self, document, complete_event):
        line = document.text_before_cursor
        if not line.startswith("/"):
            return
        if " " not in line:
            for command in self.commands:
                if command.startswith(line):
                    yield Completion(command, start_position=-len(line))
        elif line.split()[0] in ("/startendpoint", "/restartendpoint", "/stopendpoint", "/logs",
                                 "/setautostartendpoint", "/deleteendpoint"):
            prefix = line.rsplit(" ", 1)[-1]
            for model in self.runner.get_endpoints():
                if model["name"].lower().startswith(prefix.lower()):
                    yield Completion(model["name"], start_position=-len(prefix))


class TerminalUI:
    def __init__(self, runner, on_command, *, commands, input=None, output=None):
        self.runner = runner
        self.on_command = on_command
        self.completer = EndpointCompleter(runner, commands)
        self._dialog_cancel = None
        self._dialog_accept = None
        self.log_name = None
        self._log_offset = 0
        self._log_identity = None
        self.transcript = TextArea(read_only=True, scrollbar=True, wrap_lines=True,
                                   style="class:transcript", focusable=True)
        self.log_output = TextArea(read_only=True, scrollbar=True, wrap_lines=True,
                                   focusable=True, style="class:transcript",
                                   height=Dimension(min=3, preferred=8, max=12))
        self.prompt = TextArea(
            prompt=" ❯ ", multiline=False, height=1, history=InMemoryHistory(),
            completer=self.completer, complete_while_typing=True,
            accept_handler=self._submit, style="class:prompt",
        )
        self.container = FloatContainer(
            HSplit([
                Window(FormattedTextControl(self._header), height=1, style="class:header"),
                self.transcript,
                ConditionalContainer(
                    HSplit([
                        Window(FormattedTextControl(lambda: f"  Logs: {self.log_name}  ·  /logs ausblenden"),
                               height=1, style="class:header"),
                        self.log_output,
                    ]),
                    filter=Condition(lambda: self.log_name is not None),
                ),
                Window(height=1, char="─", style="class:border"),
                self.prompt,
                Window(FormattedTextControl("  /help  ·  PgUp/PgDn Ausgabe  ·  ↑ Verlauf  ·  Strg-C beenden"),
                       height=1, style="class:footer"),
            ]),
            floats=[],
        )
        keys = KeyBindings()

        @keys.add("c-c")
        @keys.add("c-d")
        def quit_app(event):
            self.close()

        @keys.add("escape")
        def clear_suggestion(event):
            if self._dialog_cancel:
                self._dialog_cancel()
            else:
                self.prompt.buffer.cancel_completion()

        @keys.add("tab", filter=has_focus(self.prompt))
        def complete_input(event):
            buffer = self.prompt.buffer
            if buffer.complete_state:
                buffer.complete_next()
                return
            options = list(self.completer.get_completions(
                buffer.document, CompleteEvent(completion_requested=True)))
            if len(options) == 1:
                buffer.apply_completion(options[0])
            elif options:
                buffer.start_completion(select_first=True)

        @keys.add("pageup", filter=has_focus(self.prompt))
        def previous_output(event):
            self.scroll_output(-1)

        @keys.add("pagedown", filter=has_focus(self.prompt))
        def next_output(event):
            self.scroll_output(1)

        self.application = Application(
            layout=Layout(self.container, focused_element=self.prompt),
            key_bindings=keys, full_screen=True, mouse_support=True, input=input, output=output,
            refresh_interval=1,
            style=Style.from_dict({
                "header": "bg:#18314c #ffffff bold",
                "border": "#47718b",
                "prompt": "bg:#112b40 #ffffff",
                "footer": "bg:#18314c #c5d4df",
                "transcript": "#d7e5ee",
                "dialog": "bg:#18314c #ffffff",
                "dialog.body": "bg:#18314c #ffffff",
                "checkbox-list": "bg:#18314c #ffffff",
                "radio-list": "bg:#18314c #ffffff",
                "button.focused": "bg:#4b7ca2 #ffffff",
            }),
        )
        self.application.before_render += lambda app: self._refresh_logs()

    def _header(self):
        running = [name for name, process in self.runner.processes.items() if process.poll() is None]
        return f"  LMRunner     ● {' · '.join(running) if running else 'kein Endpoint aktiv'}"

    def _submit(self, buffer):
        line = buffer.text.strip()
        if line:
            self.write(f"❯ {line}")
            # shortcut: pasted commands can overtake a modal; queue input if batch paste is supported.
            self.application.create_background_task(self._dispatch(line))
        return False

    async def _dispatch(self, line):
        try:
            await self.on_command(line)
        except Exception as exc:
            self.write(f"Fehler: {exc}")

    def write(self, text):
        self.transcript.text = (self.transcript.text + "\n" + text).strip("\n")
        self.transcript.buffer.cursor_position = len(self.transcript.text)
        self.application.invalidate()

    def scroll_output(self, direction):
        document = self.transcript.buffer.document
        render = self.transcript.window.render_info
        page = max(1, (render.window_height if render else 10) - 1)
        row = min(document.line_count - 1, max(0, document.cursor_position_row + direction * page))
        self.transcript.buffer.cursor_position = document.translate_row_col_to_index(row, 0)
        self.application.invalidate()

    def write_renderable(self, renderable):
        stream = StringIO()
        width = max(40, self.application.output.get_size().columns - 3)
        Console(file=stream, width=width, no_color=True).print(renderable)
        self.write(stream.getvalue().rstrip())

    def show_logs(self, name: str | None) -> None:
        if self.log_name != name:
            self.log_name = name
            self._log_offset = 0
            self._log_identity = None
            self.log_output.text = ""
        self._refresh_logs()
        self.application.invalidate()

    def _refresh_logs(self):
        if self.log_name is None:
            return
        try:
            fd = os.open(self.runner.endpoint_log_path(self.log_name),
                         os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            with os.fdopen(fd, "rb") as log:
                stat = os.fstat(log.fileno())
                identity = (stat.st_dev, stat.st_ino)
                reset = identity != self._log_identity or stat.st_size < self._log_offset
                if reset:
                    self._log_offset = 0
                    self.log_output.text = ""
                self._log_identity = identity
                log.seek(max(self._log_offset, stat.st_size - 65536))
                chunk = log.read(65536)
                self._log_offset = log.tell()
        except OSError as exc:
            self._log_offset = 0
            self._log_identity = None
            self.log_output.text = ("" if exc.errno in (errno.ENOENT, errno.ELOOP)
                                    else f"Logdatei nicht lesbar: {exc.strerror}")
            return
        if chunk:
            render = self.log_output.window.render_info
            follow = (reset or render is None or
                      (render.bottom_visible and self.log_output.window.vertical_scroll >= render.vertical_scroll))
            cursor = self.log_output.buffer.cursor_position
            text = self.log_output.text + chunk.decode("utf-8", errors="replace")
            removed = max(0, len(text) - 65536)
            if not follow:
                self.log_output.window.vertical_scroll = max(
                    0, self.log_output.window.vertical_scroll - text[:removed].count("\n"))
            self.log_output.text = text[removed:]
            self.log_output.buffer.cursor_position = (
                len(self.log_output.text) if follow else max(0, cursor - removed))

    def close(self):
        if self.application.is_running:
            self.application.exit()

    def run(self):
        self.application.run()

    async def _modal(self, title, widget, result, *, default=None):
        future = asyncio.get_running_loop().create_future()

        def finish(value):
            if not future.done():
                future.set_result(value)

        accept = lambda: finish(result())
        cancel = lambda: finish(default)
        self._dialog_cancel = cancel
        self._dialog_accept = accept
        if isinstance(widget, TextArea):
            widget.buffer.accept_handler = lambda buffer: finish(buffer.text) or False
        dialog = Dialog(
            title=title,
            body=widget,
            buttons=[Button(text="Abbrechen", handler=cancel),
                     Button(text="Übernehmen", handler=accept)],
            width=72,
        )
        floating = Float(content=dialog)
        self.container.floats.append(floating)
        self.application.layout.focus(widget)
        self.application.invalidate()
        try:
            return await future
        finally:
            self.container.floats.remove(floating)
            self._dialog_cancel = None
            self._dialog_accept = None
            self.application.layout.focus(self.prompt)
            self.application.invalidate()

    async def choose_models(self, catalog, existing):
        choices = CheckboxList([
            (index, f"{model['name']}  {model.get('hf-repo') or model.get('model') or ''}"
             f"{'  [vorhanden: wird ersetzt]' if model['name'] in existing else ''}")
            for index, model in enumerate(catalog)
        ])
        choices.control.key_bindings.add("enter")(lambda event: self._dialog_accept())
        selected = await self._modal(
            "Modelle importieren · Leertaste wählen · Enter bestätigen · Esc abbrechen",
            choices, lambda: [catalog[index] for index in choices.current_values],
        )
        return selected

    async def choose_one(self, items, title):
        if not items:
            return None
        choices = RadioList([(item, item) for item in items], default=items[0])
        choices.control.key_bindings.add("enter")(lambda event: self._dialog_accept())
        return await self._modal(title, choices, lambda: choices.current_value)

    async def ask(self, title, *, secret=False):
        entry = TextArea(multiline=False, password=secret, height=1)
        return await self._modal(title, entry, lambda: entry.text)

    async def confirm(self, title):
        return bool(await self._modal(title, Label(text="Diese Änderung wirklich durchführen?"),
                                      lambda: True, default=False))
