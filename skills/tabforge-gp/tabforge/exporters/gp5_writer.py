"""通过 PyGuitarPro 写出 GBK 编码的 GP5.10。"""

from __future__ import annotations

from fractions import Fraction
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING

from ..models.score import Beat, ChordDiagram, DurationValue, ScoreDocument, TabNote
from .validator import key_info, prepare_score

if TYPE_CHECKING:
    import guitarpro.models as gm

_SLIDES = {
    "shift": "shiftSlideTo",
    "legato": "legatoSlideTo",
    "in_above": "intoFromAbove",
    "in_below": "intoFromBelow",
    "out_down": "outDownwards",
    "out_up": "outUpwards",
}
_GP5_TARGETS = {
    "Coda": "Coda",
    "DoubleCoda": "Double Coda",
    "Segno": "Segno",
    "SegnoSegno": "Segno Segno",
    "Fine": "Fine",
}
_GP5_JUMPS = {
    "ToCoda": "Da Coda",
    "DaCoda": "Da Coda",
    "DaDoubleCoda": "Da Double Coda",
    "DC": "Da Capo",
    "DaCapo": "Da Capo",
    "DCAlCoda": "Da Capo al Coda",
    "DaCapoAlCoda": "Da Capo al Coda",
    "DaCapoAlDoubleCoda": "Da Capo al Double Coda",
    "DCAlFine": "Da Capo al Fine",
    "DaCapoAlFine": "Da Capo al Fine",
    "DS": "Da Segno",
    "DalSegno": "Da Segno",
    "DaSegno": "Da Segno",
    "DSAlCoda": "Da Segno al Coda",
    "DalSegnoAlCoda": "Da Segno al Coda",
    "DaSegnoAlCoda": "Da Segno al Coda",
    "DaSegnoAlDoubleCoda": "Da Segno al Double Coda",
    "DSAlFine": "Da Segno al Fine",
    "DalSegnoAlFine": "Da Segno al Fine",
    "DaSegnoAlFine": "Da Segno al Fine",
}


def sanitize_gbk_text(text: str) -> str:
    return (
        text.translate(str.maketrans({"♭": "b", "♯": "#", "×": "x", "—": "-"}))
        .encode("gbk", "replace")
        .decode("gbk")
    )


def _text(value: str, limit: int = 255) -> str:
    # 固定长度字段按字节截断，避免留下半个汉字。
    return sanitize_gbk_text(value).encode("gbk")[:limit].decode("gbk", "ignore")


def _note(beat: gm.Beat, n: TabNote, dynamic: str, continuation: bool) -> gm.Note:
    from guitarpro import models as g

    fx = n.technique
    kind = (
        g.NoteType.dead
        if fx.dead_note
        else g.NoteType.tie
        if continuation or fx.tie_destination
        else g.NoteType.normal
    )
    velocity = 15 + 16 * ("ppp", "pp", "p", "mp", "mf", "f", "ff", "fff").index(dynamic)
    note = g.Note(beat, string=n.string, value=n.fret, type=kind, velocity=velocity)
    e = note.effect
    e.hammer = fx.hammer_on or fx.pull_off
    e.palmMute = fx.palm_mute
    e.ghostNote = fx.ghost
    e.staccato = fx.staccato
    e.vibrato = fx.vibrato
    if fx.slide != "none":
        e.slides = [getattr(g.SlideType, _SLIDES[fx.slide])]
    if fx.harmonic == "natural":
        e.harmonic = g.NaturalHarmonic()
    elif fx.harmonic == "pinch":
        e.harmonic = g.PinchHarmonic()
    elif fx.harmonic == "artificial":
        e.harmonic = g.ArtificialHarmonic()
    if fx.bend_semitones > 0 and not continuation:
        value = round(fx.bend_semitones * 2)
        e.bend = g.BendEffect(
            type=g.BendType.bend,
            value=round(fx.bend_semitones * 50),
            points=[g.BendPoint(0, 0), g.BendPoint(6, value), g.BendPoint(12, value)],
        )
    return note


def _effects(beat: gm.Beat, b: Beat, diagram: ChordDiagram | None, size: int) -> None:
    from guitarpro import models as g

    beat.text = _text(b.text)
    if b.strum != "none":
        direction = (
            g.BeatStrokeDirection.down
            if b.strum.endswith("down")
            else g.BeatStrokeDirection.up
        )
        beat.effect.stroke = g.BeatStroke(
            direction=direction, value=16 if b.strum.startswith("arpeggio") else 32
        )
    if b.chord:
        chord = g.Chord(
            size,
            name=_text(b.chord, 22),
            newFormat=True,
            show=True,
            sharp=True,
            add=False,
            firstFret=1,
        )
        if diagram:
            chord.firstFret = diagram.base_fret
            chord.strings = [-1 if f is None else f for f in reversed(diagram.frets)]
        beat.effect.chord = chord


