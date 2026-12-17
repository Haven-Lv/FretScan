"""OpenAI 兼容视觉接口。外部注入的 Client 由调用者关闭。"""

import base64
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from threading import Event
from time import monotonic
from contextlib import nullcontext
import json
import re
from statistics import mean

import cv2
import httpx

from ..log_store import log_event
from ..config import VlmSettings
from ..models.chords import (
    infer_chord_name_from_diagram,
    normalize_chord_name,
    resolve_score_pop_chords,
)
from ..models.score import (
    Bar,
    BarWarning,
    Beat,
    ChordDiagram,
    DurationValue,
    NoteTechnique,
    ScoreDocument,
    SourceBox,
    TabNote,
    Track,
)
from . import raster_pipeline
from .pdf_vector import (
    PageRecognitionResult,
    apply_technique,
    detect_style,
    parse_metadata_from_lines,
)
from .preprocess import PageInput, crop_source_box, encode_png_bytes


class RecognitionCancelled(Exception):
    pass


def check_cancelled(event):
    if event and event.is_set():
        raise RecognitionCancelled("已中断识别")


def _run_slices(items, worker, completed, client, cancel_event):
    """只保留一批在途请求，按完成顺序通知，按输入顺序返回。"""
    results = [None] * len(items)
    if not items:
        return results

    def timed(item):
        check_cancelled(cancel_event)
        start = monotonic()
        try:
            value = worker(item)
        except RecognitionCancelled:
            raise
        except Exception as exc:
            value = exc
        return value, monotonic() - start

    workers = 1 if client is not None else 3
    pool = ThreadPoolExecutor(max_workers=workers)
    pending = {}
    submitted = done = 0
    try:
        while done < len(items):
            check_cancelled(cancel_event)
            while submitted < len(items) and len(pending) < workers:
                check_cancelled(cancel_event)
                pending[pool.submit(timed, items[submitted])] = submitted
                submitted += 1
            ready, _ = wait(pending, timeout=0.1, return_when=FIRST_COMPLETED)
            for future in ready:
                check_cancelled(cancel_event)
                index = pending.pop(future)
                value, elapsed = future.result()
                results[index] = value
                done += 1
                completed(items[index], done, value, elapsed)
                check_cancelled(cancel_event)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return results


def _request(settings, endpoint, payload, client, transport):
    headers = (
        {"Authorization": "Bearer " + settings.api_key} if settings.api_key else {}
    )
    url = settings.base_url.rstrip("/") + "/" + endpoint
    context = (
        nullcontext(client) if client is not None else httpx.Client(transport=transport)
    )
    with context as session:
        response = session.request(
            "GET" if payload is None else "POST",
            url,
            headers=headers,
            json=payload,
            timeout=settings.timeout_sec,
        )
        response.raise_for_status()
        return response.json()


def _chat(settings, content, client, transport, limit=None, *, probe=False):
    data = _request(
        settings,
        "chat/completions",
        {
            "model": settings.model,
            "messages": [{"role": "user", "content": content}],
            "max_tokens": 256 if probe else max(limit or settings.max_tokens, 4096),
        },
        client,
        transport,
    )
    try:
        choice = data["choices"][0]
        message = choice["message"]
        if not isinstance(message, dict):
            raise TypeError
    except (TypeError, KeyError, IndexError) as exc:
        raise ValueError("模型响应缺少有效的 choices/message") from exc

    def as_text(value):
        if isinstance(value, list):
            value = "".join(
                p["text"]
                for p in value
                if isinstance(p, dict) and isinstance(p.get("text"), str)
            )
        return value.strip() if isinstance(value, str) else ""

    text = as_text(message.get("content"))
    reasoning = as_text(message.get("reasoning_content"))
    if text and choice.get("finish_reason") == "length" and not probe:
        # 返回的部分 JSON 仍可能可解析，保留原有解析策略。
        log_event(f"{settings.model} 输出达到上限（finish_reason=length）", "WARNING")
    if text or (probe and reasoning):
        return text or reasoning
    reason = choice.get("finish_reason")
    if reason == "length":
        raise ValueError(
            "视觉模型在思考阶段耗尽了输出长度上限（finish_reason=length），建议换用更直接的视觉模型或减小单次识别范围"
        )
    if reasoning:
        decoder = json.JSONDecoder()
        for match in re.finditer(r"[{]", reasoning):
            try:
                obj, end = decoder.raw_decode(reasoning, match.start())
            except ValueError:
                continue
            if isinstance(obj, dict) and any(
                k in obj for k in ("bars", "measures", "beats", "bar", "小节")
            ):
                return reasoning[match.start() : end]
    detail = "思考内容无完整乐谱 JSON" if reasoning else "未返回思考内容"
    raise ValueError(f"视觉模型正文为空，{detail}（finish_reason={reason}）")


