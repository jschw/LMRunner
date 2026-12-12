"""Persistent model configurations and the bundled import catalog."""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
from contextlib import closing
from importlib import resources
from pathlib import Path


def _validated(models: list[dict]) -> list[dict]:
    if not isinstance(models, list):
        raise ValueError("Model configurations must be a list.")
    names = set()
    for model in models:
        if not isinstance(model, dict) or not isinstance(model.get("name"), str) or not model["name"].strip():
            raise ValueError("Each model needs a non-empty name.")
        if model["name"] in names:
            raise ValueError(f"Duplicate model name: {model['name']}")
        names.add(model["name"])
    return models


def load_catalog() -> list[dict]:
    with resources.files("lmrunner").joinpath("model_catalog.json").open(encoding="utf-8") as file:
        return _validated(json.load(file))


class ModelStore:
    def __init__(self, config_dir: Path):
        config_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = config_dir / "models.sqlite3"
        legacy = config_dir / "llm_config.json"
        if not self.db_path.exists():
            models = _validated(json.loads(legacy.read_text(encoding="utf-8"))) if legacy.exists() else []
            fd, temp_path = tempfile.mkstemp(prefix=".models-", suffix=".sqlite3", dir=config_dir)
            os.close(fd)
            try:
                with closing(sqlite3.connect(temp_path)) as db, db:
                    db.execute("CREATE TABLE models (name TEXT PRIMARY KEY, config TEXT NOT NULL)")
                    db.executemany(
                        "INSERT INTO models VALUES (?, ?)",
                        [(model["name"], json.dumps(model)) for model in models],
                    )
                # shortcut: simultaneous first-run processes can race; lock if multi-instance startup is supported.
                os.replace(temp_path, self.db_path)
            finally:
                Path(temp_path).unlink(missing_ok=True)
        if os.name == "posix":
            self.db_path.chmod(0o600)

    def list_models(self) -> list[dict]:
        with closing(sqlite3.connect(self.db_path)) as db:
            return [json.loads(row[0]) for row in db.execute("SELECT config FROM models ORDER BY name")]

    def get(self, name: str) -> dict | None:
        with closing(sqlite3.connect(self.db_path)) as db:
            row = db.execute("SELECT config FROM models WHERE name = ?", (name,)).fetchone()
            return json.loads(row[0]) if row else None

    def save(self, model: dict) -> None:
        _validated([model])
        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.execute("INSERT OR REPLACE INTO models VALUES (?, ?)", (model["name"], json.dumps(model)))

    def import_models(self, models: list[dict]) -> int:
        _validated(models)
        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.executemany(
                "INSERT OR REPLACE INTO models VALUES (?, ?)",
                [(model["name"], json.dumps(model)) for model in models],
            )
        return len(models)

    def delete(self, name: str) -> bool:
        with closing(sqlite3.connect(self.db_path)) as db, db:
            return db.execute("DELETE FROM models WHERE name = ?", (name,)).rowcount > 0

    def rename(self, old: str, new: str) -> bool:
        _validated([{"name": new}])
        with closing(sqlite3.connect(self.db_path)) as db, db:
            row = db.execute("SELECT config FROM models WHERE name = ?", (old,)).fetchone()
            if not row:
                return False
            if old != new and db.execute("SELECT 1 FROM models WHERE name = ?", (new,)).fetchone():
                raise ValueError(f"Model '{new}' already exists.")
            model = json.loads(row[0])
            model["name"] = new
            db.execute("DELETE FROM models WHERE name = ?", (old,))
            db.execute("INSERT INTO models VALUES (?, ?)", (new, json.dumps(model)))
            return True
