"""本地应用运行配置。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from pydantic import BaseModel


class AppSettings(BaseModel):
    host: str = "127.0.0.1"
    port: int = 8765
    data_dir: str = ".tabforge_data"


def get_project_root() -> Path:
    return Path(__file__).resolve().parent.parent


def get_data_dir(settings: AppSettings | None = None) -> Path:
    env_dir = os.environ.get("TABFORGE_DATA_DIR", "").strip()
    if env_dir:
        root = Path(env_dir)
    else:
        rel = settings.data_dir if settings else ".tabforge_data"
        root = get_project_root() / rel
    root.mkdir(parents=True, exist_ok=True)
    return root


def get_settings_path() -> Path:
    return get_data_dir() / "settings.json"


def load_settings() -> AppSettings:
    path = get_settings_path()
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return AppSettings.model_validate(data)
        except Exception:
            pass
    return AppSettings()


def save_settings(settings: AppSettings) -> AppSettings:
    path = get_settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        settings.model_dump_json(indent=2),
        encoding="utf-8",
    )
    return settings