def _failure_reason(exc, settings):
    if isinstance(exc, httpx.TimeoutException):
        return f"{type(exc).__name__} 超时（配置 {settings.timeout_sec:g} 秒）"
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code} {exc.response.reason_phrase}"
    reason = str(exc).splitlines()[0] if str(exc).strip() else type(exc).__name__
    if settings.api_key:
        reason = reason.replace(settings.api_key, "***")
    return reason[:160]


def test_vlm_connection(
    settings: VlmSettings,
    *,
    client: httpx.Client | None = None,
    transport: httpx.BaseTransport | None = None,
) -> dict:
    models = []
    try:
        data = _request(settings, "models", None, client, transport)
        items = (
            data if isinstance(data, list) else data.get("data", data.get("models", []))
        )
        for item in items:
            if not isinstance(item, (str, dict)):
                continue
            name = item if isinstance(item, str) else item.get("id") or item.get("name")
            if isinstance(name, str) and name.strip():
                models.append(name)
        if models and (not settings.model or settings.model in models):
            return dict(ok=True, message="连接成功，已获取模型列表", models=models)
    except (httpx.HTTPError, ValueError, TypeError, AttributeError):
        pass
    try:
        _chat(settings, "Reply OK", client, transport, probe=True)
        return dict(ok=True, message="模型响应正常", models=models)
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if status in (401, 403):
            message = "API Key 无效或权限不足"
        elif status == 404 or "model" in exc.response.text.lower() and status == 400:
            message = "模型不存在或接口地址有误，请检查模型名和 /v1 路径"
        else:
            message = f"模型请求失败（HTTP {status}）"
    except httpx.TimeoutException:
        message = "连接超时，请检查服务或增大超时时间"
    except (httpx.HTTPError, httpx.InvalidURL, ValueError):
        message = "无法连接或响应格式错误，请检查接口地址及本地 Ollama 等服务是否已启动"
    return dict(ok=False, message=message, models=models)


test_vlm_connection.__test__ = False

_PROMPT = """你是吉他谱校对员。按系统、小节、拍的顺序识别图片，只输出严格 JSON。
识别标题 title、歌手 artist、速度 tempo、变调夹 capo、拍号 time_signature、选调 key_signature。
tab_style 可为 numeric 数字六线谱、pop_strum 国内弹唱谱（×、扫弦、和弦图、歌词）或 mixed。
结构示例：
{"metadata":{"title":"","artist":"","tempo":76,"capo":2,"time_signature":"4/4","tab_style":"mixed"},
"bars":[{"source_slice":{"x":0,"y":0,"w":1,"h":1},"beats":[{"duration":{"base":8,"dots":0},
"notes":[{"string":1,"fret":"x","technique":"h"}],"strum":"none","chord":"C",
"frets":[null,3,2,0,1,0],"lyric":"你","is_rest":false,"confidence":0.9}]}]}
框使用页面比例。最上方为1弦，最下方为6弦。品位0至24，拨弦×保留"x"。
扫弦方向 up/down/none。时值 base 为全音符分母，dots 为附点数。技巧 h p s b ~ P.M.。
和弦图 frets 按6到1弦，禁弹为null。歌词逐字对拍。省略看不清的字段，勿照抄示例。"""


