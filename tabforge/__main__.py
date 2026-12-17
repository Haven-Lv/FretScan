"""python -m tabforge 启动本地服务或批量转换乐谱。"""

import argparse
from pathlib import Path
from threading import Timer
import webbrowser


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
    bars = score.tracks[0].bars
    lyrics = sum(len(b.lyric) for bar in bars for b in bar.beats)
    print(
        f"{len(bars)} 小节，{len(score.chords)} 个和弦，歌词 {lyrics} 字，待核对 {len(review_issues(score))} 条 → {args.output}"
    )


def _build(args):
    from .api.app import EXPORTERS
    from .models.ai_format import load_score_from_json, review_issues

    score = load_score_from_json(args.input)
    issues = review_issues(score)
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
    if args.strict and issues:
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
        prog="tabforge", description="TabForge 吉他谱识别与校对"
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    commands = parser.add_subparsers(dest="command")
    convert = commands.add_parser("convert", help="按输入顺序合并转换")
    extract = commands.add_parser("extract", help="提取 AI 精修 JSON")
    for cmd in (convert, extract):
        cmd.add_argument("files", nargs="+", type=Path)
        cmd.add_argument("-o", "--output", type=Path, required=True)
        cmd.add_argument(
            "--style", choices=["auto", "numeric", "pop_strum", "mixed"], default="auto"
        )
        cmd.add_argument("--dpi", type=int, default=220)
    extract.add_argument("--pages-dir", type=Path)
    build = commands.add_parser("build", help="校验并编译谱面 JSON")
    build.add_argument("input", type=Path)
    build.add_argument(
        "-o", "--output", type=Path, help="成品路径、已有目录或文件名前缀"
    )
    group = build.add_mutually_exclusive_group()
    group.add_argument("--formats", help="逗号分隔，例如 gp,gp5,musicxml")
    group.add_argument("--all", action="store_true")
    build.add_argument("--check", action="store_true")
    build.add_argument("--strict", action="store_true")
    args = parser.parse_args()
    if args.command == "build":
        try:
            _build(args)
        except Exception as exc:
            parser.error(f"编译失败：{exc}")
        return
    if args.command in ("convert", "extract"):
        from .api.app import EXPORTERS, EXTENSIONS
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
            result = recognize_documents(args.files, tab_style=args.style, dpi=args.dpi)
            if not result.summary["bar_count"]:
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

    import uvicorn
    from .api.app import app

    if not args.no_browser:
        host = f"[{args.host}]" if ":" in args.host else args.host
        timer = Timer(1.0, webbrowser.open, args=(f"http://{host}:{args.port}",))
        timer.daemon = True
        timer.start()
    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
