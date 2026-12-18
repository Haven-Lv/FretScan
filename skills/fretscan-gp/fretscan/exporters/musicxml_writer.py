"""MusicXML 4.0 六线谱导出。"""

import re
from math import lcm
from pathlib import Path
from xml.etree import ElementTree as ET

from ..models.chords import normalize_chord_name
from ..models.score import Bar, Beat, ChordDiagram, ScoreDocument, TabNote, Track
from .validator import clean_xml, key_info, prepare_score

_DIRECTION_WORDS = {
    "Fine": "Fine",
    "ToCoda": "To Coda",
    "DaCoda": "To Coda",
    "DaDoubleCoda": "To Double Coda",
    "DC": "D.C.",
    "DaCapo": "D.C.",
    "DCAlCoda": "D.C. al Coda",
    "DaCapoAlCoda": "D.C. al Coda",
    "DCAlFine": "D.C. al Fine",
    "DaCapoAlFine": "D.C. al Fine",
    "DS": "D.S.",
    "DalSegno": "D.S.",
    "DaSegno": "D.S.",
    "DSAlCoda": "D.S. al Coda",
    "DalSegnoAlCoda": "D.S. al Coda",
    "DaSegnoAlCoda": "D.S. al Coda",
    "DSAlFine": "D.S. al Fine",
    "DalSegnoAlFine": "D.S. al Fine",
    "DaSegnoAlFine": "D.S. al Fine",
}

_TYPES = {
    1: "whole",
    2: "half",
    4: "quarter",
    8: "eighth",
    16: "16th",
    32: "32nd",
    64: "64th",
}
_KINDS = {
    "": "major",
    "m": "minor",
    "7": "dominant",
    "m7": "minor-seventh",
    "maj7": "major-seventh",
    "6": "major-sixth",
    "m6": "minor-sixth",
    "dim": "diminished",
    "aug": "augmented",
    "5": "power",
    "sus2": "suspended-second",
    "sus4": "suspended-fourth",
    "add9": "major",
    "dim7": "diminished-seventh",
    "m7b5": "half-diminished",
    "9": "dominant-ninth",
    "m9": "minor-ninth",
    "7sus4": "suspended-fourth",
}


def _add(
    parent: ET.Element, tag: str, value: object = None, **attrs: str
) -> ET.Element:
    node = ET.SubElement(parent, tag, attrs)
    if value is not None:
        node.text = clean_xml(value)
    return node