_ROW_PROMPT = """只识别本行六线谱，按从左到右顺序输出紧凑 JSON，省略空字段，勿解释。
{"bars":[{"beats":[{"duration":8,"notes":[[5,"x"],[3,0]],"chord":"C","lyric":"风"},{"duration":4,"strum":"down"}]}]}
duration为时值分母，notes为[弦号,品位]列表，最上1弦，拨弦×用"x"，扫弦up/down，休止rest为true。
和弦变化时写chord，图示frets按6至1弦，禁弹null。歌词逐字对拍，忽略简谱。勿照抄示例。"""


_READING = """
只有指法图没有字母名时也要读取黑点与 x/o，按6弦到1弦给出 frets（x 为 null，o 为 0）并推断 chord。
识别连音、击弦、勾弦和滑音，notes 可写 [弦,品,"h"]、[弦,品,"p"]、[弦,品,"s"]。
波浪琶音用 arpeggio_down 或 arpeggio_up。叠排歌词只取第一行主歌逐字对拍，禁止混拼。
观察下方连杠分组判断每小节拍号（如两组3连八分音符为 6/8 拍）并在 metadata 中写明 time_signature。
S、H、P 等技巧标记不可当作歌名或歌手。"""
_PROMPT += _READING
_ROW_PROMPT += _READING


def _vision(image, settings, style, client, transport, local=False, *, row=None):
    h, w = image.shape[:2]
    scale = min(1.0, 2048 / max(w, h))
    if scale < 1:
        image = cv2.resize(
            image,
            (max(1, round(w * scale)), max(1, round(h * scale))),
            interpolation=cv2.INTER_AREA,
        )
    url = "data:image/png;base64," + base64.b64encode(encode_png_bytes(image)).decode()
    prompt = _PROMPT + "指定谱型：" + style
    if row is not None:
        prompt = _ROW_PROMPT + "指定谱型：" + style
        if row == 0:
            prompt += "页眉信息另放顶层metadata，字段title,artist,tempo,capo,time_signature,key_signature。"
    if local:
        prompt += "只复核中心的一个小节，忽略边缘相邻小节。必须给出每拍时值和置信度。"
    text = _chat(
        settings,
        [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": url}},
        ],
        client,
        transport,
    )
    decoder = json.JSONDecoder()
    for match in re.finditer(r"[\[{]", text):
        try:
            data, _ = decoder.raw_decode(text, match.start())
        except ValueError:
            continue
        if isinstance(data, list) and data and isinstance(data[0], dict):
            return {"bars": data}
        if isinstance(data, dict) and any(
            k in data for k in ("bars", "measures", "beats", "bar", "小节", "metadata")
        ):
            return data
    raise ValueError("视觉模型未返回可解析的乐谱 JSON")


def _get(obj, *keys, default=None):
    return next((obj[k] for k in keys if obj.get(k) is not None), default)


def _int(value):
    if isinstance(value, bool) or not re.fullmatch(r"-?\d{1,5}", str(value).strip()):
        raise ValueError("需要整数")
    return int(value)


def _note(raw):
    if isinstance(raw, list) and len(raw) in (2, 3):
        raw = {
            "string": raw[0],
            "fret": raw[1],
            "technique": raw[2] if len(raw) == 3 else [],
        }
    string = _int(_get(raw, "string", "string_no", "string_number", "s", "弦"))
    value = _get(raw, "fret", "position", "f", "品")
    pluck = (
        str(value).strip().lower() in ("x", "×")
        or raw.get("source_symbol") == "pluck_x"
    )
    fret = 0 if pluck else _int(value)
    if not 1 <= string <= 6 or not 0 <= fret <= 24:
        raise ValueError("弦号或品位越界")
    tech = _get(raw, "technique", "techniques", default=[])
    technique = (
        NoteTechnique.model_validate(tech)
        if isinstance(tech, dict)
        else NoteTechnique()
    )
    for symbol in tech if isinstance(tech, list) else str(tech).split():
        apply_technique(technique, str(symbol))
    return TabNote(
        string=string,
        fret=fret,
        source_symbol="pluck_x" if pluck else "number",
        technique=technique,
        confidence=_confidence(raw, 1.0),
    )


