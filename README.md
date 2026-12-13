# LMRunner
LMRunner is a lightweight CLI for starting and managing local LLM inference endpoints backed by `llama.cpp`.

## Installation

### From source
```bash
git clone https://github.com/jschw/LMRunner.git
cd LMRunner
python -m pip install -e .
```

### With pip
If you want to compile llama-server by yourself or just download the binaries, just do:

```bash
python -m pip install --upgrade lmrunner
```
You will have to set the path according in `llm_server_config.json`.
Standard path of llama.cpp is <localhome>/lmrunner/Llamacpp/llama.cpp/build/bin/llama-server .
New installations default to the native `llama-server` executable; the
Python bindings are optional and can be enabled in `llm_server_config.json`.
Server stdout/stderr is written to private, separate `endpoint-<hash>.log`
files alongside the configuration files (see `/getconfigpaths`), so server
output cannot overwrite the TUI. The former shared `endpoints.log` is left
untouched; older entries cannot be attributed to individual endpoints.

If you want to install the python-bindings for llama.cpp (easier but may not up-to-date):
```bash
python -m pip install --upgrade lmrunner[llamacppbindings]
```

### Run
```bash
lmrunner
```

### Tray und Web-Oberfläche

```bash
python -m pip install -e '.[gui]'
lmrunner-gui
# oder: python src/lmrunner/lmrunner_gui.py
```

Der GUI-Einstieg startet ein Tray-Icon und einen Webserver ausschließlich auf
`127.0.0.1` mit zufälligem Port. **Configuration** öffnet die Web-UI im
Standardbrowser. Über das Tray lassen sich gespeicherte Modelle starten,
laufende Endpoints einzeln oder gemeinsam stoppen und LMRunner mit **Quit**
beenden (dabei werden alle gestarteten Endpoints gestoppt). Die Web-UI bietet
Status, Start/Stop/Neustart, Live-Logs, Modellverwaltung als Formular oder
JSON-Rohtext und Servereinstellungen einschließlich Autostart und
`llama-server-path`. Änderungen an laufenden Modellen gelten erst nach Neustart
des Endpoints. Der GUI-Einstieg benötigt eine grafische Sitzung mit Tray-Unterstützung;
der bestehende `lmrunner`-Befehl bleibt unabhängig davon verfügbar.

**Modelle aktualisieren** lädt den Katalog auf Knopfdruck aus dem öffentlichen
GitHub-Repository. Erst nach der Auswahl und Bestätigung werden ausgewählte
Modelle importiert; bestehende Einträge mit gleichem Namen werden vollständig
überschrieben. Bei fehlender Netzwerkverbindung bleiben lokale Daten unverändert.
Auch `/updatemodels` in der TUI lädt jetzt von GitHub statt aus dem mitgelieferten
Katalog. Die Web-UI ist nur lokal erreichbar und verlangt für Schreibzugriffe
denselben Browser-Ursprung; sie ist nicht für die Freigabe im LAN gedacht.

## Commands
In a terminal, LMRunner occupies the full window: output scrolls in the
center, the slash prompt stays at the bottom, and running endpoints appear
in the header. Commands start with `/`. Tab completes commands and endpoint
names; ↑/↓ navigate command history, and PgUp/PgDn or the mouse wheel scroll
the output even while the prompt is active. Mouse selection may require
holding Shift while LMRunner is open. The scrollbar itself is not clickable
or draggable. Use Ctrl-C, Ctrl-D or `/exit` to stop
started endpoints and leave the application. `/updatemodels` uses a checkbox
list (↑/↓ move, Space selects, Enter imports, Esc cancels); `/editlmconf`
opens a model/parameter picker with a masked API-key field. When stdin or
stdout is piped, LMRunner keeps its simple line-oriented prompt instead.
Use `lmrunner --help` for startup options, including `--termux`.
In the full-screen interface, `/logs <name>` opens a live log pane for one
saved endpoint; `/logs` hides it. Switching names does not stop other
endpoints, and restarting an endpoint appends to its log. The pane shows
up to the latest 64 KiB and refreshes approximately once per second. Scroll
the log with the mouse wheel; new output follows automatically at the bottom.

| Command | Function |
| --- | --- |
| `/getconfigpaths` | Output the model and server config paths. |
| `/editlmconf` | Select a saved model and edit one of its parameters. |
| `/newendpoint <name>` | Create a local model configuration. |
| `/deleteendpoint <name>` | Delete a saved model after confirmation. |
| `/editserverconf` | Open `llm_server_config.json` in the default text editor. |
| `/refreshconf` | Reload the saved models and server settings. |
| `/updatemodels` | Select which models from the bundled JSON catalog to import. |
| `/listendpoints` | List all available LLM endpoint configs. |
| `/startendpoint <name>` | Start a specific LLM endpoint by config name. |
| `/restartendpoint <name>` | Restart a specific LLM endpoint by config name. |
| `/stopendpoint <name>` | Stop a specific LLM endpoint by config name. |
| `/stopallendpnts` | Stop all LLM inference endpoints. |
| `/llmstatus` | Show the status of local LLM inference endpoints. |
| `/logs <name>` | Show one endpoint's live output in the full-screen UI; `/logs` hides it. |
| `/setautostartendpoint <name>` | Set a specific LLM endpoint for autostart on next startup. |
| `/help` | Show the help message. |
| `/exit` | Exit the CLI and stop running endpoints. |

Model configurations are saved in `llm_config.json` in your user configuration
directory (see `/getconfigpaths`). `/editlmconf` asks whether to edit in
LMRunner or open the whole JSON file in its associated external application.
In LMRunner, it offers every parameter present in the selected entry. Changes
to a running endpoint take effect after `/restartendpoint <name>`.
An existing `models.sqlite3` is ignored and is not migrated or deleted.

`/updatemodels` needs access to GitHub. In the piped/non-interactive fallback, enter
one or more numbers separated by commas to import just those entries.
Importing a name already in the JSON file **replaces its entire configuration**,
including your local changes; cancelling the dialog (or pressing Enter at
the fallback prompt) changes nothing. No models are imported
automatically. Server settings and autostart remain in
`llm_server_config.json`.
