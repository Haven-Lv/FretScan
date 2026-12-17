"""逐小节校验。导出修整只作用于副本。"""

import re
from fractions import Fraction

from ..models.chords import resolve_score_pop_chords
from ..models.score import Bar, BarWarning, Beat, DurationValue, ScoreDocument, Track


def clean_xml(value: object) -> str:
    return re.sub(
        r"[^\x09\x0a\x0d\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]", "", str(value)
    )


def key_info(key: str) -> tuple[int, bool]:
    key = key.replace("♯", "#").replace("♭", "b")
    minor = key.endswith("m")
    keys = (
        "Abm Ebm Bbm Fm Cm Gm Dm Am Em Bm F#m C#m G#m D#m A#m"
        if minor
        else "Cb Gb Db Ab Eb Bb F C G D A E B F# C#"
    ).split()
    return (keys.index(key) - 7 if key in keys else 0), minor


def _fmt(value: Fraction) -> str:
    return (
        str(float(value)).removesuffix(".0")
        if value.denominator & (value.denominator - 1) == 0
        else str(value)
    )


def validate_score(score: ScoreDocument) -> ScoreDocument:
    for track in score.tracks:
        for bar in track.bars:
            bar.warnings[:] = [
                w
                for w in bar.warnings
                if w.code
                not in {
                    "BEAT_MISMATCH",
                    "LOW_CONFIDENCE",
                    "INVALID_STRING",
                    "INVALID_FRET",
                }
            ]
            expected, actual = bar.expected_quarter_beats(), bar.actual_quarter_beats()
            label = f"第 {bar.index+1} 小节"
            if not bar.is_anacrusis and actual != expected:
                bar.warnings.append(
                    BarWarning(
                        code="BEAT_MISMATCH",
                        message=f"{label}总时值为 {_fmt(actual)} 拍，与 {bar.time_numerator}/{bar.time_denominator} 拍（{_fmt(expected)} 拍）不符",
                    )
                )
            low = []
            count = 0
            for beat in bar.beats:
                nlow = sum(n.confidence < 0.72 for n in beat.notes)
                if beat.confidence < 0.72 or nlow:
                    low.append(beat.id)
                count += nlow
                for n in beat.notes:
                    if not 1 <= n.string <= track.string_count:
                        bar.warnings.append(
                            BarWarning(
                                code="INVALID_STRING",
                                severity="error",
                                message=f"{label}弦号 {n.string} 超出 1～{track.string_count}",
                                beat_id=beat.id,
                            )
                        )
                    if not 0 <= n.fret <= 24:
                        bar.warnings.append(
                            BarWarning(
                                code="INVALID_FRET",
                                severity="error",
                                message=f"{label}品位 {n.fret} 超出 0～24",
                                beat_id=beat.id,
                            )
                        )
            if low:
                bar.warnings.append(
                    BarWarning(
                        code="LOW_CONFIDENCE",
                        message=f"{label}有 {len(low)} 个拍位需核对，其中含 {count} 个低置信度音符",
                        beat_id=low[0],
                    )
                )
    return score


def resolve_score(score: ScoreDocument, tab_style: str = "auto") -> ScoreDocument:
    for track in score.tracks:
        for index, bar in enumerate(track.bars):
            bar.index = index
            for beat in bar.beats:
                # 整页 VLM 与局部复核均可能已用旧和弦库生成过扫弦。
                if beat.strum != "none":
                    beat.notes[:] = [
                        n for n in beat.notes if n.edited or n.source_symbol != "strum"
                    ]
                if beat.chord_diagram and beat.chord_diagram.source == "library":
                    beat.chord_diagram = None
                if tab_style == "numeric":
                    for note in beat.notes:
                        if note.source_symbol == "pluck_x" and not note.edited:
                            note.fret = 0
                            note.source_symbol = "dead_x"
                            note.technique.dead_note = True
    return validate_score(resolve_score_pop_chords(score))


def _exact_duration(length: Fraction) -> DurationValue:
    # 优先使用普通或附点时值，避免把半拍等常见时值写成特殊连音。
    for num, den in ((1, 1), (3, 2), (5, 4), (7, 4)):
        for dots in (0, 1, 2):
            base = Fraction(4 * den, num) * (2 - Fraction(1, 2**dots)) / length
            if base in (1, 2, 4, 8, 16, 32, 64):
                return DurationValue(
                    base=int(base), dots=dots, tuplet_num=num, tuplet_den=den
                )
    return DurationValue(
        base=4, tuplet_num=length.denominator, tuplet_den=length.numerator
    )


def _parts(length: Fraction) -> list[DurationValue]:
    result = []
    for base in (1, 2, 4, 8, 16, 32, 64):
        unit = Fraction(4, base)
        while length >= unit:
            result.append(DurationValue(base=base))
            length -= unit
    if length:
        result.append(_exact_duration(length))
    return result


def auto_pad_or_trim_bar_beats(bar: Bar) -> list[Beat]:
    beats = []
    left = bar.expected_quarter_beats()
    for original in bar.beats:
        if left <= 0:
            break
        beat = original.model_copy(deep=True)
        length = beat.duration.to_fraction()
        if length > left:
            beat.duration = _exact_duration(left)
            length = left
        beats.append(beat)
        left -= length
    if not beats or not bar.is_anacrusis:
        beats.extend(Beat(is_rest=True, duration=d) for d in _parts(left))
    return beats


def prepare_score(score: ScoreDocument, pad: bool = True) -> ScoreDocument:
    doc = score.model_copy(deep=True)
    if not doc.tracks:
        doc.tracks.append(Track())
    size = max(1, max(len(t.bars) for t in doc.tracks))
    for i in range(size):
        ref = next((t.bars[i] for t in doc.tracks if i < len(t.bars)), Bar(index=i))
        for t in doc.tracks:
            if len(t.bars) <= i:
                t.bars.append(
                    Bar(
                        index=i,
                        time_numerator=ref.time_numerator,
                        time_denominator=ref.time_denominator,
                    )
                )
    resolve_score_pop_chords(doc)
    for t in doc.tracks:
        for bar in t.bars:
            if pad or not bar.beats:
                bar.beats = auto_pad_or_trim_bar_beats(bar)
            for b in bar.beats:
                if b.is_rest:
                    b.notes = []
                for n in b.notes:
                    if not 1 <= n.string <= t.string_count or not 0 <= n.fret <= 24:
                        raise ValueError(
                            f"{t.name} 第 {bar.index+1} 小节存在非法弦号或品位"
                        )
                b.is_rest = not b.notes
    return doc
