"""本地日志目录。"""

import os
from pathlib import Path


def get_data_dir() -> Path:
    override = os.environ.get("FRETSCAN_DATA_DIR", "").strip()
    return Path(override) if override else Path.home() / ".fretscan"