def _durations(d: DurationValue) -> list[gm.Duration]:
    from guitarpro import models as g

    # GP5 只支持单附点与固定连音比例，复附点拆成延音。
    if d.dots < 2 and (d.tuplet_num, d.tuplet_den) in g.Tuplet.supportedTuplets:
        return [
            g.Duration(
                value=d.base,
                isDotted=bool(d.dots),
                tuplet=g.Tuplet(d.tuplet_num, d.tuplet_den),
            )
        ]
    left = d.to_fraction()
    result = []
    for ratio in (
        Fraction(1),
        Fraction(2, 3),
        Fraction(4, 5),
        Fraction(4, 7),
        Fraction(8, 9),
        Fraction(8, 11),
        Fraction(8, 13),
    ):
        if (left * 16 / ratio).denominator != 1:
            continue
        for base in (1, 2, 4, 8, 16, 32, 64):
            unit = Fraction(4, base) * ratio
            while left >= unit:
                result.append(
                    g.Duration(
                        value=base, tuplet=g.Tuplet(ratio.denominator, ratio.numerator)
                    )
                )
                left -= unit
        return result
    raise ValueError(f"GP5 无法精确表示 {left} 拍，请改用 GP7")


def export_gp5_bytes(score: ScoreDocument) -> bytes:
    import guitarpro as gp
    from guitarpro import models as g

    doc = prepare_score(score)
    m = doc.metadata
    song = g.Song()
    song.title, song.subtitle, song.artist, song.album, song.tab = map(
        _text, (m.title, m.subtitle, m.artist, m.album, m.tabber)
    )
    song.notice = [_text(s) for s in m.notices.splitlines()]
    song.tempo = doc.tracks[0].bars[0].tempo or m.tempo
    song.measureHeaders.clear()
    song.tracks.clear()
    start = g.Duration.quarterTime
    fifths, minor = key_info(m.key_signature)
    song.key = g.KeySignature((fifths, int(minor)))
    for i, bar in enumerate(doc.tracks[0].bars):
        header = g.MeasureHeader(number=i + 1, start=start, keySignature=song.key)
        header.timeSignature.numerator = bar.time_numerator
        header.timeSignature.denominator.value = bar.time_denominator
        header.isRepeatOpen = bar.repeat_start
        header.repeatClose = bar.repeat_end - 1 if bar.repeat_end else -1
        if bar.volta:
            header.repeatAlternative = sum(
                1 << (v - 1) for v in bar.volta if 1 <= v <= 8
            )
        for mark in bar.directions:
            if mark in _GP5_TARGETS:
                header.direction = g.DirectionSign(name=_GP5_TARGETS[mark])
            elif mark in _GP5_JUMPS:
                header.fromDirection = g.DirectionSign(name=_GP5_JUMPS[mark])
        if bar.section:
            header.marker = g.Marker(title=_text(bar.section))
        song.measureHeaders.append(header)
        start += header.length
    channels = [i for i in range(64) if i % 16 != 9]
    for i, t in enumerate(doc.tracks):
        if t.string_count > 7:
            raise ValueError("GP5 最多支持 7 弦，请改用 GP7 或 MusicXML")
        track = g.Track(song, number=i + 1, name=_text(t.name, 40), measures=[])
        song.tracks.append(track)
        track.strings = [
            g.GuitarString(number=k, value=v) for k, v in enumerate(t.tuning, 1)
        ]
        track.offset = t.capo
        track.channel.instrument = t.instrument_program
        track.channel.channel = channels[2 * i]
        track.channel.effectChannel = channels[2 * i + 1]
        first_lyric_bar = next(
            (bi + 1 for bi, bar in enumerate(t.bars) if any(b.lyric for b in bar.beats)),
            None,
        )
        if first_lyric_bar is not None and not song.lyrics.trackChoice:
            tokens = [
                sanitize_gbk_text(b.lyric).replace(" ", "+") if b.lyric else "-"
                for bar in t.bars[first_lyric_bar - 1 :]
                for b in bar.beats
                if not b.is_rest
            ]
            while tokens and tokens[-1] == "-":
                tokens.pop()
            song.lyrics.trackChoice = i + 1
            song.lyrics.lines[0].startingMeasure = first_lyric_bar
            song.lyrics.lines[0].lyrics = " ".join(tokens)
        for header, bar in zip(song.measureHeaders, t.bars):
            measure = g.Measure(track, header)
            track.measures.append(measure)
            voice = measure.voices[0]
            start = header.start
            for b in bar.beats:
                for j, duration in enumerate(_durations(b.duration)):
                    beat = g.Beat(
                        voice,
                        start=start,
                        duration=duration,
                        status=g.BeatStatus.rest if b.is_rest else g.BeatStatus.normal,
                    )
                    if not j:
                        _effects(
                            beat,
                            b,
                            b.chord_diagram or doc.chords.get(b.chord or ""),
                            t.string_count,
                        )
                    if not i and not voice.beats and bar.tempo and bar.index:
                        beat.effect.mixTableChange = g.MixTableChange(
                            tempo=g.MixTableItem(value=bar.tempo, duration=0)
                        )
                    beat.notes = [_note(beat, n, b.dynamic, j > 0) for n in b.notes]
                    voice.beats.append(beat)
                    start += duration.time
    stream = BytesIO()
    gp.write(song, stream, version=(5, 1, 0), encoding="gbk")
    return stream.getvalue()


def write_gp5(score: ScoreDocument, path: Path | str) -> Path:
    path = Path(path)
    path.write_bytes(export_gp5_bytes(score))
    return path
