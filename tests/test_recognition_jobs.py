"""离线快速验证。运行 python -m pytest -v tests/test_recognition_jobs.py。"""

from pathlib import Path
from queue import Queue
from threading import Event
from time import monotonic, sleep
from unittest.mock import patch

from fastapi.testclient import TestClient

from tabforge.api.app import create_app
from tabforge.log_store import log_event, read_recent_logs
from tabforge.recognition import (
    RecognitionCancelled,
)
from tests.fixtures_generator import (
    make_vector_staff_plus_tab_pdf,
)


def test_task_api(tmp_path, monkeypatch):
    monkeypatch.setenv("TABFORGE_DATA_DIR", str(tmp_path))
    client = TestClient(create_app())
    assert client.get("/api/logs").json()["lines"] == []
    sid = client.post(
        "/api/sessions",
        files={
            "files": ("score.pdf", make_vector_staff_plus_tab_pdf(), "application/pdf")
        },
    ).json()["session_id"]
    base = f"/api/sessions/{sid}/recognize"

    def status():
        return client.get(base + "/status").json()

    def wait_for(expected, seconds=3):
        deadline = monotonic() + seconds
        while monotonic() < deadline:
            data = status()
            if data["status"] == expected:
                return data
            sleep(0.02)
        raise AssertionError(data)

    entered = Event()

    def slow_local(*args, cancel_event, on_progress, **kwargs):
        on_progress(
            dict(stage="recognize", stage_label="本地识谱", percent=10, log="开始识谱")
        )
        log_event("开始本地识谱")
        entered.set()
        cancel_event.wait(5)
        raise RecognitionCancelled("已中断识别")

    assert status()["status"] == "idle"
    with patch("tabforge.api.app.recognize_documents", slow_local):
        assert client.post(base + "/start").json()["status"] == "running"
        assert entered.wait(5)
        assert status()["stage"] == "recognize"
        assert client.post(base + "/cancel").json()["cancelled"]
        cancelled = wait_for("cancelled", 1.5)
        assert cancelled["result"] is None
        assert not (tmp_path / "sessions" / sid / "score.json").exists()

    logs = client.get("/api/logs?lines=2").json()
    assert Path(logs["log_file"]) == tmp_path / "logs" / "tabforge.log"
    assert len(logs["lines"]) == 2 and "已中断" in logs["lines"][-1]
    assert client.post(base + "/start").json()["status"] == "running"
    done = wait_for("done", 10)
    assert done["percent"] == 100
    assert set(done["result"]) == {"session_id", "score", "summary", "pages"}
    assert client.get(f"/api/sessions/{sid}/pages/0").status_code == 200
    assert client.delete(f"/api/sessions/{sid}").is_success


def test_replace_and_delete(tmp_path, monkeypatch):
    monkeypatch.setenv("TABFORGE_DATA_DIR", str(tmp_path))
    client = TestClient(create_app())
    sid = client.post("/api/sessions/demo").json()["session_id"]
    base = f"/api/sessions/{sid}"
    events = Queue()
    stopped = Queue()

    def recognize(*args, cancel_event, **kwargs):
        events.put(cancel_event)
        if cancel_event.wait(5):
            stopped.put(cancel_event)
            raise RecognitionCancelled("已中断识别")
        raise AssertionError("未收到取消信号")

    with patch("tabforge.api.app.recognize_documents", recognize):
        assert client.post(base + "/recognize/start").is_success
        first = events.get(timeout=2)
        assert client.post(base + "/recognize/start").is_success
        second = events.get(timeout=2)
        assert stopped.get(timeout=2) is first
        assert not second.is_set()
        assert client.delete(base).is_success
        assert stopped.get(timeout=2) is second
        assert client.get(base + "/recognize/status").status_code == 404


def test_log_rotation_and_directory_switch(tmp_path, monkeypatch):
    monkeypatch.setenv("TABFORGE_DATA_DIR", str(tmp_path))
    log_event("首条")
    path, _ = read_recent_logs()
    for _ in range(4):
        path.write_bytes(b"x" * (2 * 1024 * 1024))
        line = log_event("滚动测试")
    assert read_recent_logs() == (path, [line])
    assert len(list(path.parent.glob("tabforge.log.*"))) == 3
    monkeypatch.setenv("TABFORGE_DATA_DIR", str(tmp_path / "other"))
    assert read_recent_logs()[1] == []
    new_line = log_event("新目录")
    assert read_recent_logs()[1] == [new_line]
    assert path.read_text(encoding="utf8").strip() == line
