"""Interactive slash-command terminal for local inference endpoints."""

import argparse
import getpass
import io
import os
import subprocess
import sys
from contextlib import redirect_stdout
from pathlib import Path

from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table

# Direct file execution must not mix this CLI with an older installed lmrunner.
if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lmrunner.lm_runner_core import LMRunner
from lmrunner.terminal_ui import TerminalUI


HELP = {
    "/getconfigpaths": "Show model and server configuration paths",
    "/editlmconf": "Edit model parameters here or open the JSON file externally",
    "/newendpoint <name>": "Create a local model configuration",
    "/deleteendpoint <name>": "Delete a model configuration (asks for confirmation)",
    "/editserverconf": "Open server settings in the default editor",
    "/refreshconf": "Reload server settings and models",
    "/updatemodels": "Select models to import from the bundled catalog",
    "/listendpoints": "List saved model configurations",
    "/startendpoint <name>": "Start an endpoint",
    "/restartendpoint <name>": "Restart an endpoint",
    "/stopendpoint <name>": "Stop an endpoint",
    "/stopallendpnts": "Stop all endpoints",
    "/llmstatus": "Show running endpoints",
    "/logs <name>": "Show live output for one endpoint; /logs hides it",
    "/setautostartendpoint <name>": "Set the endpoint started next time",
    "/help": "Show commands",
    "/exit": "Exit and stop endpoints",
}


def print_help(console):
    table = Table(title="Commands", show_header=False, box=None, pad_edge=False)
    table.add_column("Command", style="bold cyan", no_wrap=True)
    table.add_column("Description")
    for command, description in HELP.items():
        table.add_row(command, description)
    console.print(table)


def model_table(models, processes=None, numbered=False):
    table = Table(title="Models", header_style="bold cyan", expand=True)
    if numbered:
        table.add_column("#", style="cyan", width=3)
    table.add_column("Name", style="bold")
    table.add_column("Port")
    table.add_column("Model / HF Repo", overflow="fold")
    table.add_column("Status")
    for number, model in enumerate(models, 1):
        name = model["name"]
        status = ("running" if processes and name in processes and processes[name].poll() is None
                  else "saved" if processes is None else "stopped")
        cells = [name, str(model.get("port", "")), str(model.get("model") or model.get("hf-repo") or ""), status]
        table.add_row(*([str(number)] + cells if numbered else cells))
    return table


def update_models(runner, console, ask):
    try:
        catalog = runner.get_model_catalog()
    except (OSError, ValueError) as exc:
        console.print(f"[red]Cannot read model catalog: {escape(str(exc))}[/red]")
        return
    if not catalog:
        console.print("[yellow]The model catalog is empty.[/yellow]")
        return
    existing = {model["name"] for model in runner.get_endpoints()}
    console.print(model_table(catalog, numbered=True))
    console.print("Existing names will be replaced: " + (", ".join(sorted(existing & {m["name"] for m in catalog})) or "none"))
    answer = ask("Import numbers (e.g. 1,2; Enter cancels): ").strip()
    if not answer:
        console.print("[dim]Import cancelled.[/dim]")
        return
    choices = [part.strip() for part in answer.split(",")]
    if not all(part.isdecimal() and 1 <= int(part) <= len(catalog) for part in choices):
        console.print("[red]Invalid selection; no models imported.[/red]")
        return
    numbers = [int(part) for part in choices]
    if len(set(numbers)) != len(numbers):
        console.print("[red]Duplicate selection; no models imported.[/red]")
        return
    count = runner.import_models([catalog[index - 1] for index in numbers])
    console.print(f"[green]Imported {count} model(s).[/green]")


def edit_model(runner, console, ask):
    mode = ask("Edit models here (t), open JSON externally (e), Enter cancels: ").strip().lower()
    if mode == "e":
        runner.model_store.ensure_config()
        open_in_default_editor(runner.get_llm_config_path(), associated=True)
        return
    if mode != "t":
        return
    models = runner.get_endpoints()
    if not models:
        console.print("[yellow]No models saved. Use /updatemodels or /newendpoint first.[/yellow]")
        return
    console.print(model_table(models, numbered=True))
    answer = ask("Model number (Enter cancels): ").strip()
    if not answer:
        return
    if not answer.isdecimal() or not 1 <= int(answer) <= len(models):
        console.print("[red]Invalid model number.[/red]")
        return
    model = models[int(answer) - 1]
    console.print("Parameters: " + ", ".join(key for key in model if key != "name"))
    key = ask("Parameter (Enter cancels): ").strip()
    if not key:
        return
    if key == "name" or key not in model:
        console.print("[red]Unknown parameter; the name cannot be changed here.[/red]")
        return
    value = (getpass.getpass("New API key: ") if key == "api-key"
             else ask(f"New value for {key} (currently {model[key]}): "))
    runner.edit_llm_conf(model["name"], key, value)
    console.print(f"[green]Saved {escape(model['name'])}.[/green]")


