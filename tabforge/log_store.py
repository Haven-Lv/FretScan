"""线程安全的本地滚动日志。"""

import logging
from collections import deque
from contextlib import closing, contextmanager
from contextvars import ContextVar
from logging.handlers import RotatingFileHandler
from pathlib import Path
from threading import Lock
from time import strftime

from .config import get_data_dir

_lock = Lock()
_session = ContextVar("log_session", default=None)


@contextmanager
def session_logs(session_id, receive=None):
    """只收集当前识谱线程的日志，避免混入其他会话的记录。"""
    token = _session.set((session_id, receive))
    try:
        yield
    finally:
        _session.reset(token)


def _path() -> Path:
    return get_data_dir() / "logs" / "tabforge.log"


def log_event(message: str, level: str = "INFO") -> str:
    context = _session.get()
    if context:
        message = f"[{context[0]}] {message}"
    level = level.upper()
    line = f"[{strftime('%H:%M:%S')}] [{level}] {' '.join(message.splitlines())}"
    try:
        _append(line, level)
    except OSError:
        # 日志目录不可写时，仍允许识别和内存进度更新。
        logging.getLogger(__name__).warning("无法写入识谱日志", exc_info=True)
    if context and context[1]:
        context[1](line)
    return line


def _append(line, level):
    with _lock:
        path = _path()
        path.parent.mkdir(parents=True, exist_ok=True)
        # 每次释放文件句柄，允许 Windows 下切换或清理数据目录。
        with closing(
            RotatingFileHandler(
                path, maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8"
            )
        ) as handler:
            handler.handle(
                logging.LogRecord(
                    "tabforge",
                    getattr(logging, level, logging.INFO),
                    "",
                    0,
                    line,
                    (),
                    None,
                )
            )


def read_recent_logs(lines: int = 120) -> tuple[Path, list[str]]:
    with _lock:
        path = _path()
        if lines <= 0 or not path.exists():
            return path, []
        with path.open(encoding="utf-8") as stream:
            return path, [
                line.rstrip() for line in deque(stream, maxlen=min(lines, 2097152))
            ]
