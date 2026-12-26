"""逐小节校验。导出修整只作用于副本。"""

import re
from fractions import Fraction

from ..models.chords import (
    get_chord_diagram,
    normalize_chord_name,
    pitch_class,
    resolve_score_pop_chords,
)
from ..models.score import (
    Bar,
    BarWarning,
    Beat,
    DurationValue,
    ScoreDocument,
    Track,
    TabNote,
)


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


_ANON_CHORD_RE = re.compile(r"Chord\d+")
_VALID_TUPLETS = {(1, 1), (3, 2), (5, 4), (6, 4), (7, 4)}
_STD_TUNING = [64, 59, 55, 50, 45, 40]
_OPEN_BASS_TO_TREBLE = (40, 45, 50, 55, 59, 64)


def _fmt_dur(d: DurationValue) -> str:
    text = str(d.base) + "." * d.dots
    if (d.tuplet_num, d.tuplet_den) != (1, 1):
        text += (
            "/3"
            if (d.tuplet_num, d.tuplet_den) == (3, 2)
            else f"/{d.tuplet_num}:{d.tuplet_den}"
        )
    return text


def _chord_shape_issue(name: str, diagram) -> str | None:
    if diagram.source == "library" or diagram.base_fret != 1 or len(diagram.frets) != 6:
        return None
    key = normalize_chord_name(name)
    if not key:
        return None
    ref = get_chord_diagram(key)
    if ref is None or ref.base_fret != 1 or len(ref.frets) != 6:
        return None
    sounding = [
        (m + f) % 12
        for m, f in zip(_OPEN_BASS_TO_TREBLE, diagram.frets)
        if f is not None
    ]
    if not sounding:
        return None
    pcs = set(sounding)
    ref_pcs = {
        (m + f) % 12 for m, f in zip(_OPEN_BASS_TO_TREBLE, ref.frets) if f is not None
    }
    lowest = sounding[0]
    if "/" in key:
        bass = key.split("/", 1)[1]
        if lowest != pitch_class(bass):
            return f"斜杠和弦 {name} 的最低发音弦与低音 {bass} 不符，疑似漏标低音禁弹弦 x，请对照原图核对"
    extra = pcs - ref_pcs
    missing = ref_pcs - pcs
    if extra and (
        len(pcs & ref_pcs) < min(2, len(ref_pcs))
        or (lowest not in ref_pcs and bool(missing))
    ):
        return f"和弦 {name} 的指法音高与名称严重不符，疑似指法误识或漏标低音禁弹弦 x，请对照原图核对"
    return None


