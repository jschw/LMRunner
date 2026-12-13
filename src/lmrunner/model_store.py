"""Persistent model configurations and the bundled import catalog."""

from __future__ import annotations

import json
import os
import tempfile
from urllib import request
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
    url = "https://raw.githubusercontent.com/jschw/LMRunner/main/src/lmrunner/model_catalog.json"
    with request.urlopen(url, timeout=10) as response:
        data = response.read(2 * 1024 * 1024 + 1)
    if len(data) > 2 * 1024 * 1024:
        raise ValueError("Model catalog exceeds 2 MiB.")
    return _validated(json.loads(data.decode("utf-8")))


class ModelStore:
    def __init__(self, config_dir: Path):
        config_dir.mkdir(parents=True, exist_ok=True)
        self.config_path = config_dir / "llm_config.json"

    def list_models(self) -> list[dict]:
        if not self.config_path.exists():
            return []
        # shortcut: symlink targets keep their own permissions; require a policy if shared configs are supported.
        if os.name == "posix" and not self.config_path.is_symlink():
            self.config_path.chmod(0o600)
        return sorted(_validated(json.loads(self.config_path.read_text(encoding="utf-8"))),
                      key=lambda model: model["name"])

    def get(self, name: str) -> dict | None:
        return next((model for model in self.list_models() if model["name"] == name), None)

    def _write(self, models: list[dict]) -> None:
        fd, temp_path = tempfile.mkstemp(prefix=".llm-config-", suffix=".json",
                                          dir=self.config_path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                json.dump(models, file, indent=4)
                file.write("\n")
            os.replace(temp_path, self.config_path)
        finally:
            Path(temp_path).unlink(missing_ok=True)

    def ensure_config(self) -> None:
        if not self.config_path.exists():
            self._write([])

    def replace_all(self, models: list[dict]) -> None:
        self._write(_validated(models))

    def save(self, model: dict) -> None:
        _validated([model])
        # shortcut: concurrent writers can overwrite each other; add a file lock if multi-instance editing is needed.
        models = [item for item in self.list_models() if item["name"] != model["name"]]
        self._write(models + [model])

    def import_models(self, models: list[dict]) -> int:
        _validated(models)
        names = {model["name"] for model in models}
        existing = [item for item in self.list_models() if item["name"] not in names]
        if models:
            self._write(existing + models)
        return len(models)

    def delete(self, name: str) -> bool:
        models = self.list_models()
        remaining = [model for model in models if model["name"] != name]
        if len(remaining) == len(models):
            return False
        self._write(remaining)
        return True

    def rename(self, old: str, new: str) -> bool:
        _validated([{"name": new}])
        models = self.list_models()
        if not any(model["name"] == old for model in models):
            return False
        if old != new and any(model["name"] == new for model in models):
            raise ValueError(f"Model '{new}' already exists.")
        for model in models:
            if model["name"] == old:
                model["name"] = new
        self._write(models)
        return True
