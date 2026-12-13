"""Loopback-only API for the tray application's browser interface."""

import errno
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from urllib.parse import parse_qs, urlsplit


def start_web(runner, lock):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def reply(self, status, data):
            payload = json.dumps(data).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(payload)

        def guarded(self, write=False):
            host = f"127.0.0.1:{self.server.server_port}"
            if self.headers.get("Host") != host:
                self.reply(403, {"error": "Invalid host."})
                return False
            origin = self.headers.get("Origin")
            if (origin and origin != f"http://{host}") or (write and (
                origin != f"http://{host}" or
                self.headers.get("Content-Type", "").split(";")[0] != "application/json"
            )):
                self.reply(403, {"error": "Invalid origin."})
                return False
            return True

        def do_GET(self):
            if not self.guarded():
                return
            url = urlsplit(self.path)
            assets = {"/": ("index.html", "text/html; charset=utf-8"),
                      "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                      "/style.css": ("style.css", "text/css; charset=utf-8")}
            if url.path in assets:
                filename, mime = assets[url.path]
                payload = resources.files("lmrunner").joinpath("gui_static", filename).read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(payload)
                return
            try:
                with lock:
                    if url.path == "/api/state":
                        result = {
                            "models": runner.get_endpoints(),
                            "running": {name: proc.pid for name, proc in runner.processes.items()
                                        if proc.poll() is None},
                            "paths": {"models": str(runner.get_llm_config_path()),
                                      "settings": str(runner.get_llm_server_config_path())},
                        }
                    elif url.path == "/api/models/raw":
                        path = runner.get_llm_config_path()
                        result = {"text": path.read_text(encoding="utf-8") if path.exists() else "[]"}
                    elif url.path == "/api/models":
                        result = {"models": runner.get_endpoints()}
                    elif url.path == "/api/settings":
                        result = {"settings": runner.get_llm_server_config()}
                    elif url.path == "/api/catalog":
                        self.server.catalog = None
                        self.server.catalog = runner.get_model_catalog()
                        result = {"models": self.server.catalog}
                    elif url.path == "/api/log":
                        name = parse_qs(url.query).get("name", [""])[0]
                        if runner.model_store.get(name) is None:
                            raise ValueError("Unknown model.")
                        try:
                            fd = os.open(runner.endpoint_log_path(name), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                            with os.fdopen(fd, "rb") as log:
                                log.seek(0, os.SEEK_END)
                                log.seek(max(0, log.tell() - 65536))
                                text = log.read(65536).decode("utf-8", errors="replace")
                        except OSError as exc:
                            if exc.errno not in (errno.ENOENT, errno.ELOOP):
                                raise
                            text = ""
                        result = {"text": text}
                    else:
                        self.reply(404, {"error": "Not found."})
                        return
                self.reply(200, result)
            except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
                self.reply(400, {"error": str(exc)})
            except OSError as exc:
                self.reply(502, {"error": str(exc)})

        def do_POST(self):
            if not self.guarded(write=True):
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 2 * 1024 * 1024:
                    raise ValueError("Invalid request size.")
                body = json.loads(self.rfile.read(size))
                if not isinstance(body, dict):
                    raise ValueError("Expected JSON object.")
                with lock:
                    result = self.change(urlsplit(self.path).path, body)
                self.reply(200, result)
            except (ValueError, TypeError, KeyError, AttributeError) as exc:
                self.reply(400, {"error": str(exc)})
            except OSError as exc:
                self.reply(500, {"error": str(exc)})

        def change(self, path, body):
            if path == "/api/action":
                action = body.get("action")
                name = body.get("name")
                if action == "refresh":
                    runner.refresh_config()
                    return {"ok": True}
                if action == "stop-all":
                    return {"ok": True, "message": "\n".join(runner.stop_all_processes())}
                if not isinstance(name, str):
                    raise ValueError("Model name required.")
                if action == "start":
                    ok, message = runner.create_endpoint(name)
                elif action == "stop":
                    ok, message = runner.stop_process(name)
                elif action == "restart":
                    ok, message = runner.restart_process(name)
                else:
                    raise ValueError("Unknown action.")
                return {"ok": ok, "message": message}
            if path == "/api/models":
                action, name = body.get("action"), body.get("name")
                if not isinstance(name, str) or not name.strip():
                    raise ValueError("Model name required.")
                if action == "create":
                    runner.create_new_llm_config(name)
                elif action == "save":
                    model = body.get("model")
                    if not isinstance(model, dict) or model.get("name") != name or runner.model_store.get(name) is None:
                        raise ValueError("Invalid model edit.")
                    runner.model_store.save(model)
                elif action == "rename":
                    if name in runner.processes:
                        raise ValueError("Stop this endpoint before renaming it.")
                    if not runner.rename_llm_config(name, body.get("new_name")):
                        raise ValueError("Unknown model.")
                elif action == "delete":
                    if name in runner.processes:
                        raise ValueError("Stop this endpoint before deleting it.")
                    if not runner.delete_llm_config(name):
                        raise ValueError("Unknown model.")
                else:
                    raise ValueError("Unknown action.")
                return {"ok": True}
            if path == "/api/models/raw":
                models = json.loads(body["text"])
                running = set(runner.processes)
                if running - {m.get("name") for m in models if isinstance(m, dict)}:
                    raise ValueError("Cannot remove running models.")
                runner.model_store.replace_all(models)
                return {"ok": True}
            if path == "/api/import":
                names = body.get("names")
                catalog = self.server.catalog
                if catalog is None or not isinstance(names, list) or not names or any(
                    not isinstance(name, str) for name in names
                ) or len(set(names)) != len(names):
                    raise ValueError("Choose models from the downloaded catalog first.")
                selected = [model for model in catalog if model["name"] in names]
                if len(selected) != len(names):
                    raise ValueError("Unknown catalog selection.")
                return {"count": runner.import_models(selected)}
            if path == "/api/settings":
                runner.save_server_config(body)
                return {"ok": True}
            raise ValueError("Unknown route.")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.catalog = None
    return server
