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


def test_vector_pdf_segmented_strings_filled_beams_stems_harmonics_and_capo():
    import pymupdf as fitz
    from fretscan.models.score import Bar, Beat
    from fretscan.recognition.pdf_vector import _quantize, parse_metadata_from_lines

    assert parse_metadata_from_lines(["Capo fret 2", "tempo = 77"]) == {
        "capo": 2,
        "tempo": 77,
    }

    # 构造模拟 Guitar Pro 矢量导出特征的 PDF：
    # 1. 每根弦在品位数字处断开成多段短于 25% 页宽的共线线段；
    # 2. 1/2 弦音符符杆向下穿出 6 弦直达符杠（不能误切为小节线）；
    # 3. 符杠由 4 条直线围成实心填充条（不能重复计成 16 分）；
    # 4. 包含 <12>/<7> 自然泛音与 Capo fret 2 元数据。
    doc = fitz.open()
    page = doc.new_page(width=600, height=400)
    page.insert_text((40, 50), "VectorTest", fontsize=18)
    page.insert_text((40, 80), "Capo fret 2", fontsize=10)
    ys = [120 + i * 10 for i in range(6)]
    left, mid, right = 40.0, 300.0, 560.0
    shape = page.new_shape()
    # 每根弦切成 5 段（每段 ~90pt < 0.25*600=150pt）
    segs = [(40, 125), (138, 225), (238, 325), (338, 435), (448, 560)]
    for y in ys:
        for a, b in segs:
            shape.draw_line((a, y), (b, y))
    # 3 条真实小节线（严格起止于 1 弦与 6 弦边界）
    for bx in (left, mid, right):
        shape.draw_line((bx, ys[0]), (bx, ys[-1]))
    shape.finish(color=(0, 0, 0), width=0.8)

    # 第 1 小节 4 个八分音符 + 2 个四分音符（用 4 条直线围成实心横条画八分符杠，附带 1 弦长符杆）
    bar1_xs = [70, 110, 150, 190, 230, 270]
    bar1_notes = [(1, "0"), (2, "2"), (1, "4"), (3, "2"), (2, "<12>"), (5, "<7>")]
    beam_y0, beam_y1 = ys[-1] + 18, ys[-1] + 20.5
    for x, (s_no, text) in zip(bar1_xs, bar1_notes):
        page.insert_text((x - 4, ys[s_no - 1] + 3), text, fontsize=8)
        st = page.new_shape()
        st.draw_line((x, ys[s_no - 1] + 4), (x, beam_y1))
        st.finish(color=(0, 0, 0), width=0.8)
        st.commit()
    for b_left, b_right in ((70, 110), (150, 190)):
        bm = page.new_shape()
        bm.draw_line((b_left, beam_y0), (b_right, beam_y0))
        bm.draw_line((b_right, beam_y0), (b_right, beam_y1))
        bm.draw_line((b_right, beam_y1), (b_left, beam_y1))
        bm.draw_line((b_left, beam_y1), (b_left, beam_y0))
        bm.finish(fill=(0, 0, 0), color=None)
        bm.commit()

    # 第 2 小节 4 个四分音符
    for x in (340, 400, 460, 520):
        page.insert_text((x - 3, ys[0] + 3), "0", fontsize=8)
        st = page.new_shape()
        st.draw_line((x, ys[0] + 4), (x, beam_y1))
        st.finish(color=(0, 0, 0), width=0.8)
        st.commit()
    shape.commit()
    pdf_bytes = doc.tobytes()
    doc.close()

    res = recognize_documents([("gp_vector.pdf", pdf_bytes)])
    assert res.summary["recognition_engine"] == "vector_pdf"
    assert res.summary["bar_count"] == 2
    assert res.score.tracks[0].capo == 2
    b1 = res.score.tracks[0].bars[0]
    assert [bt.duration.base for bt in b1.beats] == [8, 8, 8, 8, 4, 4]
    assert b1.beats[4].notes[0].fret == 12
    assert b1.beats[4].notes[0].technique.harmonic == "natural"
    assert b1.beats[5].notes[0].fret == 7
    assert b1.beats[5].notes[0].technique.harmonic == "natural"

    # 验证 SMuFL 独立符尾与附点量化
    bar = Bar(index=0, beats=[Beat(), Beat(), Beat()])
    _quantize(
        bar,
        [20, 60, 100],
        140,
        [(20, 10, 40), (60, 10, 40), (100, 10, 40)],
        [],
        20,
        10,
        flags=[(24, 38, 8)],
        aug_dots=[(66, 35)],
    )
    assert [(bt.duration.base, bt.duration.dots) for bt in bar.beats] == [
        (8, 0),
        (4, 1),
        (4, 0),
    ]
