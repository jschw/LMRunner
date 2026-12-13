"""Standalone About window for the tray application."""

import tkinter as tk
from importlib.metadata import PackageNotFoundError, version
from tkinter import ttk
import webbrowser


def main():
    try:
        app_version = version("lmrunner")
    except PackageNotFoundError:
        app_version = "unknown"

    window = tk.Tk()
    window.title("About LMRunner")
    window.resizable(False, False)
    content = ttk.Frame(window, padding=24)
    content.pack(fill="both", expand=True)
    ttk.Label(content, text="LMRunner", font=("TkDefaultFont", 18, "bold")).pack(pady=(0, 8))
    ttk.Label(content, text=f"Version {app_version}").pack()
    ttk.Label(content, text="Created by Julian Schweigert").pack(pady=(8, 12))
    ttk.Button(content, text="GitHub: jschw/LMRunner",
               command=lambda: webbrowser.open("https://github.com/jschw/LMRunner")).pack()
    ttk.Button(content, text="Close", command=window.destroy).pack(pady=(16, 0))
    window.mainloop()


if __name__ == "__main__":
    main()
