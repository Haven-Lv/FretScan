"""按输入顺序识别并拼接为一首曲子。"""

import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from time import monotonic

from ..exporters.validator import resolve_score as _resolve
from ..log_store import log_event
from ..models.chords import infer_chord_name_from_diagram
from ..models.score import ScoreDocument, ScoreMetadata, Track
from .cancel import check_cancelled
from .pdf_vector import _quantize, extract_vector_pdf_page
from .preprocess import PageInput, load_inputs
from .raster_pipeline import _fit_duration, recognize_raster_page


@dataclass
class RecognitionOutput:
    score: ScoreDocument
    pages: list[PageInput]
    summary: dict


def _meter_evidence(results):
    votes = Counter(v for r in results for v in getattr(r, "meter_votes", ()))
    if votes:
        meter, count = votes.most_common(1)[0]
        if (
            count >= 3
            and count * 3 >= sum(len(r.bars) for r in results)
            and count * 3 >= sum(votes.values()) * 2
        ):
            return meter
    return None


def _initial_meter(results):
    explicit = next((r.time_signature for r in results if r.time_signature), None)
    if explicit:
        return explicit
    return _meter_evidence(results) or (4, 4)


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


def _is_anon_chord(name: str | None) -> bool:
    return bool(name and re.fullmatch(r"Chord\d+", name))


def _shape_distance(a: list[int | None], b: list[int | None]) -> float:
    if len(a) != len(b):
        return float("inf")
    dist = 0.0
    for i, (fa, fb) in enumerate(zip(a, b)):
        if fa == fb:
            continue
        # 国内和弦图常省略低音弦禁弹叉，0 与 None 视为极近差异。
        if i <= 1 and {fa, fb} == {None, 0}:
            dist += 0.25
        else:
            dist += 1.0
    return dist


def _repairable(current, ref):
    # Only repair an interior missing open dot, never change a bass, fret,
    # barre, finger assignment, or explicitly supplied local fingering.
    if (
        current.source != "diagram"
        or current.base_fret != ref.base_fret
        or current.barres != ref.barres
        or current.fingers != ref.fingers
    ):
        return False
    diffs = [
        (i, a, b) for i, (a, b) in enumerate(zip(current.frets, ref.frets)) if a != b
    ]
    return len(current.frets) == len(ref.frets) and (
        not diffs
        or (
            len(diffs) == 1
            and 1 < diffs[0][0] < len(ref.frets) - 1
            and diffs[0][1:] == (None, 0)
        )
    )


def _consolidate_chords(score: ScoreDocument) -> None:
    """整曲跨小节聚类和弦图：多数投票修复水印噪点，合并匿名 ChordN。"""
    named_shapes: dict[str, Counter] = {}
    named_diagrams: dict[str, dict[tuple, object]] = {}
    for track in score.tracks:
        for bar in track.bars:
            for beat in bar.beats:
                if (
                    beat.chord
                    and not _is_anon_chord(beat.chord)
                    and beat.chord_diagram is not None
                ):
                    key = (
                        tuple(beat.chord_diagram.frets),
                        beat.chord_diagram.base_fret,
                    )
                    named_shapes.setdefault(beat.chord, Counter())[key] += 1
                    named_diagrams.setdefault(beat.chord, {})[key] = beat.chord_diagram

    consensus: dict[str, object] = {}
    for name, counts in named_shapes.items():
        # 频次优先，同频优先内弦无缺点的指法。
        best_key = max(
            counts,
            key=lambda k: (counts[k], -sum(f is None for f in k[0][2:])),
        )
        consensus[name] = named_diagrams[name][best_key].model_copy(
            update={"name": name}
        )

    anon_canonical: dict[tuple, tuple[str, object]] = {}
    for track in score.tracks:
        for bar in track.bars:
            for beat in bar.beats:
                if not beat.chord or beat.chord_diagram is None:
                    continue
                if not _is_anon_chord(beat.chord):
                    ref = consensus.get(beat.chord)
                    if ref is not None and _repairable(beat.chord_diagram, ref):
                        beat.chord_diagram = ref.model_copy(deep=True)
                    continue
                inferred = infer_chord_name_from_diagram(beat.chord_diagram.frets)
                if inferred:
                    beat.chord = inferred
                    beat.chord_diagram = (
                        consensus[inferred].model_copy(deep=True)
                        if inferred in consensus
                        and _repairable(beat.chord_diagram, consensus[inferred])
                        else beat.chord_diagram.model_copy(update={"name": inferred})
                    )
                    continue
                candidates = [
                    (_shape_distance(beat.chord_diagram.frets, d.frets), name, d)
                    for name, d in consensus.items()
                ]
                close = [
                    c
                    for c in candidates
                    if c[0] <= 1.0 and _repairable(beat.chord_diagram, c[2])
                ]
                if close:
                    close.sort(key=lambda c: c[0])
                    if len(close) == 1 or close[0][0] + 0.25 < close[1][0]:
                        _, matched_name, matched_diag = close[0]
                        beat.chord = matched_name
                        beat.chord_diagram = matched_diag.model_copy(deep=True)
                        continue
                shape_key = (
                    tuple(beat.chord_diagram.frets),
                    beat.chord_diagram.base_fret,
                    tuple(beat.chord_diagram.barres),
                    tuple(beat.chord_diagram.fingers),
                )
                if shape_key not in anon_canonical:
                    anon_name = f"Chord{len(anon_canonical) + 1}"
                    anon_canonical[shape_key] = (
                        anon_name,
                        beat.chord_diagram.model_copy(update={"name": anon_name}),
                    )
                canon_name, canon_diag = anon_canonical[shape_key]
                beat.chord = canon_name
                beat.chord_diagram = canon_diag.model_copy(deep=True)

    # 重建顶层和弦字典，清理已被合并掉的旧匿名和弦。
    rebuilt = {}
    for name, diagram in score.chords.items():
        if not _is_anon_chord(name):
            rebuilt[name] = consensus.get(name, diagram)
    for track in score.tracks:
        for bar in track.bars:
            for beat in bar.beats:
                if beat.chord and beat.chord_diagram:
                    rebuilt.setdefault(beat.chord, beat.chord_diagram)
    score.chords = rebuilt


