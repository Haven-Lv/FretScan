"""标准调弦指法与弹唱谱拨弦解析。"""

import re
import unicodedata
from typing import Literal

from .score import BarWarning, ChordDiagram, ScoreDocument, TabNote

Shape = tuple[int | None, ...]
_ROOTS = "C C# D D# E F F# G G# A A# B".split()
_OPEN = (40, 45, 50, 55, 59, 64)
# 以六弦或五弦根音为起点的可移动指法。
_FORMS = {
    "": ("022100", "x02220"),
    "m": ("022000", "x02210"),
    "7": ("020100", "x02020"),
    "maj7": ("021100", "x02120"),
    "m7": ("020000", "x02010"),
    "sus2": ("024400", "x02200"),
    "sus4": ("022200", "x02230"),
    "add9": ("024100", "x02420"),
    "dim": ("01x0xx", "x0121x"),
    "aug": ("03x11x", "x03221"),
    "5": ("022xxx", "x022xx"),
    "6": ("022120", "x02222"),
    "m6": ("022020", "x02212"),
    "9": ("020102", "x02423"),
    "m9": ("020002", "x02413"),
    "dim7": ("01x02x", "x01212"),
    "m7b5": ("01003x", "x0101x"),
    "7sus4": ("020200", "x02030"),
}


def pitch_class(name: str) -> int:
    return (_ROOTS.index(name[0]) + {"": 0, "#": 1, "b": -1}[name[1:]]) % 12


def _shape(pattern: str, offset: int = 0) -> Shape:
    return tuple(None if c == "x" else int(c) + offset for c in pattern)


def _move(root: str, quality: str) -> Shape:
    offset, form = min(
        ((pitch_class(root) - midi) % 12, form)
        for midi, form in zip(_OPEN, _FORMS[quality])
    )
    return _shape(form, offset)


CHORD_LIBRARY: dict[str, Shape] = {
    r + q: _move(r, q) for r in _ROOTS + ["Db", "Eb", "Gb", "Ab", "Bb"] for q in _FORMS
}
CHORD_LIBRARY.update(
    {
        name: _shape(pattern)
        for name, pattern in {
            "C": "x32010",
            "D": "xx0232",
            "Dm": "xx0231",
            "G": "320003",
            "F": "133211",
            "C7": "x32310",
            "D7": "xx0212",
            "G7": "320001",
            "Cmaj7": "x32000",
            "Dmaj7": "xx0222",
            "Gmaj7": "320002",
            "Cadd9": "x32033",
            "G/B": "x20033",
            "D/F#": "200232",
            "Fmaj7": "xx3210",
            "Em7": "022030",
            "Am7": "x02010",
            "Dm7": "xx0211",
            "Gsus4": "330013",
            "Asus2": "x02200",
            "Asus4": "x02230",
            "Bm7": "x24232",
            "F#m7": "242222",
            "C#m7": "x46454",
            "A/C#": "x42220",
            "C/G": "332010",
            "C/E": "032010",
            "Am/G": "302210",
            "G6": "320000",
            "Dsus2": "xx0230",
            "Dsus4": "xx0233",
            "Esus4": "022200",
            "D/A": "x00232",
            "G/D": "xx0003",
            "Em7/D": "xx0033",
            "F/C": "x33211",
            "Em/B": "x22000",
        }.items()
    }
)
_PATTERN = re.compile(
    r"([#b]?[A-Ga-g][#b]?)([^/]*)(?:/([#b]?[A-Ga-g][#b]?))?"
)


def _canonical_note(raw: str) -> str | None:
    if len(raw) == 1:
        return raw.upper()
    if len(raw) == 2:
        if raw[0] in "#b" and raw[1].isalpha():
            return raw[1].upper() + raw[0]
        if raw[0].isalpha() and raw[1] in "#b":
            return raw[0].upper() + raw[1]
    return None


