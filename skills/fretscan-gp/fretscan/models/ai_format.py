"""Compact editable score. Review issues are a snapshot, never validation input."""

import json
from pathlib import Path
import re

from ..exporters.validator import resolve_score
from .score import (
    Bar,
    Beat,
    ChordDiagram,
    DurationValue,
    NoteTechnique,
    ScoreDocument,
    TabNote,
    Track,
)

FORMAT = "fretscan-ai-v1"
LEGACY_FORMATS = {"tabforge-ai-v1"}
_FLAGS = {
    "h": "hammer_on",
    "p": "pull_off",
    "~": "vibrato",
    "pm": "palm_mute",
    "tie": "tie_destination",
    "tie_start": "tie_origin",
    "ghost": "ghost",
    "st": "staccato",
}
_TRACK = {"string_count", "capo", "tuning", "name", "instrument_program"}
_BAR = {
    "section",
    "tempo",
    "repeat_start",
    "repeat_end",
    "volta",
    "directions",
    "is_anacrusis",
}
_BEAT = {"chord", "strum", "lyric", "text", "dynamic"}


def _duration(d):
    text = str(d.base) + "." * d.dots
    if (d.tuplet_num, d.tuplet_den) != (1, 1):
        text += (
            "/3"
            if (d.tuplet_num, d.tuplet_den) == (3, 2)
            else f"/{d.tuplet_num}:{d.tuplet_den}"
        )
    return text


def _parse_duration(value):
    match = re.fullmatch(r"(\d+)(\.{0,2})(?:/(\d+)(?::(\d+))?)?", str(value).strip())
    if not match:
        raise ValueError(f"无效时值 {value}")
    return DurationValue(
        base=int(match[1]),
        dots=len(match[2]),
        tuplet_num=int(match[3] or 1),
        tuplet_den=int(match[4] or (2 if match[3] else 1)),
    )


def _shape(diagram):
    frets = [None if f == -1 else f for f in diagram.frets]
    if diagram.base_fret != 1 or diagram.barres:
        return dict(frets=frets, base_fret=diagram.base_fret, barres=diagram.barres)
    if all(f is None or 0 <= f <= 9 for f in frets):
        return "".join("x" if f is None else str(f) for f in frets)
    return frets


def _diagram(name, value):
    options = value if isinstance(value, dict) else {"frets": value}
    frets = options["frets"]
    if isinstance(frets, str):
        frets = [None if c.lower() == "x" else int(c) for c in frets]
    return ChordDiagram(
        name=name,
        frets=frets,
        source="manual",
        base_fret=options.get("base_fret", 1),
        barres=options.get("barres", []),
    )


def _note(n):
    t = n.technique
    fret = n.fret
    if t.dead_note or n.source_symbol == "dead_x":
        fret = "X"
    elif n.source_symbol == "pluck_x" and not n.edited:
        fret = "x"
    tokens = [k for k, v in _FLAGS.items() if getattr(t, v)]
    if t.slide != "none":
        tokens.append("s" if t.slide == "shift" else "s:" + t.slide)
    if t.harmonic != "none":
        tokens.append("harm:" + t.harmonic)
    if t.bend_semitones:
        tokens.append("b" + str(t.bend_semitones).removesuffix(".0"))
    return [n.string, fret, " ".join(tokens)] if tokens else [n.string, fret]


def _parse_note(value):
    if isinstance(value, dict):
        value = [value["string"], value["fret"], value.get("tech", "")]
    string, fret, *tail = value
    if len(tail) > 1:
        raise ValueError("音符最多包含弦号、品位和技巧")
    attrs = {"dead_note": fret == "X"}
    for token in (tail[0] if tail else "").split():
        if token in _FLAGS:
            attrs[_FLAGS[token]] = True
        elif token == "s" or token.startswith("s:"):
            attrs["slide"] = token[2:] or "shift"
        elif token.startswith("harm:"):
            attrs["harmonic"] = token[5:]
        elif token.startswith("b"):
            attrs["bend_semitones"] = float(token[1:])
        else:
            raise ValueError(f"未知技巧 {token}")
    symbol = {"x": "pluck_x", "X": "dead_x"}.get(fret, "number")
    return TabNote(
        string=string,
        fret=fret if symbol == "number" else 0,
        source_symbol=symbol,
        technique=NoteTechnique(**attrs),
    )


def _beat(b, chords):
    out = {"d": _duration(b.duration)}
    if b.is_rest:
        out["rest"] = True
    out.update(
        {
            k: v
            for k, v in b.model_dump(include=_BEAT, exclude_defaults=True).items()
            if v
        }
    )
    if b.chord_diagram:
        name = b.chord or b.chord_diagram.name
        out["chord"] = name
        shape = _shape(b.chord_diagram)
        if chords.setdefault(name, shape) != shape:
            if isinstance(shape, dict):
                out.update(shape)
            else:
                out["frets"] = shape
    if b.notes and not (
        b.strum != "none"
        and all(n.source_symbol == "strum" and not n.edited for n in b.notes)
    ):
        out["n"] = [_note(n) for n in b.notes]
    return out