def open_in_default_editor(path, *, associated=False):
    if sys.platform.startswith("darwin"):
        subprocess.Popen(["open", str(path)] if associated else ["open", "-t", str(path)])
    elif os.name == "nt":
        os.startfile(path)
    else:
        subprocess.Popen(["xdg-open", str(path)])


def run_fullscreen(runner, *, input=None, output=None):
    async def dispatch(line):
        if not line.startswith("/"):
            ui.write("Befehle beginnen mit /.  /help zeigt alle Befehle.")
            return
        command, *arguments = line.split()
        command = command.lower()
        if command == "/exit":
            ui.close()
        elif command == "/help":
            table = Table(title="Befehle", show_header=False, box=None)
            for name, description in HELP.items():
                table.add_row(name, description)
            ui.write_renderable(table)
            ui.write("Tab: Befehl/Modell ergänzen · PgUp/PgDn: Ausgabe scrollen · ↑/↓: Verlauf oder Liste · "
                     "Leertaste: Modelle markieren · Enter: auswählen · Esc: abbrechen · "
                     "Strg-C/Strg-D: beenden")
        elif command == "/listendpoints":
            ui.write_renderable(model_table(runner.get_endpoints(), runner.processes))
        elif command == "/llmstatus":
            running = {name: proc for name, proc in runner.processes.items() if proc.poll() is None}
            ui.write_renderable(model_table([m for m in runner.get_endpoints() if m["name"] in running], running)
                                if running else "Keine laufenden Endpoints.")
        elif command == "/logs":
            if not arguments:
                ui.show_logs(None)
            elif len(arguments) == 1 and runner.model_store.get(arguments[0]) is not None:
                ui.show_logs(arguments[0])
                ui.write(f"Logs für {arguments[0]} eingeblendet.")
            else:
                ui.write("Endpoint nicht gefunden. Verwendung: /logs <name> oder /logs zum Ausblenden.")
        elif command == "/getconfigpaths":
            ui.write(f"Modelle: {runner.get_llm_config_path()}\nServer: {runner.get_llm_server_config_path()}")
        elif command == "/refreshconf":
            runner.refresh_config()
            ui.write("Konfiguration neu geladen.")
        elif command == "/updatemodels":
            try:
                catalog = runner.get_model_catalog()
            except (OSError, ValueError) as exc:
                ui.write(f"Modellkatalog nicht lesbar: {exc}")
                return
            if not catalog:
                ui.write("Der Modellkatalog ist leer.")
                return
            selected = await ui.choose_models(catalog, {m["name"] for m in runner.get_endpoints()})
            if selected:
                ui.write(f"{runner.import_models(selected)} Modelle importiert.")
            else:
                ui.write("Import abgebrochen.")
        elif command == "/editlmconf":
            mode = await ui.choose_one(["In der TUI bearbeiten", "JSON-Datei extern öffnen"],
                                       "Bearbeitungsart auswählen")
            if mode == "JSON-Datei extern öffnen":
                runner.model_store.ensure_config()
                open_in_default_editor(runner.get_llm_config_path(), associated=True)
                ui.write("Modellkonfiguration im Editor geöffnet.")
                return
            if mode != "In der TUI bearbeiten":
                return
            models = {m["name"]: m for m in runner.get_endpoints()}
            if not models:
                ui.write("Keine Modelle gespeichert.")
                return
            name = await ui.choose_one(list(models), "Modell auswählen")
            if name is None:
                return
            key = await ui.choose_one([key for key in models[name] if key != "name"], "Parameter auswählen")
            if key is None:
                return
            value = await ui.ask(f"Neuer Wert für {key}", secret=key == "api-key")
            if value is not None:
                runner.edit_llm_conf(name, key, value)
                ui.write(f"{name}: {key} gespeichert.")
        elif command == "/deleteendpoint":
            if len(arguments) != 1:
                ui.write("Verwendung: /deleteendpoint <name>")
            elif runner.model_store.get(arguments[0]) is None:
                ui.write("Modell nicht gefunden.")
            elif await ui.confirm(f"{arguments[0]} löschen?"):
                runner.delete_llm_config(arguments[0])
                ui.write(f"{arguments[0]} gelöscht.")
            else:
                ui.write("Löschen abgebrochen.")
        elif command == "/editserverconf":
            open_in_default_editor(runner.get_llm_server_config_path())
            ui.write("Serverkonfiguration im Editor geöffnet.")
        elif command in ("/startendpoint", "/restartendpoint", "/stopendpoint",
                         "/newendpoint", "/stopallendpnts", "/setautostartendpoint"):
            if command not in ("/stopallendpnts",) and len(arguments) != 1:
                ui.write(f"Verwendung: {command} <name>")
                return
            captured = io.StringIO()
            with redirect_stdout(captured):
                if command == "/newendpoint":
                    runner.create_new_llm_config(arguments[0])
                    result = f"Modell {arguments[0]} erstellt."
                elif command == "/setautostartendpoint":
                    if runner.model_store.get(arguments[0]) is None:
                        result = "Modell nicht gefunden."
                    else:
                        result = "Autostart gespeichert." if runner.set_autostart_endpoint(arguments[0]) else "Autostart fehlgeschlagen."
                elif command == "/stopallendpnts":
                    result = "\n".join(runner.stop_all_processes()) or "Keine laufenden Endpoints."
                else:
                    operation = {"/startendpoint": runner.create_endpoint,
                                 "/restartendpoint": runner.restart_process,
                                 "/stopendpoint": runner.stop_process}[command]
                    _, result = operation(arguments[0])
            ui.write(result)
        else:
            ui.write(f"Unbekannter Befehl: {command}.  /help zeigt alle Befehle.")

    ui = TerminalUI(runner, dispatch, commands=HELP, input=input, output=output)
    ui.write("LMRunner bereit. /help zeigt alle Befehle.")
    ui.run()
    return ui


