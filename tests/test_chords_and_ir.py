"""中间乐谱模型与国内弹唱和弦映射单元测试。"""

from fractions import Fraction

from tabforge.exporters.validator import auto_pad_or_trim_bar_beats, validate_score
from tabforge.models.chords import (
    get_chord_diagram,
    normalize_chord_name,
    resolve_pluck_x,
    resolve_score_pop_chords,
    resolve_strum_notes,
)
from tabforge.models.score import (
    Bar,
    Beat,
    ChordDiagram,
    DurationValue,
    ScoreDocument,
    ScoreMetadata,
    TabNote,
    Track,
)


def test_normalize_chord_name_variants():
    assert normalize_chord_name(" c ") == "C"
    assert normalize_chord_name("am7") == "Am7"
    assert normalize_chord_name("C♯m7") == "C#m7"
    assert normalize_chord_name("B♭maj7") == "Bbmaj7"
    assert normalize_chord_name("FΔ7") == "Fmaj7"
    assert normalize_chord_name("g/b") == "G/B"
    assert normalize_chord_name("D/F#") == "D/F#"
    assert normalize_chord_name("Cadd9") == "Cadd9"
    assert normalize_chord_name("不是和弦") is None


def test_chord_diagram_string_lookup():
    c = get_chord_diagram("C")
    assert c is not None
    # C = x 3 2 0 1 0 (6弦到1弦)
    assert c.fret_for_string(6) is None
    assert c.fret_for_string(5) == 3
    assert c.fret_for_string(4) == 2
    assert c.fret_for_string(3) == 0
    assert c.fret_for_string(2) == 1
    assert c.fret_for_string(1) == 0


def test_pluck_x_and_muted_string_warning():
    c = get_chord_diagram("C")
    fret, warn = resolve_pluck_x(5, c)
    assert fret == 3 and warn is None

    # 6 弦在 C 和弦里禁弹，必须报警而不是悄悄当成正常空弦
    fret_muted, warn_muted = resolve_pluck_x(6, c)
    assert fret_muted == 0
    assert warn_muted is not None
    assert warn_muted.code == "MUTED_STRING_PLUCK"

    # 无和弦时报警
    fret_none, warn_none = resolve_pluck_x(1, None)
    assert fret_none == 0
    assert warn_none is not None
    assert warn_none.code == "UNKNOWN_CHORD"


def test_strum_notes_and_carryover_across_bars():
    # 第 1 小节标 C 和弦 + 拨弦 ×，第 2 小节不写和弦名但延续 C，并有一拍扫弦
    doc = ScoreDocument(
        metadata=ScoreMetadata(title="晴天片段", artist="测试", tempo=74),
        tracks=[
            Track(
                capo=2,
                bars=[
                    Bar(
                        index=0,
                        beats=[
                            Beat(
                                chord="C",
                                duration=DurationValue(base=4),
                                notes=[TabNote(string=5, fret=0, source_symbol="pluck_x")],
                                lyric="故",
                            ),
                            Beat(
                                duration=DurationValue(base=4),
                                notes=[TabNote(string=3, fret=0, source_symbol="pluck_x")],
                                lyric="事",
                            ),
                            Beat(
                                duration=DurationValue(base=4),
                                notes=[TabNote(string=2, fret=0, source_symbol="pluck_x")],
                                lyric="的",
                            ),
                            Beat(
                                duration=DurationValue(base=4),
                                notes=[TabNote(string=6, fret=0, source_symbol="pluck_x")],
                                lyric="小",
                            ),
                        ],
                    ),
                    Bar(
                        index=1,
                        beats=[
                            Beat(
                                duration=DurationValue(base=2),
                                strum="down",
                                lyric="黄",
                            ),
                            Beat(
                                chord="G",
                                duration=DurationValue(base=2),
                                strum="up",
                                lyric="花",
                            ),
                        ],
                    ),
                ],
            )
        ],
    )
    resolve_score_pop_chords(doc)
    b0 = doc.tracks[0].bars[0]
    assert b0.beats[0].notes[0].fret == 3  # C 5弦3品
    assert b0.beats[1].notes[0].fret == 0  # C 3弦0品
    assert b0.beats[2].notes[0].fret == 1  # C 2弦1品
    assert any(w.code == "MUTED_STRING_PLUCK" for w in b0.warnings)

    b1 = doc.tracks[0].bars[1]
    # 延续 C 和弦扫弦：应包含 5 根可弹弦（不含 6 弦）
    assert sorted(n.string for n in b1.beats[0].notes) == [1, 2, 3, 4, 5]
    # G 和弦上扫：应包含全部 6 根弦，且从细弦到粗弦
    assert [n.string for n in b1.beats[1].notes] == [1, 2, 3, 4, 5, 6]
    assert "C" in doc.chords and "G" in doc.chords


def test_custom_diagram_overrides_library():
    custom_c = ChordDiagram(
        name="C",
        frets=[None, 3, 5, 5, 5, 3],
        base_fret=3,
        barres=[3],
        source="diagram",
    )
    notes, warn = resolve_strum_notes("down", custom_c)
    assert warn is None
    assert [(n.string, n.fret) for n in notes] == [(5, 3), (4, 5), (3, 5), (2, 5), (1, 3)]


def test_rational_duration_and_validator():
    assert DurationValue(base=4).to_fraction() == Fraction(1, 1)
    assert DurationValue(base=8, dots=1).to_fraction() == Fraction(3, 4)
    assert DurationValue(base=8, tuplet_num=3, tuplet_den=2).to_fraction() == Fraction(1, 3)

    doc = ScoreDocument(
        tracks=[
            Track(
                bars=[
                    Bar(
                        index=0,
                        beats=[
                            Beat(
                                duration=DurationValue(base=4),
                                notes=[TabNote(string=1, fret=3, confidence=0.5)],
                            )
                        ],
                    )
                ]
            )
        ]
    )
    validate_score(doc)
    codes = {w.code for w in doc.tracks[0].bars[0].warnings}
    assert "BEAT_MISMATCH" in codes
    assert "LOW_CONFIDENCE" in codes

    padded = auto_pad_or_trim_bar_beats(doc.tracks[0].bars[0])
    total = sum((b.duration.to_fraction() for b in padded), Fraction(0))
    assert total == Fraction(4, 1)


def test_leading_accidental_chords_and_pop_shapes():
    from tabforge.models.chords import (
        infer_chord_name_from_diagram,
        normalize_chord_name,
    )

    assert normalize_chord_name("D/#F") == "D/F#"
    assert normalize_chord_name("D/♯F") == "D/F#"
    assert normalize_chord_name("G/bB") == "G/Bb"
    assert normalize_chord_name("#Fm7") == "F#m7"
    assert normalize_chord_name("bBmaj7") == "Bbmaj7"
    assert normalize_chord_name("#F#") is None

    for pattern, expected in [
        ("320033", "G"),
        ("022033", "Em7"),
        ("032000", "Cmaj7"),
        ("032033", "Cadd9"),
        ("000233", "Dsus4"),
        ("002033", "A7sus4"),
        ("000033", "Em7/D"),
    ]:
        frets = [None if c == "x" else int(c) for c in pattern]
        assert infer_chord_name_from_diagram(frets) == expected
