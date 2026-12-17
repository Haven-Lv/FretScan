"""Run TabForge locally. Codex reviews the score between extract and export."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET
import zipfile


SKILL = Path(__file__).resolve().parents[1]


def project(explicit):
    config = SKILL / "project.local.txt"
    local = config.read_text(encoding="utf-8-sig").strip() if config.exists() else None
    for candidate in (
        explicit,
        os.getenv("TABFORGE_HOME"),
        local,
        SKILL.parents[1],
        Path.cwd(),
    ):
        if not candidate:
            continue
        root = Path(candidate).expanduser().resolve()
        if (root / "tabforge" / "__main__.py").is_file():
            return root
        if candidate == explicit:
            break
    raise SystemExit("找不到 TabForge，请用 --project 指定项目根目录")


def verify(path, score):
    with zipfile.ZipFile(path) as archive:
        if archive.testzip() is not None:
            raise ValueError("GP 压缩包校验失败")
        root = ET.fromstring(archive.read("Content/score.gpif"))
    bars = root.findall("./MasterBars/MasterBar")
    tracks = root.findall("./Tracks/Track")
    notes = root.findall("./Notes/Note")
    if not bars or not notes or len(tracks) != 1 + len(score.get("extra_tracks", [])):
        raise ValueError("导出音轨或音符异常")
    if [b.findtext("Time") for b in bars] != [
        b.get("meter", "4/4") for b in score["bars"]
    ]:
        raise ValueError("导出的小节数量或拍号与精修稿不一致")
    print(f"GP 回读通过，{len(tracks)} 轨，{len(bars)} 小节，{len(notes)} 个音符")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project")
    actions = parser.add_subparsers(dest="action", required=True)
    extract = actions.add_parser("extract")
    extract.add_argument("inputs", nargs="+", type=Path)
    extract.add_argument("--work", required=True, type=Path)
    check = actions.add_parser("check")
    check.add_argument("draft", type=Path)
    export = actions.add_parser("export")
    export.add_argument("draft", type=Path)
    export.add_argument("output", type=Path)
    args = parser.parse_args()
    root = project(args.project)
    python = (
        root / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    )

    def run(*cmd):
        subprocess.run(
            [
                str(python) if python.is_file() else sys.executable,
                "-m",
                "tabforge",
                *cmd,
            ],
            cwd=root,
            check=True,
            env={**os.environ, "PYTHONUTF8": "1"},
        )

    if args.action == "extract":
        inputs = [p.resolve(strict=True) for p in args.inputs]
        work = args.work.resolve()
        work.mkdir(parents=True, exist_ok=False)
        raw = work / "raw.tab.json"
        run("extract", *inputs, "-o", raw, "--pages-dir", work / "pages")
        shutil.copyfile(raw, work / "review.tab.json")
        print(work)
        return
    draft = args.draft.resolve(strict=True)
    run("build", draft, "--check", "--strict")
    if args.action == "check":
        return
    output = args.output.resolve()
    if output.suffix.lower() != ".gp" or output.exists():
        raise SystemExit("请指定一个尚不存在的 .gp 输出路径")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temp:
        gp = Path(temp) / "score.gp"
        run("build", draft, "--strict", "-o", gp)
        verify(gp, json.loads(draft.read_text(encoding="utf-8-sig")))
        with gp.open("rb") as src, output.open("xb") as dst:
            shutil.copyfileobj(src, dst)
    print(output)


if __name__ == "__main__":
    main()
