"""按上传顺序识别并拼接为一首曲子。"""

from collections import Counter
from dataclasses import dataclass
from pathlib import Path
import re
from threading import Event
from time import monotonic

import httpx

from ..log_store import log_event
from ..config import VlmSettings
from ..exporters.validator import resolve_score as _resolve
from ..models.score import BarWarning, ScoreDocument, ScoreMetadata, Track
from .pdf_vector import extract_vector_pdf_page, _quantize, detect_style
from .preprocess import PageInput, load_inputs
from .raster_pipeline import recognize_raster_page, _fit_duration
from .vlm_client import (
    RecognitionCancelled,
    check_cancelled,
    _failure_reason,
    recognize_page_with_vlm,
    review_flagged_bars_with_vlm,
)


@dataclass
class RecognitionOutput:
    score: ScoreDocument
    pages: list[PageInput]
    summary: dict


def _initial_meter(results):
    explicit = next((r.time_signature for r in results if r.time_signature), None)
    if explicit:
        return explicit
    votes = Counter(v for r in results for v in getattr(r, "meter_votes", ()))
    if votes:
        meter, count = votes.most_common(1)[0]
        bars = sum(len(r.bars) for r in results)
        # 零星的特殊分组、弱起或不完整小节不足以改变整曲拍号。
        if count >= 3 and count * 3 >= bars and count * 3 >= sum(votes.values()) * 2:
            return meter
    return (4, 4)


def _inherit_meter(bar, meter, rhythm):
    if (bar.time_numerator, bar.time_denominator) == meter:
        return
    bar.time_numerator, bar.time_denominator = meter
    if rhythm:
        _fit_duration(bar, *rhythm)
    elif bar.source_slice and bar.beats and all(b.bbox for b in bar.beats):
        xs = [b.bbox.x + b.bbox.w / 2 for b in bar.beats]
        end = bar.source_slice.x + bar.source_slice.w
        if end > xs[-1]:
            _quantize(bar, xs, end, [], [], 0, 1)


