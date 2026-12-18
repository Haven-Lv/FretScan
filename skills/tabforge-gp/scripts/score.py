"""Run TabForge locally. Codex reviews the score between extract and export."""

import argparse
import hashlib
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
        SKILL,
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


def environment(root):
    """Bootstrap only the bundled engine. Leave external project environments alone."""
    env_dir = root / ".venv"
    python = env_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if root != SKILL:
        return str(python) if python.is_file() else sys.executable

    requirements = root / "requirements.txt"
    if not requirements.is_file():
        raise SystemExit("缺少 requirements.txt，请重新解压完整的 Skill ZIP")
    stamp = env_dir / ".tabforge-ready"
    fingerprint = hashlib.sha256(requirements.read_bytes()).hexdigest()
    if (
        python.is_file()
        and (env_dir / "pyvenv.cfg").is_file()
        and stamp.is_file()
        and stamp.read_text().strip() == fingerprint
    ):
        return str(python)

    # An interrupted install leaves no success marker. Retry without clearing user files.
    print("正在初始化 TabForge 独立环境，首次安装需要联网…", flush=True)
    stamp.unlink(missing_ok=True)
    if not python.is_file() or not (env_dir / "pyvenv.cfg").exists():
        subprocess.run([sys.executable, "-I", "-m", "venv", str(env_dir)], check=True)
    env = {**os.environ, "PYTHONUTF8": "1"}
    for key in ("PYTHONPATH", "PYTHONHOME", "PIP_TARGET", "PIP_PREFIX", "PIP_USER"):
        env.pop(key, None)
    subprocess.run(
        [
            str(python),
            "-I",
            "-m",
            "pip",
            "--disable-pip-version-check",
            "--require-virtualenv",
            "install",
            "--prefer-binary",
            "--no-input",
            "-r",
            str(requirements),
        ],
        check=True,
        env=env,
        cwd=root,
    )
    subprocess.run(
        [
            str(python),
            "-I",
            "-c",
            "import cv2, guitarpro, pymupdf, rapidocr_onnxruntime, fastapi, scipy, httpx",
        ],
        check=True,
        env=env,
        cwd=root,
    )
    stamp.write_text(fingerprint, encoding="ascii")
    return str(python)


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
    actions.add_parser("setup", help="预装独立环境并检查引擎")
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
    if sys.version_info < (3, 11):
        raise SystemExit("需要 Python 3.11 或更高版本")
    python = environment(root)
    env = {**os.environ, "PYTHONUTF8": "1"}
    if root == SKILL:
        env.pop("PYTHONPATH", None)
        env.pop("PYTHONHOME", None)
        env.pop("PYTHONSAFEPATH", None)
        env["PYTHONNOUSERSITE"] = "1"

    def run(*cmd):
        subprocess.run(
            [
                python,
                "-m",
                "tabforge",
                *cmd,
            ],
            cwd=root,
            check=True,
            env=env,
        )

    if args.action == "setup":
        subprocess.run(
            [
                python,
                "-c",
                "from tabforge.api.app import EXPORTERS; from tabforge.recognition.raster_pipeline import _get_ocr; "
                "assert 'gp' in EXPORTERS and _get_ocr() is not None, 'OCR initialization failed'",
            ],
            cwd=root,
            env=env,
            check=True,
        )
        print(f"TabForge 就绪，使用 {python}")
        return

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