def validate_score(score: ScoreDocument) -> ScoreDocument:
    score.warnings[:] = [
        w
        for w in score.warnings
        if w.code
        not in {
            "ANON_CHORD",
            "EXCESSIVE_LEADING_REST",
            "DELAYED_FIRST_CHORD",
            "CHORD_SHAPE_MISMATCH",
        }
    ]
    bar_flagged_anon: set[str] = set()
    for track in score.tracks:
        repeat_stack = []
        leading_rest_bars = 0
        chord_bars = 0
        delayed_first_chord_bars = 0
        pending_hopo: dict[int, tuple[Bar, Beat, TabNote]] = {}
        pending_tie: dict[int, tuple[Bar, Beat, TabNote]] = {}
        prev_beat_notes: dict[int, TabNote] = {}
        for bar in track.bars:
            bar.warnings[:] = [
                w
                for w in bar.warnings
                if w.code
                not in {
                    "BEAT_MISMATCH",
                    "LOW_CONFIDENCE",
                    "INVALID_STRING",
                    "STRING_COLLISION",
                    "INVALID_REPEAT",
                    "INVALID_FRET",
                    "ANON_CHORD",
                    "REST_CONFLICT",
                    "STRUM_NOTE_CONFLICT",
                    "STRAY_PLUCK_IN_STRUM_BAR",
                    "HIGH_FRET_OUTLIER",
                    "CHORD_SHAPE_MISMATCH",
                    "ODD_TUPLET",
                    "HOPO_NO_DESTINATION",
                    "TIE_MISMATCH",
                }
            ]
            expected, actual = bar.expected_quarter_beats(), bar.actual_quarter_beats()
            label = f"第 {bar.index+1} 小节"
            if bar.repeat_start:
                repeat_stack.append(bar)
            if bar.repeat_end and repeat_stack:
                repeat_stack.pop()
            if (
                (bar.repeat_end and bar.repeat_end < 2)
                or any(not 1 <= v <= 8 for v in bar.volta)
                or len(set(bar.volta)) != len(bar.volta)
            ):
                bar.warnings.append(
                    BarWarning(
                        code="INVALID_REPEAT",
                        message=label + "反复次数或跳房子编号无效，请核对原图",
                    )
                )
            if not bar.is_anacrusis and actual != expected:
                diff = actual - expected
                delta = f"多 {_fmt(diff)} 拍" if diff > 0 else f"少 {_fmt(-diff)} 拍"
                seq = ", ".join(_fmt_dur(b.duration) for b in bar.beats) or "空"
                hint = ""
                odd_16th = (
                    sum(
                        1
                        for b in bar.beats
                        if b.duration.base == 16 and b.duration.dots == 0
                    )
                    % 2
                    == 1
                )
                if diff == Fraction(-1, 4) and odd_16th:
                    hint = "；提示：常见原因为某拍漏检附点（如 8→8.）或漏识 1 个十六分音符，请对照原图核对，禁止把无关 16 分硬改为 8 分凑拍"
                bar.warnings.append(
                    BarWarning(
                        code="BEAT_MISMATCH",
                        message=(
                            f"{label}总时值为 {_fmt(actual)} 拍（{delta}），"
                            f"与 {bar.time_numerator}/{bar.time_denominator} 拍"
                            f"（{_fmt(expected)} 拍）不符；当前拍列: [{seq}]{hint}"
                        ),
                    )
                )
            if (
                len(bar.beats) >= 2
                and bar.beats[0].is_rest
                and any(not b.is_rest for b in bar.beats[1:])
            ):
                leading_rest_bars += 1
            if any(b.chord for b in bar.beats):
                chord_bars += 1
                if (
                    len(bar.beats) >= 2
                    and not bar.beats[0].chord
                    and bar.beats[1].chord
                ):
                    delayed_first_chord_bars += 1
            low = []
            count = 0
            anon_seen: set[str] = set()
            strum_beats = sum(1 for b in bar.beats if b.strum in {"down", "up"})
            pluck_x_beats = sum(
                1
                for b in bar.beats
                if any(n.source_symbol == "pluck_x" for n in b.notes)
            )
            high_frets = [
                n.fret
                for b in bar.beats
                for n in b.notes
                if n.source_symbol == "number" and n.fret >= 5
            ]
            flag_high_outlier = (
                pluck_x_beats >= 3
                and 1 <= len(high_frets) <= 2
                and all(f >= 10 for f in high_frets)
            )
            for pos, beat in enumerate(bar.beats, 1):
                used = {}
                for note in beat.notes:
                    if note.string in used:
                        bar.warnings.append(
                            BarWarning(
                                code="STRING_COLLISION",
                                severity="error",
                                beat_id=beat.id,
                                message=f"{label}拍位 {pos} 第 {note.string} 弦同时出现 {used[note.string]} 和 {note.fret} 品，请核对括号音、延音或重复识别",
                            )
                        )
                    used[note.string] = note.fret
                if (
                    beat.duration.tuplet_num,
                    beat.duration.tuplet_den,
                ) not in _VALID_TUPLETS:
                    bar.warnings.append(
                        BarWarning(
                            code="ODD_TUPLET",
                            message=f"{label}存在非常规连音 {_fmt_dur(beat.duration)}，疑似自动凑拍产物，请对照原图核对真实时值",
                            beat_id=beat.id,
                        )
                    )
                if beat.chord and _ANON_CHORD_RE.fullmatch(beat.chord):
                    bar_flagged_anon.add(beat.chord)
                    if beat.chord not in anon_seen:
                        anon_seen.add(beat.chord)
                        bar.warnings.append(
                            BarWarning(
                                code="ANON_CHORD",
                                message=f"{label}存在未替换的占位和弦 {beat.chord}，请对照原图改为实际和弦名",
                                beat_id=beat.id,
                            )
                        )
                if beat.is_rest and (beat.notes or beat.strum != "none"):
                    bar.warnings.append(
                        BarWarning(
                            code="REST_CONFLICT",
                            severity="error",
                            message=f"{label}存在休止符与音符或扫弦同时生效的拍位，请保留其一",
                            beat_id=beat.id,
                        )
                    )
                is_adjacent_two_string_x = (
                    len(beat.notes) == 2
                    and all(n.source_symbol == "pluck_x" for n in beat.notes)
                    and abs(beat.notes[0].string - beat.notes[1].string) == 1
                )
                if (
                    not beat.is_rest
                    and beat.strum in {"down", "up"}
                    and 1 <= len(beat.notes) <= 2
                    and all(n.source_symbol != "strum" for n in beat.notes)
                    and not is_adjacent_two_string_x
                ):
                    bar.warnings.append(
                        BarWarning(
                            code="STRUM_NOTE_CONFLICT",
                            message=f"{label}存在扫弦拍混入 {len(beat.notes)} 个孤立音符，编译时会跳过扫弦展开，请删除杂音或移除 strum 字段",
                            beat_id=beat.id,
                        )
                    )
                if (
                    strum_beats >= 4
                    and not beat.is_rest
                    and beat.strum == "none"
                    and 1 <= len(beat.notes) <= 2
                    and not all(n.technique.tie_destination for n in beat.notes)
                ):
                    bar.warnings.append(
                        BarWarning(
                            code="STRAY_PLUCK_IN_STRUM_BAR",
                            message=f"{label}以扫弦为主但存在无扫弦标记的孤立单音拍，疑似漏识扫弦箭头或混入杂音，请对照原图核对",
                            beat_id=beat.id,
                        )
                    )
                # 校验击勾弦（H/P）与延音（tie_start/tie）在相邻拍上的同弦闭合关系
                if beat.is_rest or not beat.notes:
                    for s_no, (obar, obeat, _) in pending_hopo.items():
                        obar.warnings.append(
                            BarWarning(
                                code="HOPO_NO_DESTINATION",
                                message=f"第 {obar.index + 1} 小节第 {s_no} 弦的击/勾弦标记后紧跟休止符，缺少同弦目标音（h/p 应标在起始音上）",
                                beat_id=obeat.id,
                            )
                        )
                    pending_hopo.clear()
                    for s_no, (obar, obeat, _) in pending_tie.items():
                        obar.warnings.append(
                            BarWarning(
                                code="TIE_MISMATCH",
                                message=f"第 {obar.index + 1} 小节第 {s_no} 弦的延音起点（tie_start）后紧跟休止符，未闭合到同弦延音终点",
                                beat_id=obeat.id,
                            )
                        )
                    pending_tie.clear()
                    prev_beat_notes = {}
                else:
                    cur_by_str = {n.string: n for n in beat.notes}
                    for s_no, (obar, obeat, _) in pending_hopo.items():
                        if s_no not in cur_by_str:
                            obar.warnings.append(
                                BarWarning(
                                    code="HOPO_NO_DESTINATION",
                                    message=f"第 {obar.index + 1} 小节第 {s_no} 弦的击/勾弦标记在下一拍缺少同弦目标音（h/p 应标在起始音上）",
                                    beat_id=obeat.id,
                                )
                            )
                    for s_no, (obar, obeat, onote) in pending_tie.items():
                        dest = cur_by_str.get(s_no)
                        if dest is None or not dest.technique.tie_destination:
                            obar.warnings.append(
                                BarWarning(
                                    code="TIE_MISMATCH",
                                    message=f"第 {obar.index + 1} 小节第 {s_no} 弦的延音起点（tie_start）在下一拍缺少同弦 tie 终点",
                                    beat_id=obeat.id,
                                )
                            )
                        elif dest.fret != onote.fret:
                            bar.warnings.append(
                                BarWarning(
                                    code="TIE_MISMATCH",
                                    message=f"{label}第 {s_no} 弦延音终点（{dest.fret} 品）与起点（{onote.fret} 品）品位不一致，请核对和弦与弦范围",
                                    beat_id=beat.id,
                                )
                            )
                    for n in beat.notes:
                        if n.technique.tie_destination and n.string not in pending_tie:
                            prev_n = prev_beat_notes.get(n.string)
                            if prev_n is None or prev_n.fret != n.fret:
                                bar.warnings.append(
                                    BarWarning(
                                        code="TIE_MISMATCH",
                                        message=f"{label}第 {n.string} 弦的延音终点（tie）缺少前一拍同弦同品位起点",
                                        beat_id=beat.id,
                                    )
                                )
                    pending_hopo = {
                        n.string: (bar, beat, n)
                        for n in beat.notes
                        if n.technique.hammer_on or n.technique.pull_off
                    }
                    pending_tie = {
                        n.string: (bar, beat, n)
                        for n in beat.notes
                        if n.technique.tie_origin
                    }
                    prev_beat_notes = cur_by_str
                if (
                    track.tuning == _STD_TUNING
                    and beat.chord
                    and beat.chord_diagram
                    and beat.strum in {"down", "up"}
                    and not _ANON_CHORD_RE.fullmatch(beat.chord)
                ):
                    inline_msg = _chord_shape_issue(beat.chord, beat.chord_diagram)
                    if inline_msg:
                        bar.warnings.append(
                            BarWarning(
                                code="CHORD_SHAPE_MISMATCH",
                                message=f"{label}内联和弦图异常：{inline_msg}",
                                beat_id=beat.id,
                            )
                        )
                if flag_high_outlier:
                    outliers = [
                        n
                        for n in beat.notes
                        if n.source_symbol == "number" and n.fret >= 10
                    ]
                    if outliers:
                        bad = "、".join(f"{n.string}弦{n.fret}品" for n in outliers)
                        bar.warnings.append(
                            BarWarning(
                                code="HIGH_FRET_OUTLIER",
                                message=f"{label}开放把位分解中出现孤立高品位 {bad}，疑似符杆/水印误识，请对照原图核对",
                                beat_id=beat.id,
                            )
                        )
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
        for s_no, (obar, obeat, _) in pending_hopo.items():
            obar.warnings.append(
                BarWarning(
                    code="HOPO_NO_DESTINATION",
                    message=f"第 {obar.index + 1} 小节第 {s_no} 弦的击/勾弦标记在曲末缺少同弦目标音（h/p 应标在起始音上）",
                    beat_id=obeat.id,
                )
            )
        for s_no, (obar, obeat, _) in pending_tie.items():
            obar.warnings.append(
                BarWarning(
                    code="TIE_MISMATCH",
                    message=f"第 {obar.index + 1} 小节第 {s_no} 弦的延音起点（tie_start）在曲末未闭合",
                    beat_id=obeat.id,
                )
            )
        if score.recognition:
            for opened in repeat_stack:
                opened.warnings.append(
                    BarWarning(
                        code="INVALID_REPEAT",
                        message=f"第 {opened.index+1} 小节前反复缺少对应后反复，请检查相邻页",
                    )
                )
        total_bars = len(track.bars)
        if total_bars >= 8 and leading_rest_bars * 5 >= total_bars * 3:
            score.warnings.append(
                BarWarning(
                    code="EXCESSIVE_LEADING_REST",
                    message=(
                        f"音轨「{track.name}」有 {leading_rest_bars}/{total_bars} 个小节"
                        f"以休止符开头，疑似把第 1 拍扫弦或跨小节延音误写成了休止符，请对照原图核对"
                    ),
                )
            )
        if (
            total_bars >= 8
            and delayed_first_chord_bars >= 4
            and delayed_first_chord_bars * 2 >= chord_bars
        ):
            score.warnings.append(
                BarWarning(
                    code="DELAYED_FIRST_CHORD",
                    message=(
                        f"音轨「{track.name}」有 {delayed_first_chord_bars}/{chord_bars} 个含和弦小节"
                        f"把首个和弦挂在第 2 拍而非第 1 拍，疑似初识偏移，请核对首拍和弦对齐"
                    ),
                )
            )
    leftover_anon = sorted(
        name
        for name in score.chords
        if _ANON_CHORD_RE.fullmatch(name) and name not in bar_flagged_anon
    )
    if leftover_anon:
        score.warnings.append(
            BarWarning(
                code="ANON_CHORD",
                message=f"顶层 chords 仍残留未清理的占位和弦：{', '.join(leftover_anon)}",
            )
        )
    if score.tracks and score.tracks[0].tuning == _STD_TUNING:
        for name, diagram in score.chords.items():
            if _ANON_CHORD_RE.fullmatch(name):
                continue
            msg = _chord_shape_issue(name, diagram)
            if msg:
                score.warnings.append(
                    BarWarning(code="CHORD_SHAPE_MISMATCH", message=msg)
                )
    return score


def resolve_score(score: ScoreDocument, tab_style: str = "auto") -> ScoreDocument:
    for track in score.tracks:
        for index, bar in enumerate(track.bars):
            bar.index = index
            for beat in bar.beats:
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
