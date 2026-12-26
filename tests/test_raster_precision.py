import numpy as np
import cv2
import pytest

from fretscan.recognition import raster_pipeline as r
from fretscan.recognition.pdf_vector import parse_metadata_from_lines
from fretscan.models.chords import (
    infer_chord_name_from_diagram,
    resolve_score_pop_chords,
)
from fretscan.models.score import Bar, Track, ScoreDocument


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


def test_lyrics_english_and_noise_filtering(monkeypatch):
    # 1. 纯和弦行、曲式标记与说唱 X/0 节奏不得误识为歌词
    monkeypatch.setattr(
        r,
        "_text",
        lambda gray: [
            (10, 10, 40, 35, "Em"),
            (50, 10, 110, 35, "Cmai7"),
            (120, 10, 170, 35, "D/#F"),
            (180, 10, 220, 35, "D.S"),
            (230, 10, 320, 35, "XXXXOXXX"),
            (330, 10, 390, 35, "27iii."),
        ],
    )
    assert r._lyrics(None) == []

    # 2. 中英文混排保留英文整词，并将粘连简谱的超高框（如 "1但"）按底边对齐回主歌词行
    monkeypatch.setattr(
        r,
        "_text",
        lambda gray: [
            (10, 100, 90, 136, "多爱一天"),
            (100, 30, 130, 136, "1但"),
            (140, 100, 220, 136, "还是说了"),
            (230, 102, 310, 136, "ohbyebye"),
            (10, 210, 50, 232, "Cadd9"),
        ],
    )
    tokens = [tok for _, tok in r._lyrics(None)]
    assert tokens == ["多", "爱", "一", "天", "但", "还", "是", "说", "了", "ohbyebye"]

    # 3. 连续首字母大写的英文唱名按音节拆分
    monkeypatch.setattr(
        r,
        "_text",
        lambda gray: [
            (10, 100, 180, 130, "ReSolSolSi"),
            (200, 100, 260, 130, "bye"),
        ],
    )
    assert [tok for _, tok in r._lyrics(None)] == ["Re", "Sol", "Sol", "Si", "bye"]


def test_five_fret_chord_diagram_not_shifted():
    # 常见 5 品（6 条等距横线）和弦图不应被裁掉顶部琴枕导致所有品位减 1
    g = 18
    ink = np.zeros((160, 120), np.uint8)
    xs = [20 + i * 12 for i in range(6)]
    ys = [30 + j * 15 for j in range(6)]
    for x in xs:
        cv2.line(ink, (x, ys[0]), (x, ys[-1]), 255, 1)
    for y in ys:
        cv2.line(ink, (xs[0], y), (xs[-1], y), 255, 1)
    # 按 G 和弦 (320033) 在第 2、3 品格打圆点
    for s_idx, fret in ((0, 3), (1, 2), (4, 3), (5, 3)):
        cy = (ys[fret - 1] + ys[fret]) // 2
        cv2.circle(ink, (xs[s_idx], cy), 4, 255, -1)
    diagrams = list(r._detect_chord_diagrams(ink, g, 255 - ink))
    assert len(diagrams) == 1
    assert diagrams[0][1] == [3, 2, 0, 0, 3, 3]


def test_rhythm_top_edge_stub_not_treated_as_dot():
    # 6 弦字符下脚跨节奏区顶边连入下方时不得误判为附点；独立悬空圆点即使紧贴顶边仍须保留
    g = 20
    bottom = 10
    a = round(bottom + 0.25 * g)  # 15
    ink = np.zeros((80, 140), np.uint8)
    for sx in (20, 60, 100):
        ink[a + 8 : a + 34, sx : sx + 2] = 255
    ink[a + 32 : a + 35, 20:102] = 255  # 八分音符单连杠
    # 第 1 个音符右侧：从 6 弦 (bottom+1) 连续延伸穿入节奏区顶边的字符残脚 -> 不是附点
    ink[bottom + 1 : a + 3, 27:32] = 255
    # 第 2 个音符右侧：位于 a-1..a+4 但与 6 弦间留有白隙的独立圆点 -> 是合法附点
    ink[a - 1 : a + 4, 67:72] = 255
    bar = Bar(index=0, beats=[r.Beat(), r.Beat(), r.Beat()])
    r._rhythm(bar, [21, 61, 101], 130, ink, bottom, g)
    assert [(b.duration.base, b.duration.dots) for b in bar.beats] == [
        (8, 0),
        (8, 1),
        (8, 0),
    ]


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
    from fretscan.models.ai_format import _parse_beat

    beats = [
        _parse_beat({"chord": "C", "frets": f, "n": [[3, 2, "h"], [1, 5, "s"]]})
        for f in [[None, 3, 0, 0, 1, 0], [0, 3, 0, 0, 0, 3]]
    ]
    doc = ScoreDocument(tracks=[Track(bars=[Bar(index=0, beats=beats)])])
    resolve_score_pop_chords(doc)
    assert [b.chord for b in beats] == ["C", "C"]
    assert [b.chord_diagram.frets[-1] for b in beats] == [0, 3]
    assert beats[0].notes[0].technique.hammer_on
    assert beats[0].notes[1].technique.slide == "shift"


