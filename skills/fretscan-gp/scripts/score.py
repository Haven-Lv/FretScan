"""Run FretScan locally. Codex reviews the score between extract and export."""

import argparse
from contextlib import contextmanager
import hashlib
import itertools
import json
import os
from pathlib import Path
import re
import shutil
import stat
import time
import uuid
import subprocess
import sys
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET
import zipfile


SKILL = Path(__file__).resolve().parents[1]


def project(explicit):
    root = Path(explicit).expanduser().resolve() if explicit else SKILL
    for candidate in (root, root / "skills/fretscan-gp"):
        if (candidate / "fretscan/__main__.py").is_file():
            return candidate
    raise SystemExit("找不到识谱引擎，请检查 --project 或重新安装完整 Skill")


@contextmanager
def setup_lock():
    """Use OS locks so a crashed installer cannot leave a stale lock."""
    HOME.mkdir(parents=True, exist_ok=True)
    with (HOME / "setup.lock").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt

            deadline = time.monotonic() + 900
            lock.seek(0)
            while True:
                try:
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.25)
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def environment(root):
    requirements = root / "requirements.txt"
    fingerprint = hashlib.sha256(
        requirements.read_text(encoding="utf8").encode()
    ).hexdigest()
    env_dir = HOME / "venv"
    python = env_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    stamp = HOME / "runtime.json"
    probe = (
        "import sys; assert sys.version_info >= (3,11) and sys.prefix != sys.base_prefix; "
        "import cv2, guitarpro, pymupdf, rapidocr_onnxruntime, pydantic, numpy, PIL; "
        "print(sys.version.split()[0])"
    )

    def health():
        if not python.is_file() or not (env_dir / "pyvenv.cfg").is_file():
            return None
        try:
            result = subprocess.run(
                [str(python), "-I", "-c", probe],
                capture_output=True,
                text=True,
                timeout=60,
            )
            return result.stdout.strip() if result.returncode == 0 else None
        except (OSError, subprocess.TimeoutExpired):
            return None

    with setup_lock():
        try:
            state = json.loads(stamp.read_text(encoding="utf8"))
        except (OSError, ValueError):
            state = {}
        version = health()
        if version and state == {"python": version, "requirements": fingerprint}:
            return str(python)
        print("正在初始化 FretScan 用户环境…", flush=True)
        stamp.unlink(missing_ok=True)
        env = dict(os.environ, PYTHONUTF8="1")
        for key in ("PYTHONPATH", "PYTHONHOME", "PIP_TARGET", "PIP_PREFIX", "PIP_USER"):
            env.pop(key, None)
        if not version:
            if env_dir.exists() and any(env_dir.iterdir()):
                if env_dir.is_symlink() or not (
                    (env_dir / "pyvenv.cfg").exists()
                    or (env_dir / ".fretscan-managed").is_file()
                ):
                    raise SystemExit(f"请检查非 FretScan 目录 {env_dir}")
                if (env_dir / ".fretscan-managed").is_file():
                    with TemporaryDirectory(dir=HOME) as tmp:
                        env_dir.rename(Path(tmp) / "broken")
                else:
                    env_dir.rename(HOME / f"venv-broken-{uuid.uuid4().hex}")
            env_dir.mkdir(exist_ok=True)
            (env_dir / ".fretscan-managed").touch()
            subprocess.run(
                [sys.executable, "-I", "-m", "venv", str(env_dir)], check=True, env=env
            )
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
        version = health()
        if not version:
            raise SystemExit("共享环境导入检查失败，请检查 Python 版本和依赖后重试")
        tmp = stamp.with_suffix(".tmp")
        tmp.write_text(
            json.dumps({"python": version, "requirements": fingerprint}),
            encoding="utf8",
        )
        tmp.replace(stamp)
        return str(python)


HOME = Path.home() / ".fretscan"
JOB = ".fretscan-job.json"
EXPORT_DIR = "FretScan导出"


def safe_name(value):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", value.strip())[:90].rstrip(" .")
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?", name):
        name = "_" + name
    return name or "未命名吉他谱"


def retention():
    HOME.mkdir(parents=True, exist_ok=True)
    config = HOME / "config.json"
    if not config.exists():
        try:
            with config.open("x", encoding="utf-8") as f:
                json.dump({"retention_days": 7}, f)
        except FileExistsError:
            pass
    try:
        days = json.loads(config.read_text(encoding="utf-8-sig"))["retention_days"]
        if type(days) is int and days >= 0:
            return days
    except (OSError, KeyError, TypeError, ValueError):
        pass
    print("未能读取 retention_days，本次跳过清理", file=sys.stderr)
    return 0


