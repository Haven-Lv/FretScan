from threading import Event

import pytest

from fretscan.log_store import log_event, read_recent_logs
from fretscan.recognition import RecognitionCancelled, recognize_documents
from tests.fixtures_generator import make_vector_staff_plus_tab_pdf


def test_local_cancel_and_retry(tmp_path, monkeypatch):
    monkeypatch.setenv("FRETSCAN_DATA_DIR", str(tmp_path))
    inputs = [("score.pdf", make_vector_staff_plus_tab_pdf())]
    event = Event()

    def cancel(progress):
        if progress["stage"] == "recognize":
            event.set()

    with pytest.raises(RecognitionCancelled):
        recognize_documents(inputs, on_progress=cancel, cancel_event=event)
    progress = []
    result = recognize_documents(inputs, on_progress=progress.append)
    assert result.summary["bar_count"] == 2
    assert progress[-1]["percent"] == 100


def test_log_rotation_and_directory_switch(tmp_path, monkeypatch):
    monkeypatch.setenv("FRETSCAN_DATA_DIR", str(tmp_path))
    log_event("首条")
    path, _ = read_recent_logs()
    for _ in range(4):
        path.write_bytes(b"x" * (2 * 1024 * 1024))
        line = log_event("滚动测试")
    assert read_recent_logs() == (path, [line])
    assert len(list(path.parent.glob("fretscan.log.*"))) == 3
    monkeypatch.setenv("FRETSCAN_DATA_DIR", str(tmp_path / "other"))
    assert read_recent_logs()[1] == []
    new_line = log_event("新目录")
    assert read_recent_logs()[1] == [new_line]
    assert path.read_text(encoding="utf8").strip() == line