def recognize_documents(
    files: list[Path | tuple[str, bytes]],
    *,
    tab_style: str = "auto",
    dpi: int = 220,
    preferred_strings: int | None = None,
    alternatives: dict[int, Path] | None = None,
    on_progress=None,
    cancel_event: Event | None = None,
) -> RecognitionOutput:
    started = monotonic()
    percent = 0

    def report(stage, label, current, total, progress):
        nonlocal percent
        check_cancelled(cancel_event)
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

    report("load", "开始本地识谱，载入与预处理", 0, len(files), 0)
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
    if alternatives and any(not 1 <= n <= len(pages) for n in alternatives):
        raise ValueError("备选页号超出输入范围")
    span = 84
    score = ScoreDocument(page_count=len(pages))
    metadata = {}
    capo = None
    results = []
    engines = set()
    styles = set()
    for i, page in enumerate(pages):
        check_cancelled(cancel_event)
        page_label = f"第 {i+1}/{len(pages)} 页"
        engine = "矢量 PDF" if page.source_type == "pdf_vector" else "本地 CPU"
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

        if page.source_type == "pdf_vector":
            result = extract_vector_pdf_page(page, tab_style)
            engines.add("vector_pdf")
        else:
            result = recognize_raster_page(
                page,
                tab_style,
                on_progress=row_progress,
                cancel_event=cancel_event,
                preferred_strings=preferred_strings,
            )
            engines.add("cpu")
        if page.source_type == "pdf_vector" and not result.bars:
            retry = recognize_raster_page(
                page,
                tab_style,
                cancel_event=cancel_event,
                preferred_strings=preferred_strings,
            )
            if retry.bars:
                result = retry
                result.detection = "raster-fallback"
                engines.add("cpu")
        if alternatives and i + 1 in alternatives:
            candidates = list(load_inputs([alternatives[i + 1]], dpi=dpi))
            if len(candidates) != 1:
                raise ValueError("备选页必须为单页")
            alt = candidates[0]
            alt.page_index = i
            alt_result = recognize_raster_page(
                alt,
                tab_style,
                cancel_event=cancel_event,
                preferred_strings=preferred_strings,
            )
            expected = result.expected_bars or alt_result.expected_bars

            def quality(r):
                useful = sum(bool(b.beats) for b in r.bars)
                return (
                    bool(useful),
                    int(not preferred_strings or r.string_count == preferred_strings),
                    -abs(len(r.bars) - expected) if expected else 0,
                    useful - len(r.bars),
                    useful,
                )

            if quality(alt_result) > quality(result):
                result = alt_result
                result.expected_bars = expected
                result.detection = "alternative"
                pages[i] = alt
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
    if preferred_strings:
        bass = preferred_strings == 4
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
    explicit = next((r.time_signature for r in results if r.time_signature), None)
    vote = _meter_evidence(results)
    report_pages = []
    for page, result in zip(pages, results):
        sc = result.string_count if result.bars else None
        report_pages.append(
            dict(
                strings=sc,
                detected=len(result.bars),
                layout=getattr(result, "layout", []),
                let_ring_from=getattr(result, "let_ring_from", None),
                expected=result.expected_bars,
                method=result.detection,
                uncertain=bool(
                    sc == 4
                    and (
                        any(len(d.frets) == 6 for d in result.chords.values())
                        or re.search(r"吉他|guitar", page.source_name, re.I)
                    )
                ),
            )
        )
    score.recognition = dict(
        pages=report_pages,
        meter_conflict=bool(explicit and vote and vote != explicit),
        sources={
            **{
                k: "header" if k in metadata else "default"
                for k in ("tempo", "key_signature")
            },
            "capo": "header" if capo is not None else "default",
            "meter": "header" if explicit else "rhythm" if vote else "default",
            "string_count": "manual" if preferred_strings else "geometry",
        },
    )
    system = -1
    for page_idx, result in enumerate(results):
        check_cancelled(cancel_event)
        previous = None
        meter = result.time_signature or meter
        for bar in result.bars:
            page_row = bar.system_index
            if previous != page_row:
                system += 1
                previous = page_row
            bar.source_page = page_idx + 1
            bar.source_row = page_row + 1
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
    if pages:
        title = metadata.get("title")
        stem = Path(pages[0].source_name).stem
        if title and stem and title != stem:
            score.recognition["title_candidates"] = {"header": title, "filename": stem}
    metadata["tab_style"] = tab_style_detected
    score.metadata = ScoreMetadata(**metadata)
    score.recognition_engine = "+".join(sorted(engines)) or "cpu"
    report("validate", "汇总和弦与校验乐谱", 0, 1, 92)
    from .marks import resolve_marks

    resolve_marks(score)
    _consolidate_chords(score)
    score = _resolve(score, tab_style)
    bars = score.tracks[0].bars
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
        ),
    )