_SIMPLIFIED = {
    (3, 0, 0, 0, 0, 0): "G6",
    (3, 0, 0, 0, 3, 0): "G",
    (3, 2, 0, 0, 3, 3): "G",
    (0, 2, 2, 0, 3, 3): "Em7",
    (0, 0, 2, 0, 3, 0): "Em7",
    (0, 0, 0, 2, 3, 2): "D",
    (0, 0, 0, 2, 3, 3): "Dsus4",
    (0, 0, 0, 2, 3, 0): "Dsus2",
    (None, None, 0, 0, 3, 3): "Em7/D",
    (0, 0, 0, 0, 3, 3): "Em7/D",
    (None, 0, 2, 0, 3, 3): "A7sus4",
    (0, 0, 2, 0, 3, 3): "A7sus4",
    **{
        (bass, *shape): name
        for bass in (None, 0)
        for shape, name in [
            ((3, 0, 0, 1, 0), "C"),
            ((3, 0, 0, 0, 3), "C"),
            ((3, 2, 0, 0, 0), "Cmaj7"),
            ((3, 2, 0, 3, 0), "Cadd9"),
            ((3, 2, 0, 3, 3), "Cadd9"),
            ((0, 3, 2, 1, 0), "Fmaj7"),
            ((0, 3, 0, 1, 0), "Fmaj7/A"),
            ((0, 0, 2, 1, 0), "Am7"),
        ]
    },
}


def infer_chord_name_from_diagram(frets: list[int | None]) -> str | None:
    """按六弦至一弦精确匹配，同指法优先使用常用名称。"""
    shape = tuple(frets)
    for name in "C D E F G A Am Em Dm Bm Bb F#m Cadd9 G/B D/F#".split():
        if CHORD_LIBRARY[name] == shape:
            return name
    return next(
        (key for key, value in CHORD_LIBRARY.items() if value == shape),
        _SIMPLIFIED.get(shape),
    )


def normalize_chord_name(raw: str) -> str | None:
    s = unicodedata.normalize("NFKC", raw or "").translate(
        str.maketrans({"♭": "b", "♯": "#", "°": "dim", "△": "Δ", "−": "-"})
    )
    s = re.sub(r"[\s()]+", "", s)
    match = _PATTERN.fullmatch(s)
    if not match:
        return None
    root, q, bass = match.groups()
    root = _canonical_note(root)
    if not root:
        return None
    if bass:
        bass = _canonical_note(bass)
        if not bass:
            return None
    q = {
        "M": "",
        "M7": "maj7",
        "Δ": "maj7",
        "Δ7": "maj7",
        "+": "aug",
        "-": "m",
        "-7": "m7",
    }.get(q, q.lower())
    q = {"maj": "", "min": "m", "min7": "m7", "sus": "sus4"}.get(q, q)
    if q not in _FORMS:
        return None
    return root + q + ("/" + bass if bass else "")


def get_chord_diagram(name: str) -> ChordDiagram | None:
    key = normalize_chord_name(name)
    if not key:
        return None
    root, q, bass = _PATTERN.fullmatch(key).groups()
    frets = CHORD_LIBRARY.get(key)
    if frets is None:
        shape = CHORD_LIBRARY.get(root + q) or _move(root, q)
        if bass:
            # 选择靠近原把位的低音，并禁用更粗的弦。
            center = min((f for f in shape if f), default=1)
            _, i, f = min(
                (abs(f - center) + i, i, f)
                for i, m in enumerate(_OPEN[:3])
                for f in [(pitch_class(bass) - m) % 12]
            )
            shape = (None,) * i + (f,) + shape[i + 1 :]
        frets = shape
    active = [f for f in frets if f is not None]
    first = min(active)
    return ChordDiagram(
        name=key,
        frets=list(frets),
        base_fret=max(1, first) if max(active) > 5 else 1,
        barres=[first] if first and active.count(first) >= 3 else [],
    )


def _unknown() -> BarWarning:
    return BarWarning(
        code="UNKNOWN_CHORD", message="没有可用的和弦图，请核对和弦及指法"
    )


