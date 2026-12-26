"""python -m fretscan 本地识谱和曲谱转换。"""

import argparse
from pathlib import Path


def _extract(result, args):
    from .models.ai_format import score_to_ai_json, review_issues
    from .recognition.preprocess import encode_png_bytes

    score = result.score
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(score_to_ai_json(score), encoding="utf-8")
    if args.pages_dir:
        args.pages_dir.mkdir(parents=True, exist_ok=True)
        for i, page in enumerate(result.pages, 1):
            (args.pages_dir / f"page_{i}.png").write_bytes(
                encode_png_bytes(page.image_bgr)
            )
    if getattr(args, "systems_dir", None):
        args.systems_dir.mkdir(parents=True, exist_ok=True)
        boxes: dict[tuple[int, int], list[float]] = {}
        for bar in score.tracks[0].bars:
            if not bar.source_slice or not bar.source_page or not bar.source_row:
                continue
            s = bar.source_slice
            key = (bar.source_page, bar.source_row)
            if key not in boxes:
                boxes[key] = [s.x, s.y, s.x + s.w, s.y + s.h]
            else:
                b = boxes[key]
                b[0] = min(b[0], s.x)
                b[1] = min(b[1], s.y)
                b[2] = max(b[2], s.x + s.w)
                b[3] = max(b[3], s.y + s.h)
        for (page_no, row_no), (x0, y0, x1, y1) in sorted(boxes.items()):
            if not 1 <= page_no <= len(result.pages):
                continue
            img = result.pages[page_no - 1].image_bgr
            h, w = img.shape[:2]
            pad_x, pad_y = int(0.025 * w), max(int(0.01 * h), int(0.08 * (y1 - y0) * h))
            crop = img[
                max(0, int(y0 * h) - pad_y) : min(h, int(y1 * h) + pad_y),
                max(0, int(x0 * w) - pad_x) : min(w, int(x1 * w) + pad_x),
            ]
            if crop.size:
                (args.systems_dir / f"p{page_no}_r{row_no}.png").write_bytes(
                    encode_png_bytes(crop)
                )
    bars = score.tracks[0].bars
    lyrics = sum(len(b.lyric) for bar in bars for b in bar.beats)
    print(
        f"{len(bars)} 小节，{len(score.chords)} 个和弦，歌词 {lyrics} 字，待核对 {len(review_issues(score))} 条 → {args.output}"
    )


def _build(args):
    from .formats import EXPORTERS
    from .models.ai_format import load_score_from_json, review_issues

    score = load_score_from_json(args.input)
    issues = review_issues(score)
    managed = bool(
        score.recognition.get("review_required")
        or (
            score.recognition.get("pages")
            and args.input.with_name("raw.tab.json").is_file()
        )
    )
    if args.strict or args.report_json or managed:
        import json
        from .review import assess, baseline, required

        data = json.loads(args.input.read_text(encoding="utf-8-sig"))
        evidence = assess(data, baseline(args.input, data))
        from .assurance import compare_route, validate, progress
        from .exporters.audit import simulate

        plan = data.get("expect", {})
        validate(plan, len(data.get("bars", [])))
        evidence["expect"] = plan
        evidence["approximations"] = plan.get("approximations", [])
        evidence["delivery"] = "not_exported"
        try:
            evidence["simulation"] = (
                simulate(score.tracks[0].bars) if score.tracks else []
            )
            route = compare_route(plan.get("playback"), evidence["simulation"])
            if route["status"] == "mismatch":
                issues.append(
                    dict(
                        code="ROUTE_MISMATCH",
                        bar=route["from_bar"],
                        message=f"第 {route['visit']} 次经过该处，应到 {route['expected']}，实际 {route['actual']}",
                    )
                )
            evidence["route"] = route
        except ValueError as exc:
            evidence["route"] = {"status": "invalid"}
            issues.append(dict(code="INVALID_ROUTE", bar=None, message=str(exc)))
        missing = required(evidence)
        if missing:
            issues.append(dict(code="PAGE_REVIEW", bar=None, message=missing))
        if args.report_json:
            for row in evidence["pages"]:
                row.pop("receipt", None)
            if not score.tracks or not score.tracks[0].bars:
                issues.append(
                    dict(bar=None, code="NO_BARS", message="没有可编译的小节")
                )
            evidence.update(
                issues=issues,
                structural_check="blocked" if issues else "passed",
                visual_check="not_verified_by_program",
                audition="not_performed",
                initial_issues=len(data.get("review_issues", [])),
                sources=score.recognition.get("sources", {}),
            )
            evidence["progress"] = progress(data, evidence)
            print(json.dumps(evidence, ensure_ascii=False))
            return
    bars = [b for t in score.tracks for b in t.bars]
    if not bars:
        raise ValueError("没有可编译的小节")
    mismatch = sum(i["code"] == "BEAT_MISMATCH" for i in issues)
    print(
        f"{len(bars)} 小节，拍数不符 {mismatch} 处，{len(score.chords)} 个和弦，待核对 {len(issues)} 条"
    )
    for issue in issues:
        location = f"第 {issue['bar']} 小节" if issue["bar"] else "全谱"
        print(f"{location} {issue['code']} {issue['message']}")
    if (
        args.strict or managed or any(i["code"] == "STRING_COLLISION" for i in issues)
    ) and issues:
        raise SystemExit(1)
    if args.check and not args.output:
        return

    base = args.input.with_name(args.input.stem.removesuffix(".tab"))
    target = args.output or base
    directory = target.is_dir()
    suffix = target.suffix.lower().lstrip(".")
    if (
        args.formats is None
        and not args.all
        and not directory
        and suffix in EXPORTERS
        and args.output
    ):
        outputs = {suffix: target}
    else:
        formats = list(EXPORTERS) if args.all else ["gp"]
        if args.formats is not None:
            formats = [f.strip().lower() for f in args.formats.split(",")]
        if any(f not in EXPORTERS for f in formats):
            raise ValueError("仅支持 gp、gp5 和 musicxml")
        prefix = target.with_suffix("") if args.output else base
        if directory:
            prefix = target / base.name
        outputs = {f: prefix.parent / f"{prefix.name}.{f}" for f in formats}
    for fmt, path in outputs.items():
        content = EXPORTERS[fmt](score)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        print(f"{path} ({len(content)} 字节)")