def _pitch(parent: ET.Element, midi: int, prefix: str = "") -> None:
    name = "C C# D D# E F F# G G# A A# B".split()[midi % 12]
    _add(parent, prefix + "step", name[0])
    if "#" in name:
        _add(parent, prefix + "alter", 1)
    _add(parent, prefix + "octave", midi // 12 - 1)


def _attributes(
    measure: ET.Element, t: Track, bar: Bar, divisions: int, key: str, first: bool
) -> None:
    a = _add(measure, "attributes")
    if first:
        _add(a, "divisions", divisions)
        fifths, minor = key_info(key)
        k = _add(a, "key")
        _add(k, "fifths", fifths)
        _add(k, "mode", "minor" if minor else "major")
    time = _add(a, "time")
    _add(time, "beats", bar.time_numerator)
    _add(time, "beat-type", bar.time_denominator)
    if first:
        clef = _add(a, "clef")
        _add(clef, "sign", "TAB")
        _add(clef, "line", min(5, t.string_count))
        staff = _add(a, "staff-details")
        _add(staff, "staff-lines", t.string_count)
        for i, midi in enumerate(reversed(t.tuning), 1):
            _pitch(_add(staff, "staff-tuning", line=str(i)), midi, "tuning-")
        _add(staff, "capo", t.capo)


def _harmony(measure: ET.Element, name: str, d: ChordDiagram | None) -> None:
    h = _add(measure, "harmony")
    key = normalize_chord_name(name)
    if key:
        root, q, bass = re.fullmatch(
            r"([A-G][#b]?)([^/]*)(?:/([A-G][#b]?))?", key
        ).groups()
        for tag, value in (("root", root), ("bass", bass)):
            if value:
                node = _add(h, tag)
                _add(node, tag + "-step", value[0])
                if len(value) > 1:
                    _add(node, tag + "-alter", 1 if value[1] == "#" else -1)
            if tag == "root":
                _add(h, "kind", _KINDS[q], text=q)
        if q in ("add9", "7sus4"):
            degree = _add(h, "degree")
            _add(degree, "degree-value", 9 if q == "add9" else 7)
            _add(degree, "degree-alter", 0 if q == "add9" else -1)
            _add(degree, "degree-type", "add")
    else:
        _add(h, "function", name)
        _add(h, "kind", "other", text=clean_xml(name))
    if not d or not any(f is not None and f >= 0 for f in d.frets):
        return
    frame = _add(h, "frame")
    _add(frame, "frame-strings", len(d.frets))
    _add(frame, "frame-frets", 5)
    _add(frame, "first-fret", d.base_fret)
    for i, f in enumerate(reversed(d.frets), 1):
        if f is None or f < 0:
            continue
        item = _add(frame, "frame-note")
        _add(item, "string", i)
        _add(item, "fret", f)


def _technical(
    notations: ET.Element, n: TabNote, pending: dict[int, list[str]]
) -> None:
    fx = n.technique
    tech = _add(notations, "technical")
    if fx.harmonic != "none":
        _add(
            _add(tech, "harmonic"),
            "natural" if fx.harmonic == "natural" else "artificial",
        )
    _add(tech, "string", n.string)
    _add(tech, "fret", n.fret)
    for tag in pending.pop(n.string, []):
        _add(
            notations if tag == "slide" else tech,
            tag,
            type="stop",
            number=str(n.string),
        )
    for tag, on in (
        ("hammer-on", fx.hammer_on),
        ("pull-off", fx.pull_off),
        ("slide", fx.slide != "none"),
    ):
        if on:
            _add(
                notations if tag == "slide" else tech,
                tag,
                type="start",
                number=str(n.string),
            )
            pending.setdefault(n.string, []).append(tag)
    if fx.bend_semitones > 0:
        _add(_add(tech, "bend"), "bend-alter", fx.bend_semitones)
    if fx.palm_mute:
        _add(tech, "other-technical", "P.M.")
    if fx.vibrato:
        _add(tech, "other-technical", "vibrato")


def _beat(
    measure: ET.Element,
    b: Beat,
    t: Track,
    divisions: int,
    pending: dict[int, list[str]],
) -> None:
    d = b.duration
    for i, n in enumerate(b.notes or [None]):
        note = _add(measure, "note")
        if i:
            _add(note, "chord")
        if n:
            _pitch(_add(note, "pitch"), t.tuning[n.string - 1] + n.fret)
        else:
            _add(note, "rest")
        _add(note, "duration", int(d.to_fraction() * divisions))
        ties = []
        if n:
            if n.technique.tie_destination:
                ties.append("stop")
            if n.technique.tie_origin:
                ties.append("start")
        for kind in ties:
            _add(note, "tie", type=kind)
        _add(note, "voice", 1)
        _add(note, "type", _TYPES[d.base])
        for _ in range(d.dots):
            _add(note, "dot")
        if d.tuplet_num != d.tuplet_den:
            tm = _add(note, "time-modification")
            _add(tm, "actual-notes", d.tuplet_num)
            _add(tm, "normal-notes", d.tuplet_den)
        if n:
            if n.technique.dead_note:
                _add(note, "notehead", "x")
            elif n.technique.ghost:
                _add(note, "notehead", "normal", parentheses="yes")
            marks = _add(note, "notations")
            for kind in ties:
                _add(marks, "tied", type=kind)
            _technical(marks, n, pending)
            if n.technique.staccato:
                _add(_add(marks, "articulations"), "staccato")
            if b.strum != "none":
                _add(marks, "arpeggiate", direction=b.strum.split("_")[-1])
        if not i and b.lyric:
            lyric = _add(note, "lyric", number="1")
            _add(lyric, "syllabic", "single")
            _add(lyric, "text", b.lyric)


def _direction(
    measure: ET.Element, words: str = "", tempo: int | None = None, symbol: str = ""
) -> None:
    direction = _add(measure, "direction", placement="above")
    dt = _add(direction, "direction-type")
    if tempo:
        metro = _add(dt, "metronome")
        _add(metro, "beat-unit", "quarter")
        _add(metro, "per-minute", tempo)
        _add(direction, "sound", tempo=str(tempo))
    elif symbol:
        _add(dt, symbol)
    else:
        _add(dt, "words", words)


def export_musicxml_bytes(score: ScoreDocument) -> bytes:
    doc = prepare_score(score, pad=False)
    m = doc.metadata
    root = ET.Element("score-partwise", version="4.0")
    _add(_add(root, "work"), "work-title", m.title)
    if m.subtitle:
        _add(root, "movement-title", m.subtitle)
    info = _add(root, "identification")
    _add(info, "creator", m.artist, type="composer")
    _add(info, "creator", m.tabber, type="arranger")
    parts = _add(root, "part-list")
    for index, t in enumerate(doc.tracks, 1):
        pid = f"P{index}"
        sp = _add(parts, "score-part", id=pid)
        _add(sp, "part-name", t.name)
        _add(_add(sp, "score-instrument", id=pid + "-I1"), "instrument-name", t.name)
        _add(
            _add(sp, "midi-instrument", id=pid + "-I1"),
            "midi-program",
            t.instrument_program + 1,
        )
        part = _add(root, "part", id=pid)
        divisions = lcm(
            96,
            *(
                b.duration.to_fraction().denominator
                for bar in t.bars
                for b in bar.beats
            ),
        )
        pending = {}
        previous = None
        for i, bar in enumerate(t.bars):
            measure = _add(part, "measure", number=str(i + 1))
            if bar.is_anacrusis:
                measure.set("implicit", "yes")
            if bar.repeat_start or bar.volta:
                left_barline = _add(measure, "barline", location="left")
                if bar.repeat_start:
                    _add(left_barline, "repeat", direction="forward")
                if bar.volta:
                    _add(
                        left_barline,
                        "ending",
                        number=",".join(str(v) for v in bar.volta),
                        type="start",
                    )
            meter = (bar.time_numerator, bar.time_denominator)
            if meter != previous:
                _attributes(measure, t, bar, divisions, m.key_signature, i == 0)
            previous = meter
            if bar.tempo or i == 0:
                _direction(measure, tempo=bar.tempo or m.tempo)
            if bar.section:
                _direction(measure, bar.section)
            for mark in bar.directions:
                if mark in ("Segno", "SegnoSegno"):
                    _direction(measure, symbol="segno")
                elif mark in ("Coda", "DoubleCoda"):
                    _direction(measure, symbol="coda")
                elif mark in _DIRECTION_WORDS:
                    _direction(measure, _DIRECTION_WORDS[mark])
            for b in bar.beats:
                if b.text:
                    _direction(measure, b.text)
                if b.chord:
                    _harmony(
                        measure, b.chord, b.chord_diagram or doc.chords.get(b.chord)
                    )
                _beat(measure, b, t, divisions, pending)
            if bar.repeat_end or bar.volta:
                right_barline = _add(measure, "barline", location="right")
                if bar.repeat_end:
                    _add(
                        right_barline,
                        "repeat",
                        direction="backward",
                        times=str(bar.repeat_end),
                    )
                if bar.volta:
                    _add(
                        right_barline,
                        "ending",
                        number=",".join(str(v) for v in bar.volta),
                        type="stop" if bar.repeat_end else "discontinue",
                    )
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def write_musicxml(score: ScoreDocument, path: Path | str) -> Path:
    path = Path(path)
    path.write_bytes(export_musicxml_bytes(score))
    return path
