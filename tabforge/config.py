"""应用运行配置与通用多模态视觉接口设置持久化。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from pydantic import BaseModel, Field


class VlmSettings(BaseModel):
    """通用 OpenAI 兼容多模态视觉接口配置（同时兼容 Ollama /v1、Qwen-VL、硅基流动、OpenAI 等）。"""

    enabled: bool = False
    base_url: str = "http://127.0.0.1:11434/v1"
    api_key: str = ""
    model: str = "qwen2.5vl:7b"
    mode: str = Field(
        default="hybrid",
        description="识别协作模式：hybrid（仅复核低置信度/异常小节）或 full（整页视觉识别）",
    )
    timeout_sec: float = 120.0
    max_tokens: int = 16384


class AppSettings(BaseModel):
    host: str = "127.0.0.1"
    port: int = 8765
    data_dir: str = ".tabforge_data"
    vlm: VlmSettings = Field(default_factory=VlmSettings)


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