def resolve_pluck_x(
    string_1based: int, chord: ChordDiagram | None, capo: int = 0
) -> tuple[int, BarWarning | None]:
    # 品位相对变调夹，无需补偿 capo。
    if not chord:
        return 0, _unknown()
    if not 1 <= string_1based <= len(chord.frets):
        return 0, BarWarning(
            code="INVALID_STRING",
            message=f"第 {string_1based} 弦超出和弦图范围",
            severity="error",
        )
    fret = chord.fret_for_string(string_1based)
    if fret is None:
        return 0, BarWarning(
            code="MUTED_STRING_PLUCK",
            message=f"{chord.name} 的第 {string_1based} 弦禁弹，暂以 0 品占位，请核对",
        )
    return fret, None


def resolve_strum_notes(
    direction: Literal["down", "up", "arpeggio_down", "arpeggio_up"],
    chord: ChordDiagram | None,
    string_range: tuple[int, int] | None = None,
) -> tuple[list[TabNote], BarWarning | None]:
    if not chord:
        return [], _unknown()
    lo, hi = sorted(string_range or (1, len(chord.frets)))
    notes = [
        TabNote(string=i, fret=f, source_symbol="strum")
        for i in range(1, len(chord.frets) + 1)
        if lo <= i <= hi and (f := chord.fret_for_string(i)) is not None
    ]
    if direction.endswith("down"):
        notes.reverse()
    return notes, None if notes else BarWarning(
        code="MUTED_STRING_PLUCK", message="扫弦范围内没有可弹弦"
    )


def resolve_score_pop_chords(score: ScoreDocument) -> ScoreDocument:
    # 谱面指法可集中标在谱首，也可以随拍出现。
    for name, diagram in list(score.chords.items()):
        key = normalize_chord_name(name) or name
        if key not in score.chords or diagram.source != "library":
            score.chords[key] = diagram
    for track in score.tracks:
        current = None
        for bar in track.bars:
            bar.warnings[:] = [
                w
                for w in bar.warnings
                if w.code not in {"UNKNOWN_CHORD", "MUTED_STRING_PLUCK"}
                or not w.beat_id
            ]
            for beat in bar.beats:
                issues = []
                if beat.chord_diagram or beat.chord:
                    raw = beat.chord or beat.chord_diagram.name
                    key = normalize_chord_name(raw) or raw
                    supplied = beat.chord_diagram
                    if (
                        supplied
                        and supplied.source == "library"
                        and normalize_chord_name(supplied.name) != key
                    ):
                        supplied = None
                        beat.chord_diagram = None
                    current = supplied or score.chords.get(key) or score.chords.get(raw)
                    if current is None and track.tuning == [64, 59, 55, 50, 45, 40]:
                        current = get_chord_diagram(key)
                    if current and (
                        len(current.frets) != track.string_count
                        or (
                            current.source == "library"
                            and track.tuning != [64, 59, 55, 50, 45, 40]
                            and not supplied
                        )
                    ):
                        current = None
                    beat.chord = key
                    if current:
                        if not supplied or supplied.source == "library":
                            beat.chord_diagram = current
                        if (
                            key not in score.chords
                            or score.chords[key].source == "library"
                        ):
                            score.chords[key] = current
                    else:
                        issues.append(_unknown())
                if not beat.is_rest:
                    if beat.strum != "none" and not beat.notes:
                        beat.notes, w = resolve_strum_notes(beat.strum, current)
                        if w:
                            issues.append(w)
                    for n in beat.notes:
                        if n.source_symbol == "pluck_x" and not n.edited:
                            n.fret, w = resolve_pluck_x(n.string, current, track.capo)
                            if w:
                                n.confidence = min(
                                    n.confidence,
                                    0.35 if w.code == "MUTED_STRING_PLUCK" else 0.3,
                                )
                                issues.append(w)
                for w in issues:
                    w.beat_id = beat.id
                    if w not in bar.warnings:
                        bar.warnings.append(w)
    return score