def _confidence(raw, default):
    value = float(_get(raw, "confidence", "conf", default=default))
    if not 0 <= value <= 1:
        raise ValueError("置信度越界")
    return value


def _beat(raw, strict):
    duration = _get(raw, "duration", "length", "时值", default=raw)
    if not isinstance(duration, dict):
        duration = {"base": str(duration).removeprefix("1/")}
    base = _get(duration, "base", "denominator", default=None if strict else 8)
    beat = Beat(
        duration=DurationValue(base=_int(base), dots=_int(duration.get("dots", 0))),
        confidence=_confidence(raw, 0 if strict else 0.75),
        lyric=str(_get(raw, "lyric", "lyrics", "歌词", default="")),
        is_rest=_get(raw, "is_rest", "rest", default=False),
    )
    direction = str(
        _get(raw, "strum", "direction", "strum_direction", default="none")
    ).lower()
    direction = {"↑": "up", "↓": "down", "上": "up", "下": "down", "": "none"}.get(
        direction, direction
    )
    if direction not in ("none", "up", "down", "arpeggio_down", "arpeggio_up"):
        raise ValueError("无效扫弦方向")
    beat.strum = direction
    chord = _get(raw, "chord", "chord_name", "和弦")
    diagram = _get(raw, "chord_diagram", "diagram", default={})
    if isinstance(chord, dict):
        diagram = chord
        chord = diagram.get("name")
    chord = chord or diagram.get("name")
    frets = _get(raw, "frets", "chord_frets", default=diagram.get("frets"))
    if isinstance(frets, list) and len(frets) == 6:
        values = [
            None if str(f).lower() in ("x", "×", "none", "-1") else _int(f)
            for f in frets
        ]
        if all(v is None or 0 <= v <= 24 for v in values):
            chord = (
                chord
                or infer_chord_name_from_diagram(values)
                or "Chord" + "".join("x" if f is None else str(f) for f in values)
            )
            beat.chord_diagram = ChordDiagram(
                name=normalize_chord_name(str(chord)) or str(chord),
                frets=values,
                source="diagram",
            )
    if chord:
        beat.chord = normalize_chord_name(str(chord)) or str(chord)
    notes = _get(
        raw, "notes", "tones", "音符", default=[raw] if "string" in raw else []
    )
    if isinstance(notes, dict):
        notes = (
            [notes]
            if "string" in notes
            else [dict(string=k, fret=v) for k, v in notes.items()]
        )
    for note in notes:
        try:
            beat.notes.append(_note(note))
        except (ValueError, TypeError, AttributeError):
            if strict:
                raise
            beat.confidence = min(0.3, beat.confidence)
    if beat.is_rest and (beat.notes or beat.strum != "none"):
        raise ValueError("休止符包含音符")
    if not (
        beat.is_rest
        or beat.notes
        or beat.strum != "none"
        or (beat.chord and not strict)
    ):
        raise ValueError("空拍")
    return beat


def _bars(data):
    rows = _get(data, "bars", "measures", "小节", default=[data.get("bar", data)])
    if not isinstance(rows, list):
        raise ValueError("小节列表格式错误")
    return rows


def _signature(value):
    if isinstance(value, dict):
        value = [value.get("numerator"), value.get("denominator")]
    if isinstance(value, list) and len(value) == 2:
        value = f"{value[0]}/{value[1]}"
    return parse_metadata_from_lines([str(value)]).get("time_signature")