def main():
    parser = argparse.ArgumentParser(
        prog="fretscan", description="FretScan 吉他谱识别与校对"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    convert = commands.add_parser("convert", help="按输入顺序合并转换")
    extract = commands.add_parser("extract", help="提取 AI 精修 JSON")
    for cmd in (convert, extract):
        cmd.add_argument("files", nargs="+", type=Path)
        cmd.add_argument("-o", "--output", type=Path, required=True)
        cmd.add_argument(
            "--style", choices=["auto", "numeric", "pop_strum", "mixed"], default="auto"
        )
        cmd.add_argument("--dpi", type=int, default=220)
    extract.add_argument("--strings", type=int, choices=[4, 6])
    extract.add_argument(
        "--alternate", action="append", default=[], metavar="PAGE=IMAGE"
    )
    extract.add_argument("--pages-dir", type=Path)
    extract.add_argument("--systems-dir", type=Path)
    build = commands.add_parser("build", help="校验并编译谱面 JSON")
    build.add_argument("input", type=Path)
    build.add_argument(
        "-o", "--output", type=Path, help="成品路径、已有目录或文件名前缀"
    )
    group = build.add_mutually_exclusive_group()
    group.add_argument("--formats", help="逗号分隔，例如 gp,gp5,musicxml")
    group.add_argument("--all", action="store_true")
    build.add_argument("--check", action="store_true")
    build.add_argument("--report-json", action="store_true")
    build.add_argument("--strict", action="store_true")
    gp = commands.add_parser("annotate")
    gp.add_argument("input", type=Path)
    gp.add_argument("-o", "--output", type=Path)
    gp.add_argument(
        "--mode", choices=["original", "chord", "practice"], default="original"
    )
    gp.add_argument("--track", type=int, default=1)
    gp.add_argument("--edits", type=Path)
    args = parser.parse_args()
    if args.command == "annotate":
        import json
        from .exporters.native import rewrite, read_gp
        from .exporters.audit import audit

        try:
            if args.output:
                edits = (
                    json.loads(args.edits.read_text(encoding="utf-8-sig"))
                    if args.edits
                    else None
                )
                result = rewrite(args.input, args.output, args.track, args.mode, edits)
            else:
                result = audit(read_gp(args.input))
            print(json.dumps(result, ensure_ascii=False))
        except Exception as e:
            parser.error(f"GP 处理失败：{e}")
        return
    if args.command == "build":
        try:
            _build(args)
        except Exception as exc:
            parser.error(f"编译失败：{exc}")
        return
    if args.command in ("convert", "extract"):
        from .formats import EXPORTERS, EXTENSIONS
        from .recognition import recognize_documents

        fmt = args.output.suffix.lower().lstrip(".")
        if args.command == "convert" and fmt not in EXPORTERS:
            parser.error("输出文件须为 .gp、.gp5 或 .musicxml")
        if args.dpi <= 0:
            parser.error("DPI 必须大于零")
        for path in args.files:
            if not path.is_file() or path.suffix.lower() not in EXTENSIONS:
                parser.error(f"文件不存在或格式不支持：{path}")
        try:
            alternates = {
                int(k): Path(v)
                for k, v in (
                    spec.split("=", 1) for spec in getattr(args, "alternate", [])
                )
            }
            result = recognize_documents(
                args.files,
                tab_style=args.style,
                dpi=args.dpi,
                preferred_strings=getattr(args, "strings", None),
                alternatives=alternates,
            )
            if not result.summary["bar_count"] and args.command != "extract":
                parser.error("未识别到小节，请检查输入文件")
            if args.command == "extract":
                _extract(result, args)
                return
            data = EXPORTERS[fmt](result.score)
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_bytes(data)
        except Exception as exc:
            parser.error(f"转换失败，请检查输入文件和输出路径：{exc}")
        print(f"已导出 {result.summary['bar_count']} 小节至 {args.output}")
        return


if __name__ == "__main__":
    main()
