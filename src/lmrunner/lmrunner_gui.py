"""Tray entry point for LMRunner's local browser interface."""

import argparse
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path

import pystray
from PIL import Image, ImageDraw

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lmrunner.gui_web import start_web
from lmrunner.lm_runner_core import LMRunner


def make_menu(runner, lock, url, quit_callback):
    def callback(operation, name):
        return lambda icon, item: run(operation, name)

    def start_items():
        with lock:
            items = tuple(pystray.MenuItem(model["name"], callback(runner.create_endpoint, model["name"]))
                          for model in runner.get_endpoints())
            return items or (pystray.MenuItem("No models saved", None, enabled=False),)

    def running_items():
        with lock:
            names = [name for name, proc in runner.processes.items() if proc.poll() is None]
        return tuple(pystray.MenuItem(name, callback(runner.stop_process, name))
                     for name in names) + (pystray.MenuItem("Stop all", lambda icon, item: run(
                         runner.stop_all_processes), enabled=bool(names)),)

    def run(operation, *args):
        with lock:
            operation(*args)

    return pystray.Menu(lambda: (
        pystray.MenuItem("Start Endpoint", pystray.Menu(start_items)),
        pystray.MenuItem("Running", pystray.Menu(running_items)),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Configuration", lambda icon, item: webbrowser.open(url)),
        pystray.MenuItem("About", lambda icon, item: subprocess.Popen(
            [sys.executable, str(Path(__file__).with_name("about_window.py"))])),
        pystray.MenuItem("Quit", lambda icon, item: quit_callback(icon)),
    ))


def make_icon():
    image = Image.new("RGBA", (64, 64), "#122238")
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((5, 5, 58, 58), radius=14, fill="#122238")
    draw.rounded_rectangle((13, 15, 20, 48), radius=3, fill="#5ce4c4")
    draw.line(((24, 48), (34, 19), (44, 39), (54, 19)), fill="#5ce4c4", width=6)
    return image


def watch_menu(icon, runner, lock, stopped, dispatch):
    def update():
        if not stopped.is_set():
            icon.update_menu()

    previous = None
    while not stopped.wait(1):
        try:
            with lock:
                state = (tuple(model["name"] for model in runner.get_endpoints()),
                         tuple(name for name, process in runner.processes.items() if process.poll() is None))
            if state != previous:
                previous = state
                dispatch(update)
        except (OSError, ValueError):
            continue


def main(argv=None):
    parser = argparse.ArgumentParser(description="LMRunner · tray and local web interface")
    parser.add_argument("--termux", action="store_true", help="Use Termux model storage paths")
    args = parser.parse_args(argv)
    runner = LMRunner(termux_paths=args.termux)
    lock = threading.RLock()
    try:
        server = start_web(runner, lock)
    except Exception:
        runner.stop_all_processes()
        raise
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_port}/"
    closed = False
    stopped = threading.Event()

    def quit_app(icon):
        nonlocal closed
        if closed:
            return
        closed = True
        stopped.set()
        with lock:
            runner.stop_all_processes()
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
        if icon is not None:
            icon.stop()

    icon = None
    try:
        icon = pystray.Icon("LMRunner", make_icon(), "LMRunner", make_menu(runner, lock, url, quit_app))
        def setup(icon):
            icon.visible = True
            if sys.platform == "darwin":
                from PyObjCTools.AppHelper import callAfter
                dispatch = callAfter
            else:
                dispatch = lambda action: action()
            watch_menu(icon, runner, lock, stopped, dispatch)
        icon.run(setup=setup)
    finally:
        quit_app(icon)
    return 0


if __name__ == "__main__":
    sys.exit(main())