def test_weak_template_rejected(monkeypatch):
    monkeypatch.setattr(r, "_read", lambda _: ("", 0))
    monkeypatch.setattr(
        r, "_templates", lambda: [("7", np.zeros((32, 32), np.float32))]
    )
    monkeypatch.setattr(cv2, "matchTemplate", lambda *args: np.array([[0.45]]))
    assert r._symbol(np.ones((12, 7), np.uint8)) == ("", 0)


def test_strum_arrow_direction_semantics():
    g = 20
    # 箭头朝上（尖端在顶）：六线谱 6->1 下扫（down）
    up_arrow = np.zeros((60, 25), np.uint8)
    cv2.line(up_arrow, (12, 0), (12, 59), 255, 2)
    cv2.line(up_arrow, (12, 0), (3, 12), 255, 2)
    cv2.line(up_arrow, (12, 0), (21, 12), 255, 2)
    assert r._wing_direction(up_arrow, g) == "down"
    assert r._arrow(up_arrow, g) == "down"

    # 箭头朝下（尖端在底）：六线谱 1->6 上扫（up）
    down_arrow = up_arrow[::-1].copy()
    assert r._wing_direction(down_arrow, g) == "up"
    assert r._arrow(down_arrow, g) == "up"


def test_double_barline_trailing_gap_not_split():
    g = 20
    ys = tuple(30 + i * g for i in range(6))
    ink = np.zeros((170, 320), np.uint8)
    for y in ys:
        ink[y, 20:300] = 255
    # 正常小节线 + 末尾窄双纵线（距右边界 12px < 1.2*g）
    ink[ys[0] : ys[-1] + 1, 160] = 255
    ink[ys[0] : ys[-1] + 1, 288] = 255
    ink[ys[0] : ys[-1] + 1, 297:300] = 255
    cuts = r._detect_barlines(ink, ys, 20, 300, g)
    assert len(cuts) == 3 and cuts[0] == 20 and cuts[-1] == 300


def test_consolidate_chords_heals_noise_and_merges_anon():
    from fretscan.models.score import Beat, ChordDiagram
    from fretscan.recognition.pipeline import _consolidate_chords

    g_clean = ChordDiagram(name="G", frets=[3, 2, 0, 0, 3, 3], source="diagram")
    g_noisy = ChordDiagram(name="G", frets=[3, 2, 0, None, 3, 3], source="diagram")
    anon_g = ChordDiagram(name="Chord1", frets=[3, 2, 0, None, 3, 3], source="diagram")
    anon_u1 = ChordDiagram(name="Chord2", frets=[5, 7, 7, 6, 5, 5], source="diagram")
    anon_u2 = ChordDiagram(name="Chord3", frets=[5, 7, 7, 6, 5, 5], source="diagram")
    doc = ScoreDocument(
        chords={
            "G": g_clean,
            "Chord1": anon_g,
            "Chord2": anon_u1,
            "Chord3": anon_u2,
        },
        tracks=[
            Track(
                bars=[
                    Bar(
                        index=0,
                        beats=[
                            Beat(chord="G", chord_diagram=g_clean.model_copy()),
                            Beat(chord="G", chord_diagram=g_clean.model_copy()),
                            Beat(chord="G", chord_diagram=g_noisy),
                            Beat(chord="Chord1", chord_diagram=anon_g),
                            Beat(chord="Chord2", chord_diagram=anon_u1),
                            Beat(chord="Chord3", chord_diagram=anon_u2),
                        ],
                    )
                ]
            )
        ],
    )
    _consolidate_chords(doc)
    beats = doc.tracks[0].bars[0].beats
    assert beats[2].chord_diagram.frets == [3, 2, 0, 0, 3, 3]
    assert beats[3].chord == "G"
    assert beats[3].chord_diagram.frets == [3, 2, 0, 0, 3, 3]
    assert beats[4].chord == beats[5].chord == "Chord1"
    assert set(doc.chords) == {"G", "Chord1"}