def recognize_page_with_vlm(
    page_input: PageInput,
    settings: VlmSettings,
    tab_style: str = "auto",
    *,
    client: httpx.Client | None = None,
    transport: httpx.BaseTransport | None = None,
    on_progress=None,
    cancel_event: Event | None = None,
) -> PageRecognitionResult:
    check_cancelled(cancel_event)
    gray = page_input.gray_clean
    ink, systems = raster_pipeline._detect_systems(gray)
    total = max(1, len(systems))
    if systems:
        box = raster_pipeline._box_mapper(page_input)

    def read_row(index):
        if not systems:
            data = _vision(page_input.image_bgr, settings, tab_style, client, transport)
            part = _parse_page(data, page_input, tab_style)
            if not any(bar.beats for bar in part.bars):
                raise ValueError("空白识别结果")
            return part
        ys, left, right, g = systems[index]
        above, below = raster_pipeline._system_bounds(
            systems, index, len(gray), ink=ink
        )
        x0 = max(0, left - round(2.5 * g))
        x1 = min(gray.shape[1], right + round(1.5 * g))
        for other_ys, other_l, other_r, _ in systems:
            if (other_ys, other_l, other_r) == (ys, left, right):
                continue
            overlap = min(ys[-1], other_ys[-1]) - max(ys[0], other_ys[0])
            if overlap <= 0.3 * min(ys[-1] - ys[0], other_ys[-1] - other_ys[0]):
                continue
            if other_r <= left:
                x0 = max(x0, (other_r + left) // 2)
            elif other_l >= right:
                x1 = min(x1, (right + other_l) // 2)
        region = box(x0, 0 if index == 0 and ys[0] > 4.2 * g else above, x1, below)
        image = crop_source_box(page_input.image_bgr, region)
        check_cancelled(cancel_event)
        data = _vision(image, settings, tab_style, client, transport, row=index)
        part = _parse_page(data, page_input, tab_style)
        if not any(bar.beats for bar in part.bars):
            raise ValueError("空白识别结果")
        cuts = raster_pipeline._detect_barlines(ink, ys, left, right, g)
        count = len(part.bars)
        if len(cuts) != count + 1:
            cuts = [left + (right - left) * i / count for i in range(count + 1)]
        for i, bar in enumerate(part.bars):
            slice_below = raster_pipeline._slice_bottom(
                ink, ys[-1], below, g, cuts[i], cuts[i + 1]
            )
            bar.source_slice = box(cuts[i], above, cuts[i + 1], slice_below)
            bar.system_index = index
        return part

    def completed(index, done, part, elapsed):
        failed = isinstance(part, Exception)
        detail = (
            _failure_reason(part, settings) if failed else f"识出 {len(part.bars)} 小节"
        )
        log_event(
            f"{settings.model} 第 {page_input.page_index+1} 页第 {index+1} 行 "
            f"耗时 {elapsed:.2f} 秒，{detail}",
            "WARNING" if failed else "INFO",
        )
        if on_progress:
            suffix = "（3 路并发）" if client is None and total > 1 else ""
            on_progress(done, total, f"视觉模型识别第 {done}/{total} 行{suffix}")

    parts = _run_slices(range(total), read_row, completed, client, cancel_event)
    if total == 1:
        result = parts[0]
        if isinstance(result, Exception):
            raise result
    else:
        result = PageRecognitionResult()
        for index, part in enumerate(parts):
            check_cancelled(cancel_event)
            if isinstance(part, Exception):
                result.warnings.append(
                    BarWarning(
                        code="VLM_ROW_FAILED",
                        message=f"第 {page_input.page_index + 1} 页第 {index + 1} 行视觉识别失败（{_failure_reason(part, settings)}），已跳过该行",
                    )
                )
                continue
            for key, value in part.metadata_patch.items():
                result.metadata_patch.setdefault(key, value)
            if result.capo is None:
                result.capo = part.capo
            result.time_signature = result.time_signature or part.time_signature
            for name, diagram in part.chords.items():
                result.chords.setdefault(name, diagram)
            for bar in part.bars:
                bar.index = len(result.bars)
                if (
                    not part.time_signature
                    and result.time_signature
                    and (bar.time_numerator, bar.time_denominator) == (4, 4)
                ):
                    bar.time_numerator, bar.time_denominator = result.time_signature
                result.bars.append(bar)
        if not result.bars:
            raise ValueError(result.warnings[0].message.removesuffix("，已跳过该行"))
        result.detected_style = detect_style(result.bars, tab_style)

    for bar in result.bars:
        if bar.actual_quarter_beats() != bar.expected_quarter_beats():
            bar.warnings.append(
                BarWarning(code="BEAT_MISMATCH", message="视觉识别拍数不符")
            )
    # 合并后统一解析，使跨行延续的和弦对拨弦和扫弦同时生效。
    score = resolve_score_pop_chords(
        ScoreDocument(
            tracks=[Track(bars=result.bars, capo=result.capo or 0)],
            chords=result.chords,
        )
    )
    result.chords = score.chords
    result.bars = score.tracks[0].bars
    return result


def _parse_page(data, page_input, tab_style):
    meta = data.copy()
    if isinstance(data.get("metadata"), dict):
        meta.update(data["metadata"])
    result = PageRecognitionResult()
    for key, aliases in {
        "title": ["song", "标题"],
        "artist": ["singer", "author", "歌手"],
        "key_signature": ["key", "选调"],
        "original_key": ["原调"],
    }.items():
        if value := _get(meta, key, *aliases):
            result.metadata_patch[key] = str(value)
    for key, aliases in {"tempo": ["bpm", "速度"], "capo": ["变调夹"]}.items():
        value = _get(meta, key, *aliases)
        if value is not None:
            parsed = parse_metadata_from_lines(
                [f"{'BPM' if key=='tempo' else 'Capo'} {value}"]
            )
            if key == "capo":
                result.capo = parsed.get(key)
            elif key in parsed:
                result.metadata_patch[key] = parsed[key]
    result.time_signature = _signature(
        _get(meta, "time_signature", "timeSignature", "meter", "拍号")
    )
    for row in _bars(data):
        if not isinstance(row, dict):
            continue
        num, den = (
            _signature(row.get("time_signature")) or result.time_signature or (4, 4)
        )
        bar = Bar(index=len(result.bars), time_numerator=num, time_denominator=den)
        box = _get(row, "source_slice", "bbox")
        if isinstance(box, dict):
            try:
                rect = SourceBox.model_validate({**box, "page": page_input.page_index})
                if rect.w > 0 and rect.h > 0:
                    bar.source_slice = rect
            except ValueError:
                pass
        raw_beats = _get(row, "beats", "events", "拍", default=[])
        invalid = False
        for raw in raw_beats if isinstance(raw_beats, list) else []:
            try:
                beat = _beat(raw, False)
            except (TypeError, ValueError, AttributeError):
                invalid = True
                continue
            bar.beats.append(beat)
            if beat.chord_diagram:
                result.chords.setdefault(beat.chord, beat.chord_diagram)
        if invalid or not bar.beats or any(b.confidence < 0.5 for b in bar.beats):
            bar.warnings.append(
                BarWarning(code="LOW_CONFIDENCE", message="视觉识别有缺失或低置信度拍")
            )
        result.bars.append(bar)
    style = _get(meta, "tab_style", "style", "type")
    if tab_style == "auto" and style in ("numeric", "pop_strum", "mixed"):
        tab_style = style
    result.detected_style = detect_style(result.bars, tab_style)
    return result


_FLAGS = {"BEAT_MISMATCH", "LOW_CONFIDENCE", "MUTED_STRING_PLUCK", "UNKNOWN_CHORD"}


def _quality(bar):
    return mean(
        [
            min([beat.confidence] + [n.confidence for n in beat.notes])
            for beat in bar.beats
        ]
        or [0.0]
    )


def _improved(old, new):
    target = old.expected_quarter_beats()
    before = abs(old.actual_quarter_beats() - target)
    after = abs(new.actual_quarter_beats() - target)
    return after < before or (after == before and _quality(new) > _quality(old))


def review_flagged_bars_with_vlm(
    page_inputs: list[PageInput],
    score: ScoreDocument,
    settings: VlmSettings,
    tab_style: str = "auto",
    max_bars: int = 6,
    *,
    client: httpx.Client | None = None,
    transport: httpx.BaseTransport | None = None,
    on_progress=None,
    cancel_event: Event | None = None,
) -> tuple[ScoreDocument, int]:
    check_cancelled(cancel_event)
    pages = {p.page_index: p for p in page_inputs}
    updated = score.model_copy(deep=True)
    selected = []
    for ti, track in enumerate(score.tracks):
        for bi, bar in enumerate(track.bars):
            check_cancelled(cancel_event)
            if len(selected) >= max_bars:
                break
            box = bar.source_slice
            if (
                box
                and box.page in pages
                and any(w.code in _FLAGS for w in bar.warnings)
            ):
                selected.append((ti, bi))

    def review(item):
        ti, bi = item
        track = score.tracks[ti]
        box = track.bars[bi].source_slice
        image = crop_source_box(pages[box.page].image_bgr, box, 0.03, 0.025)
        check_cancelled(cancel_event)
        rows = _bars(_vision(image, settings, tab_style, client, transport, True))
        raw = _get(rows[0], "beats", "events", "拍") if len(rows) == 1 else None
        if not isinstance(raw, list) or not raw:
            raise ValueError("未返回单个有效小节")
        beats = [_beat(item, True) for item in raw]
        if any(n.string > track.string_count for b in beats for n in b.notes):
            raise ValueError("弦号超出范围")
        return beats

    timings = {}

    def completed(item, done, value, elapsed):
        prefix = f"{settings.model} 复核第 {item[1]+1} 小节耗时 {elapsed:.2f} 秒"
        timings[item] = prefix
        if isinstance(value, Exception):
            log_event(
                f"{prefix}，{_failure_reason(value, settings)}，保留原小节", "WARNING"
            )
        if on_progress:
            on_progress(
                done,
                len(selected),
                f"视觉模型复核异常小节 {done}/{len(selected)}（第 {item[1]+1} 小节）",
            )

    candidates = _run_slices(selected, review, completed, client, cancel_event)
    accepted = 0
    for (ti, bi), beats in zip(selected, candidates):
        check_cancelled(cancel_event)
        if isinstance(beats, Exception):
            continue
        prefix = timings[ti, bi]
        track = updated.tracks[ti]
        bar = track.bars[bi]
        # 在副本中按原曲上下文解析，拒绝候选时不污染原和弦库。
        trial = updated.model_copy(deep=True)
        candidate = trial.tracks[ti].bars[bi]
        candidate.beats = beats
        candidate.warnings = [
            w for w in bar.warnings if w.code not in _FLAGS and not w.beat_id
        ]
        resolve_score_pop_chords(trial)
        if not _improved(bar, candidate):
            log_event(f"{prefix}，保留原小节")
            continue
        if candidate.actual_quarter_beats() != candidate.expected_quarter_beats():
            candidate.warnings.append(
                BarWarning(code="BEAT_MISMATCH", message="复核后拍数仍不符")
            )
        if _quality(candidate) < 0.5:
            candidate.warnings.append(
                BarWarning(code="LOW_CONFIDENCE", message="复核后置信度仍偏低")
            )
        candidate.warnings.append(
            BarWarning(
                code="VLM_REVIEWED",
                severity="info",
                message="已采用视觉模型复核结果",
            )
        )
        track.bars[bi] = candidate
        for beat in beats:
            if beat.chord_diagram:
                updated.chords[beat.chord] = beat.chord_diagram
        accepted += 1
        log_event(f"{prefix}，采纳")
    check_cancelled(cancel_event)
    return updated, accepted
