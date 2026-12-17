import numpy as np
import cv2
import pytest

from tabforge.recognition import raster_pipeline as r
from tabforge.recognition.pdf_vector import parse_metadata_from_lines
from tabforge.recognition.vlm_client import _beat
from tabforge.models.chords import (
    infer_chord_name_from_diagram,
    resolve_score_pop_chords,
)
from tabforge.models.score import Bar, Track, ScoreDocument


def test_stitched_reading_order_bounds_and_trim():
    gray = np.full((570, 1200), 255, np.uint8)
    for x, end, y, g in [
        (50, 1150, 60, 15),
        (50, 566, 231, 16),
        (576, 1150, 230, 14),
        (50, 1150, 455, 15),
    ]:
        for i in range(6):
            gray[y + i * g, x:end] = 0
    ink, systems = r._detect_systems(gray)
    np.testing.assert_allclose([s[1] for s in systems], [50, 50, 576, 50], atol=1)
    assert len(r._visual_rows(systems)) == 3
    for i in (1, 2):
        a, b = r._system_bounds(systems, i, len(gray), ink)
        assert 135 < a < 230 and 311 < b < 455
    assert r._slice_bottom(ink, 135, 209, 15, 50, 566) == 171


def test_printed_lyrics_before_valley():
    ink = np.zeros((460, 500), np.uint8)
    ink[170:200, 10:120] = 255
    ink[245:270, 20:180] = 255
    systems = [(tuple(range(y, y + 90, 15)), 0, 500, 15) for y in (50, 370)]
    assert 270 < r._system_bounds(systems, 0, len(ink), ink)[1] < 370


def test_grid_and_faded_bottom(monkeypatch):
    ink = np.zeros((85, 130), np.uint8)
    for x in range(25, 76, 10):
        cv2.line(ink, (x, 20), (x, 56), 255, 1)
    for y in (20, 32, 44):
        cv2.line(ink, (25, y), (75, y), 255, 1)
    ink[38:40, 55] = 0
    cv2.circle(ink, (25, 50), 4, 255, -1)
    monkeypatch.setattr(r, "_text", lambda gray: [(32, 10, 40, 18, "B")])
    monkeypatch.setattr(r, "_read", lambda crop: ("", 0))
    hits, boxes = r._chords(255 - ink, ink, 18, x0=100, y0=40)
    assert len(hits) == len(boxes) == 1
    assert hits[0][0] > 100 and hits[0][1] == "G6"
    assert hits[0][2].frets == [3, 0, 0, 0, 0, 0]


def test_main_verse_and_metadata(monkeypatch):
    monkeypatch.setattr(
        r,
        "_text",
        lambda gray: [
            (5, 25, 25, 45, "愁"),
            (45, 1, 65, 21, "依"),
            (5, 0, 25, 20, "酒"),
        ],
    )
    assert r._lyrics(None, 100) == [(115, "酒"), (155, "依")]
    monkeypatch.setattr(
        r,
        "_text",
        lambda gray: [
            (0, 0, 10, 10, "区"),
            (5, 50, 35, 80, "被"),
            (45, 50, 75, 80, "泪"),
        ],
    )
    assert [c for _, c in r._lyrics(None)] == ["被", "泪"]
    assert parse_metadata_from_lines(
        ["S", "H", "P", "O", "X", "x o 0 X", "成都", "赵雷"]
    ) == {"title": "成都", "artist": "赵雷"}


def test_stem_digit_and_diagram_mask(monkeypatch):
    ink = np.zeros((130, 120), np.uint8)
    ink[30:49, 20] = 255
    ink[40:80, 45] = 255
    ink[-18:, 75] = 255
    clean = r._remove_internal_stems(ink, 20)
    assert clean[:, 20].sum() == 19 * 255 and not clean[:, 45:].any()
    ink[:] = 0
    ink[3:10, 45:52] = 255
    monkeypatch.setattr(r, "_symbol", lambda crop: ("7", 1))
    assert not r._events(
        ink, [12, 32, 52, 72, 92, 112], 0, 120, 20, None, [(40, 0, 60, 11)]
    )


@pytest.mark.parametrize(
    "shape,name",
    [
        ("300000", "G6"),
        ("300030", "G"),
        ("x30010", "C"),
        ("030003", "C"),
        ("003210", "Fmaj7"),
        ("x03010", "Fmaj7/A"),
        ("000210", "Am7"),
    ],
)
def test_simplified(shape, name):
    assert (
        infer_chord_name_from_diagram([None if c == "x" else int(c) for c in shape])
        == name
    )


def test_per_beat_shapes_and_techniques():
    beats = [
        _beat({"frets": f, "notes": [[3, 2, "h"], [1, 5, "s"]]}, False)
        for f in [[None, 3, 0, 0, 1, 0], [0, 3, 0, 0, 0, 3]]
    ]
    doc = ScoreDocument(tracks=[Track(bars=[Bar(index=0, beats=beats)])])
    resolve_score_pop_chords(doc)
    assert [b.chord for b in beats] == ["C", "C"]
    assert [b.chord_diagram.frets[-1] for b in beats] == [0, 3]
    assert all(b.chord_diagram.source == "diagram" for b in beats)
    assert beats[0].notes[0].technique.hammer_on
    assert beats[0].notes[1].technique.slide == "shift"


def test_vlm_split_windows_and_bar_trim(monkeypatch):
    from tabforge.recognition import vlm_client as v
    from tabforge.recognition.preprocess import PageInput

    gray = np.full((500, 1200), 255, np.uint8)
    page = PageInput(
        0, "test", "image", 1200, 500, cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR), gray
    )
    rows = [(tuple(range(150, 240, 15)), x, x + 450, 15) for x in (75, 650)]
    monkeypatch.setattr(r, "_detect_systems", lambda _: (255 - gray, rows))
    sizes = {}

    def vision(image, *args, row):
        sizes[row] = image.shape[:2]
        return {"bars": [{"beats": [{"duration": 1, "notes": [[2, 1]]}]}]}

    monkeypatch.setattr(v, "_vision", vision)
    monkeypatch.setattr(v, "log_event", lambda *args: None)
    result = v.recognize_page_with_vlm(page, v.VlmSettings())
    assert sizes[0][0] > sizes[1][0]
    assert all(510 <= w <= 512 for _, w in sizes.values())
    for bar in result.bars:
        box = bar.source_slice
        assert (box.y + box.h) * 500 == pytest.approx(261)


def test_weak_template_rejected(monkeypatch):
    monkeypatch.setattr(r, "_read", lambda _: ("", 0))
    monkeypatch.setattr(
        r, "_templates", lambda: [("7", np.zeros((32, 32), np.float32))]
    )
    monkeypatch.setattr(cv2, "matchTemplate", lambda *args: np.array([[0.45]]))
    assert r._symbol(np.ones((12, 7), np.uint8)) == ("", 0)