def _parse_beat(data):
    notes = data.get("n", [])
    if isinstance(notes, dict) or (notes and not isinstance(notes[0], (list, dict))):
        notes = [notes]
    diagram = None
    if "frets" in data:
        diagram = _diagram(data["chord"], data)
    return Beat(
        duration=_parse_duration(data.get("d", 8)),
        is_rest=data.get("rest", False),
        notes=[_parse_note(n) for n in notes],
        chord_diagram=diagram,
        **{k: data[k] for k in _BEAT if k in data},
    )


def review_issues(score):
    issues = []
    locations = {}
    for track in score.tracks:
        for i, bar in enumerate(track.bars, 1):
            locations.update((beat.id, i) for beat in bar.beats)
            for w in bar.warnings:
                if w.severity != "info":
                    issues.append(dict(bar=i, code=w.code, message=w.message))
    for w in score.warnings:
        if w.severity != "info":
            issues.append(
                dict(bar=locations.get(w.beat_id), code=w.code, message=w.message)
            )
    return issues


def _track_dict(track, chords):
    meta = track.model_dump(include=_TRACK, exclude_defaults=True)
    meta.update(capo=track.capo, tuning=track.tuning, string_count=track.string_count)
    bars = []
    for i, bar in enumerate(track.bars, 1):
        item = dict(bar=i)
        if bar.source_page is not None:
            item["page"] = bar.source_page
        if bar.source_row is not None:
            item["row"] = bar.source_row
        item["meter"] = f"{bar.time_numerator}/{bar.time_denominator}"
        item.update(bar.model_dump(include=_BAR, exclude_defaults=True))
        item["beats"] = [_beat(b, chords) for b in bar.beats]
        bars.append(item)
    return dict(metadata=meta, bars=bars)


def score_to_ai_dict(score: ScoreDocument) -> dict:
    meta = score.metadata.model_dump()
    for k in ("subtitle", "album", "tabber", "notices"):
        if meta[k] == type(score.metadata).model_fields[k].default:
            del meta[k]
    chords = {name: _shape(d) for name, d in score.chords.items()}
    first = _track_dict(score.tracks[0] if score.tracks else Track(), chords)
    meta.update(first["metadata"])
    data = dict(
        format=FORMAT,
        metadata=meta,
        chords=chords,
        review_issues=review_issues(score),
        bars=first["bars"],
    )
    if len(score.tracks) > 1:
        data["extra_tracks"] = [_track_dict(t, chords) for t in score.tracks[1:]]
    return data


def score_to_ai_json(score: ScoreDocument) -> str:
    # 一拍一行，避免嵌套数字数组占满屏幕。
    text = json.dumps(score_to_ai_dict(score), ensure_ascii=False, indent=2)
    return re.sub(
        r'\{\n + "d": [^{}]*?\n +\}',
        lambda m: json.dumps(json.loads(m[0]), ensure_ascii=False),
        text,
    )


def _parse_track(data):
    meta = data.get("metadata", {})
    bars = []
    for i, item in enumerate(data["bars"]):
        num, den = item.get("meter", "4/4").split("/")
        bars.append(
            Bar(
                index=i,
                time_numerator=num,
                time_denominator=den,
                source_page=item.get("page"),
                source_row=item.get("row"),
                beats=[_parse_beat(b) for b in item.get("beats", [])],
                **{k: item[k] for k in _BAR if k in item},
            )
        )
    return Track(bars=bars, **{k: meta[k] for k in _TRACK if k in meta})


def ai_dict_to_score(data: dict) -> ScoreDocument:
    if not isinstance(data, dict):
        raise ValueError("谱面必须是 JSON 对象")
    if data.get("format") in {FORMAT, *LEGACY_FORMATS} or (
        "bars" in data and "tracks" not in data
    ):
        try:
            score = ScoreDocument(
                metadata=data.get("metadata", {}),
                chords={
                    name: _diagram(name, v)
                    for name, v in data.get("chords", {}).items()
                },
                tracks=[_parse_track(t) for t in [data, *data.get("extra_tracks", [])]],
            )
        except (KeyError, TypeError, AttributeError, IndexError) as exc:
            raise ValueError(f"谱面字段错误 {exc}") from exc
    elif "tracks" in data:
        score = ScoreDocument.model_validate(data)
    else:
        raise ValueError("缺少 bars 或 tracks")
    return resolve_score(score)


def load_score_from_json(text_or_path) -> ScoreDocument:
    if isinstance(text_or_path, bytes):
        text = text_or_path.decode("utf-8-sig")
    elif isinstance(text_or_path, str) and text_or_path.lstrip(
        "\ufeff \r\n\t"
    ).startswith(("{", "[")):
        text = text_or_path.lstrip("\ufeff")
    else:
        text = Path(text_or_path).read_text(encoding="utf-8-sig")
    return ai_dict_to_score(json.loads(text))