def recognize_documents(
    files: list[Path | tuple[str, bytes]],
    *,
    tab_style: str = "auto",
    vlm_settings: VlmSettings | None = None,
    dpi: int = 220,
    vlm_client: httpx.Client | None = None,
    vlm_transport: httpx.BaseTransport | None = None,
    on_progress=None,
    cancel_event: Event | None = None,
) -> RecognitionOutput:
    started = monotonic()
    percent = 0

    def report(stage, label, current, total, progress):
        nonlocal percent
        check_cancelled(cancel_event)
        # 整页模型失败后回退 CPU 时，进度不能倒退。
        percent = max(percent, int(progress))
        line = log_event(label)
        if on_progress:
            on_progress(
                dict(
                    stage=stage,
                    stage_label=label,
                    current=current,
                    total=total,
                    percent=percent,
                    log=line,
                )
            )
        check_cancelled(cancel_event)

    mode = vlm_settings.mode if vlm_settings and vlm_settings.enabled else "local"
    report("load", f"开始识谱，模式 {mode}，载入与预处理", 0, len(files), 0)
    pages = []
    for i, file in enumerate(files, 1):
        check_cancelled(cancel_event)
        for page in load_inputs([file], dpi=dpi):
            check_cancelled(cancel_event)
            page.page_index = len(pages)
            pages.append(page)
        report(
            "load",
            f"已载入 {i}/{len(files)} 个文件，共 {len(pages)} 页",
            i,
            len(files),
            8 * i / len(files),
        )
    options = dict(
        tab_style=tab_style,
        client=vlm_client,
        transport=vlm_transport,
        cancel_event=cancel_event,
    )
    span = 42 if mode == "hybrid" else 84
    score = ScoreDocument(page_count=len(pages))
    metadata = {}
    capo = None
    results = []
    engines = set()
    styles = set()
    for i, page in enumerate(pages):
        check_cancelled(cancel_event)
        page_label = f"第 {i+1}/{len(pages)} 页"
        local = "矢量 PDF" if page.source_type == "pdf_vector" else "本地 CPU"
        engine = "视觉模型（按行最多 3 路并发）" if mode == "full" else local
        start = 8 + span * i / len(pages)
        report("recognize", f"{page_label}，{engine}", i, len(pages), start)

        def row_progress(done, total, label):
            report(
                "recognize",
                f"{page_label}，{label}",
                done,
                total,
                8 + span * (i + done / total) / len(pages),
            )

        result = None
        if mode == "full":
            try:
                result = recognize_page_with_vlm(
                    page, vlm_settings, on_progress=row_progress, **options
                )
                if not any(b.beats for b in result.bars):
                    raise ValueError("空白识别结果")
                engines.add("vlm_full")
            except RecognitionCancelled:
                raise
            except Exception as exc:
                check_cancelled(cancel_event)
                engine = local
                log_event(
                    f"{page_label} 视觉识别失败，回退 {local}，{_failure_reason(exc, vlm_settings)}",
                    "WARNING",
                )
                result = None
                score.warnings.append(
                    BarWarning(
                        code="VLM_FALLBACK",
                        message=f"第 {page.page_index+1} 页视觉识别失败（{_failure_reason(exc, vlm_settings)}），已回退本地引擎",
                    )
                )
        if result is None:
            if page.source_type == "pdf_vector":
                result = extract_vector_pdf_page(page, tab_style)
                engines.add("vector_pdf")
            else:
                result = recognize_raster_page(
                    page, tab_style, on_progress=row_progress, cancel_event=cancel_event
                )
                engines.add("cpu")
        rows = len({bar.system_index for bar in result.bars})
        report(
            "recognize",
            f"{page_label}，{engine} 识出 {rows} 行 {len(result.bars)} 小节",
            i + 1,
            len(pages),
            8 + span * (i + 1) / len(pages),
        )
        results.append(result)
        if result.bars and result.detected_style != "auto":
            styles.add(result.detected_style)
        for key, value in result.metadata_patch.items():
            if value not in ("", None):
                metadata.setdefault(key, value)
        if capo is None:
            capo = result.capo
        score.warnings.extend(result.warnings)
        for name, diagram in result.chords.items():
            if name not in score.chords or score.chords[name].source == "library":
                score.chords[name] = diagram

    bass = all(getattr(r, "string_count", 6) == 4 for r in results if r.bars) and any(
        r.bars for r in results
    )
    track = (
        Track(
            name="贝斯", instrument_program=33, string_count=4, tuning=[43, 38, 33, 28]
        )
        if bass
        else Track()
    )
    track.capo = capo or 0
    score.tracks = [track]
    meter = _initial_meter(results)
    system = -1
    for result in results:
        check_cancelled(cancel_event)
        previous = None
        meter = result.time_signature or meter
        for bar in result.bars:
            if previous != bar.system_index:
                system += 1
                previous = bar.system_index
            bar.system_index = system
            if result.time_signature is None and (
                bar.time_numerator,
                bar.time_denominator,
            ) == (4, 4):
                _inherit_meter(bar, meter, getattr(result, "rhythm", {}).get(bar.index))
            bar.index = len(track.bars)
            meter = (bar.time_numerator, bar.time_denominator)
            track.bars.append(bar)
    if tab_style == "auto":
        tab_style_detected = "mixed" if len(styles) > 1 else next(iter(styles), "auto")
    else:
        tab_style_detected = tab_style
    # 无标题的谱页只在文件名明确标注弹唱谱时推断曲名、歌手。
    if pages and (
        match := re.fullmatch(
            r"(.+?) +[-–—] +(.+?) +吉他弹唱谱", Path(pages[0].source_name).stem
        )
    ):
        metadata.setdefault("title", match[1])
        metadata.setdefault("artist", match[2])
    metadata["tab_style"] = tab_style_detected
    score.metadata = ScoreMetadata(**metadata)
    score.recognition_engine = "+".join(sorted(engines)) or "cpu"
    reviewed = 0
    if mode == "hybrid":
        score = _resolve(score, tab_style)
        report("review", "视觉模型复核异常小节（最多 3 路并发）", 0, 0, 50)

        def review_progress(done, total, label):
            report("review", label, done, total, 50 + 42 * done / total)

        score.recognition_engine += "+vlm_hybrid"
        try:
            score, reviewed = review_flagged_bars_with_vlm(
                pages, score, vlm_settings, on_progress=review_progress, **options
            )
        except RecognitionCancelled:
            raise
        except Exception as exc:
            log_event(f"复核失败，{_failure_reason(exc, vlm_settings)}", "WARNING")
            score.warnings.append(
                BarWarning(
                    code="VLM_REVIEW_FAILED", message="视觉复核失败，保留本地识别结果"
                )
            )
    report("validate", "汇总和弦与校验乐谱", 0, 1, 92)
    score = _resolve(score, tab_style)
    bars = score.tracks[0].bars
    if reviewed and tab_style == "auto":
        score.metadata.tab_style = detect_style(bars, "auto")
    warnings = score.warnings + [w for bar in bars for w in bar.warnings]
    report(
        "complete",
        f"识谱完成，共 {len(bars)} 小节，总耗时 {monotonic()-started:.2f} 秒",
        1,
        1,
        100,
    )
    return RecognitionOutput(
        score,
        pages,
        dict(
            page_count=len(pages),
            bar_count=len(bars),
            recognition_engine=score.recognition_engine,
            tab_style=score.metadata.tab_style,
            warning_count=sum(w.severity != "info" for w in warnings),
            vlm_reviewed_bars=reviewed,
        ),
    )