def main_app():
    parser = argparse.ArgumentParser(description="LMRunner · local LLM inference endpoints")
    parser.add_argument("--termux", action="store_true", help="Use Termux model storage paths")
    args = parser.parse_args()
    console = Console()
    try:
        runner = LMRunner(termux_paths=args.termux)
    except (OSError, ValueError) as exc:
        console.print(f"[red]Cannot load LMRunner configuration: {escape(str(exc))}[/red]")
        return 1
    if sys.stdin.isatty() and sys.stdout.isatty():
        try:
            run_fullscreen(runner)
        finally:
            runner.stop_all_processes()
        return 0
    console.print(Panel.fit("[bold cyan]LMRunner[/bold cyan]\nLocal inference endpoints · /help for commands",
                            border_style="cyan"))
    print_help(console)
    try:
        while True:
            try:
                line = console.input("[bold cyan]lmrunner › [/bold cyan]").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if not line:
                continue
            if not line.startswith("/"):
                console.print("[yellow]Commands start with /. Type /help.[/yellow]")
                continue
            command, *arguments = line.split()
            command = command.lower()
            try:
                if command == "/help":
                    print_help(console)
                elif command == "/exit":
                    break
                elif command == "/getconfigpaths":
                    console.print(f"Models: {runner.get_llm_config_path()}\nServer: {runner.get_llm_server_config_path()}")
                elif command == "/editserverconf":
                    open_in_default_editor(runner.get_llm_server_config_path())
                elif command == "/refreshconf":
                    runner.refresh_config()
                    console.print("[green]Configuration reloaded.[/green]")
                elif command == "/updatemodels":
                    update_models(runner, console, console.input)
                elif command == "/listendpoints":
                    console.print(model_table(runner.get_endpoints(), runner.processes))
                elif command == "/editlmconf":
                    edit_model(runner, console, console.input)
                elif command in ("/startendpoint", "/restartendpoint", "/stopendpoint"):
                    if len(arguments) != 1:
                        console.print(f"[yellow]Usage: {command} <name>[/yellow]")
                    else:
                        operation = {
                            "/startendpoint": runner.create_endpoint,
                            "/restartendpoint": runner.restart_process,
                            "/stopendpoint": runner.stop_process,
                        }[command]
                        ok, message = operation(arguments[0])
                        console.print(f"[{'green' if ok else 'red'}]{escape(message)}[/]")
                elif command == "/newendpoint":
                    if len(arguments) != 1:
                        console.print("[yellow]Usage: /newendpoint <name>[/yellow]")
                    else:
                        runner.create_new_llm_config(arguments[0])
                        console.print(f"[green]Created {escape(arguments[0])}.[/green]")
                elif command == "/deleteendpoint":
                    if len(arguments) != 1:
                        console.print("[yellow]Usage: /deleteendpoint <name>[/yellow]")
                    elif runner.model_store.get(arguments[0]) is None:
                        console.print("[red]Model not found.[/red]")
                    elif console.input(f"Delete {escape(arguments[0])}? Type yes: ").strip().lower() == "yes":
                        runner.delete_llm_config(arguments[0])
                        console.print("[green]Model deleted.[/green]")
                elif command == "/stopallendpnts":
                    console.print("\n".join(runner.stop_all_processes()) or "No running endpoints.")
                elif command == "/llmstatus":
                    running = {name: proc for name, proc in runner.processes.items() if proc.poll() is None}
                    console.print(model_table([m for m in runner.get_endpoints() if m["name"] in running], running)
                                  if running else "No running endpoints.")
                elif command == "/setautostartendpoint":
                    if len(arguments) != 1:
                        console.print("[yellow]Usage: /setautostartendpoint <name>[/yellow]")
                    elif runner.model_store.get(arguments[0]) is None:
                        console.print("[red]Model not found.[/red]")
                    elif runner.set_autostart_endpoint(arguments[0]):
                        console.print("[green]Autostart saved.[/green]")
                else:
                    console.print(f"[yellow]Unknown command: {escape(command)}. Type /help.[/yellow]")
            except (OSError, ValueError) as exc:
                console.print(f"[red]{escape(str(exc))}[/red]")
    finally:
        runner.stop_all_processes()
        console.print("[dim]Endpoints stopped. Goodbye.[/dim]")
    return 0


def main():
    return main_app()


if __name__ == "__main__":
    sys.exit(main())
