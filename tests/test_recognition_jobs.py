"""离线快速验证。运行 python -m pytest -v tests/test_recognition_jobs.py。"""

from pathlib import Path
from queue import Queue
from threading import Barrier, Event
from time import monotonic, sleep
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from tabforge.api.app import create_app
from tabforge.config import VlmSettings
from tabforge.log_store import log_event, read_recent_logs
from tabforge.models.score import Bar, BarWarning, ScoreDocument, SourceBox, Track
from tabforge.recognition import (
    RecognitionCancelled,
    load_inputs,
    review_flagged_bars_with_vlm,
)
from tests.fixtures_generator import (
    make_numeric_tab_png,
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

    entered, release = Event(), Event()

    def slow_request(*args, **kwargs):
        entered.set()
        release.wait(10)
        raise httpx.ReadTimeout("mock")

    assert status()["status"] == "idle"
    with patch("tabforge.recognition.vlm_client._request", slow_request):
        try:
            assert (
                client.post(base + "/start", json={"engine_mode": "vlm_full"}).json()[
                    "status"
                ]
                == "running"
            )
            assert entered.wait(5)
            assert status()["stage"] == "recognize"
            assert client.post(base + "/cancel").json()["cancelled"]
            cancelled = wait_for("cancelled", 1.5)
            assert cancelled["result"] is None
            assert 0 < len(cancelled["recent_logs"]) <= 12
            assert not (tmp_path / "sessions" / sid / "score.json").exists()
        finally:
            release.set()

    logs = client.get("/api/logs?lines=2").json()
    assert Path(logs["log_file"]) == tmp_path / "logs" / "tabforge.log"
    assert len(logs["lines"]) == 2 and "已中断" in logs["lines"][-1]
    assert client.post(base + "/start").json()["status"] == "running"
    done = wait_for("done", 10)
    assert done["percent"] == 100
    assert set(done["result"]) == {"session_id", "score", "summary", "pages"}
    assert client.get(f"/api/sessions/{sid}/pages/0").status_code == 200
    assert client.delete(f"/api/sessions/{sid}").is_success


def test_review_concurrency(tmp_path, monkeypatch):
    monkeypatch.setenv("TABFORGE_DATA_DIR", str(tmp_path))
    pages = load_inputs([("sample.png", make_numeric_tab_png())])
    bars = [
        Bar(
            index=i,
            source_slice=SourceBox(x=10 * i, y=0, w=10, h=10, coord_unit="px"),
            warnings=[BarWarning(code="LOW_CONFIDENCE", message="test")],
        )
        for i in range(8)
    ]
    score = ScoreDocument(tracks=[Track(bars=bars)])
    barrier = Barrier(3, timeout=3)
    progress = []

    def request(req):
        barrier.wait()
        raise httpx.ReadTimeout("mock")

    _, accepted = review_flagged_bars_with_vlm(
        pages,
        score,
        VlmSettings(),
        transport=httpx.MockTransport(request),
        on_progress=lambda n, total, label: progress.append((n, total)),
    )
    assert accepted == 0
    assert progress == [(n, 6) for n in range(1, 7)]
    assert sum("ReadTimeout" in line for line in read_recent_logs()[1]) == 6

    def valid_review(*args):
        beat = {"duration": 4, "notes": [[1, 3]], "confidence": 0.99}
        return {"bars": [{"beats": [beat] * 4}]}

    with patch("tabforge.recognition.vlm_client._vision", valid_review):
        updated, accepted = review_flagged_bars_with_vlm(pages, score, VlmSettings())
    assert accepted == 6
    assert all(not bar.beats for bar in score.tracks[0].bars)
    assert [len(b.beats) for b in updated.tracks[0].bars] == [4] * 6 + [0] * 2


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