def linked(path):
    return path.is_symlink() or bool(
        getattr(path.lstat(), "st_file_attributes", 0)
        & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def cleanup(days):
    # Only expire managed jobs, never explicit --work folders or unfamiliar files.
    temp = HOME / "temp"
    if not days or not temp.is_dir() or linked(temp):
        return
    cutoff = int(time.time()) - days * 86400
    for job in temp.iterdir():
        try:
            if (
                not re.fullmatch(r"\d{8}_\d{6}_.+_[0-9a-f]{12}", job.name)
                or linked(job)
                or not job.is_dir()
            ):
                continue
            marker = job / JOB
            if not marker.is_file() or linked(marker):
                continue
            info = json.loads(marker.read_text(encoding="utf-8"))
            if not isinstance(info, dict) or info.get("managed") != job.name:
                continue
            entries = list(job.iterdir())
            if any(
                linked(f)
                or f.name not in {JOB, "raw.tab.json", "review.tab.json", "pages"}
                or (f.is_dir() if f.name != "pages" else not f.is_dir())
                for f in entries
            ):
                continue
            pages = job / "pages"
            files = list(pages.iterdir()) if pages.is_dir() else []
            if any(
                linked(f)
                or not f.is_file()
                or not re.fullmatch(r"page_\d+\.png", f.name)
                for f in files
            ):
                continue
            if any(f.stat().st_mtime >= cutoff for f in [job, *entries, *files]):
                continue
            for file in files:
                file.unlink()
            if pages.is_dir():
                pages.rmdir()
            for file in (job / "raw.tab.json", job / "review.tab.json", marker):
                file.unlink(missing_ok=True)
            job.rmdir()
        except (OSError, ValueError):
            continue


def new_work(inputs, custom):
    first = inputs[0]
    name = safe_name(first.stem if len(inputs) == 1 else first.parent.name)
    if custom:
        work = custom.resolve()
    else:
        cleanup(retention())
        work = (
            HOME
            / "temp"
            / (
                time.strftime("%Y%m%d_%H%M%S_")
                + name[:40]
                + "_"
                + uuid.uuid4().hex[:12]
            )
        )
    work.mkdir(parents=True, exist_ok=False)
    info = {
        "source": str(first),
        "fallback": name,
        "managed": None if custom else work.name,
    }
    (work / JOB).write_text(json.dumps(info, ensure_ascii=False), encoding="utf-8")
    return work


def default_output(draft, score):
    marker = draft.parent / JOB
    folder = draft.parent
    fallback = draft.stem.removesuffix(".tab")
    if marker.is_file() and draft.name in {"review.tab.json", "raw.tab.json"}:
        info = json.loads(marker.read_text(encoding="utf-8"))
        folder = Path(info["source"]).parent
        fallback = info["fallback"]
    title = (score.get("metadata", {}).get("title") or "").strip()
    if title in {"", "未命名吉他谱", "未命名"}:
        title = fallback
    return folder / EXPORT_DIR / (safe_name(title) + ".gp")


def publish(product, output, numbered):
    output.parent.mkdir(parents=True, exist_ok=True)
    for i in itertools.count(1):
        dest = (
            output
            if i == 1
            else output.with_name(f"{output.stem} ({i}){output.suffix}")
        )
        try:
            dst = dest.open("xb")
        except FileExistsError:
            if not numbered:
                raise SystemExit(f"文件已存在，未覆盖：{dest}")
            continue
        try:
            with dst, product.open("rb") as src:
                shutil.copyfileobj(src, dst)
        except BaseException:
            dest.unlink(missing_ok=True)
            raise
        return dest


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
    extract.add_argument(
        "--work", type=Path, help="自定义工作目录，默认存入 ~/.fretscan/temp"
    )
    check = actions.add_parser("check")
    check.add_argument("draft", type=Path)
    export = actions.add_parser("export")
    export.add_argument("draft", type=Path)
    export.add_argument(
        "output", nargs="?", type=Path, help="默认在原图旁的 FretScan导出 中生成 GP"
    )
    export.add_argument(
        "--format",
        choices=("gp", "gp5", "musicxml"),
        help="默认 gp，也可指定其他成品格式",
    )
    args = parser.parse_args()
    root = project(args.project)
    if sys.version_info < (3, 11):
        raise SystemExit("需要 Python 3.11 或更高版本")
    python = environment(root)
    env = {**os.environ, "PYTHONUTF8": "1"}
    env["FRETSCAN_DATA_DIR"] = str(HOME)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONSAFEPATH", None)
    env["PYTHONNOUSERSITE"] = "1"

    def run(*cmd):
        subprocess.run(
            [
                python,
                "-m",
                "fretscan",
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
                "from fretscan.formats import EXPORTERS; from fretscan.recognition.raster_pipeline import _get_ocr; "
                "assert 'gp' in EXPORTERS and _get_ocr() is not None, 'OCR initialization failed'",
            ],
            cwd=root,
            env=env,
            check=True,
        )
        print(f"FretScan 就绪，使用 {python}")
        return

    if args.action == "extract":
        inputs = [p.resolve(strict=True) for p in args.inputs]
        work = new_work(inputs, args.work)
        print(f"工作目录 {work}", flush=True)
        raw = work / "raw.tab.json"
        run("extract", *inputs, "-o", raw, "--pages-dir", work / "pages")
        shutil.copyfile(raw, work / "review.tab.json")
        print(work / "review.tab.json")
        return
    draft = args.draft.resolve(strict=True)
    marker = draft.parent / JOB
    if (
        marker.is_file()
        and not linked(marker)
        and draft.name in {"review.tab.json", "raw.tab.json"}
    ):
        marker.touch()
    run("build", draft, "--check", "--strict")
    if args.action == "check":
        return
    score = json.loads(draft.read_text(encoding="utf-8-sig"))
    fmt = args.format or (args.output.suffix[1:].lower() if args.output else "gp")
    output = (
        args.output.absolute()
        if args.output
        else default_output(draft, score).with_suffix("." + fmt)
    )
    if fmt not in {"gp", "gp5", "musicxml"} or output.suffix.lower() != "." + fmt:
        raise SystemExit("请使用匹配的 .gp、.gp5 或 .musicxml 输出路径")
    with TemporaryDirectory() as temp:
        product = Path(temp) / ("score." + fmt)
        run("build", draft, "--strict", "-o", product)
        if fmt == "gp":
            verify(product, score)
        elif fmt == "musicxml":
            ET.parse(product)
        elif not product.read_bytes().startswith(b"\x18FICHIER GUITAR PRO"):
            raise ValueError("GP5 文件头校验失败")
        print(publish(product, output, numbered=args.output is None))


if __name__ == "__main__":
    main()
