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
import struct
import time
import uuid
import subprocess
import sys
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET
import zipfile

for _stream in (sys.stdin, sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(
                encoding="utf-8",
                errors="strict" if _stream is sys.stdin else "replace",
            )
        except OSError:
            pass


SKILL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL))
from fretscan import assurance, review as review_tools  # noqa: E402

sys.path.pop(0)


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
            allowed_dirs = {"pages", "systems"}
            if any(
                linked(f)
                or f.name not in {JOB, "raw.tab.json", "review.tab.json", *allowed_dirs}
                or (f.is_dir() if f.name not in allowed_dirs else not f.is_dir())
                for f in entries
            ):
                continue
            pages = job / "pages"
            systems = job / "systems"
            page_files = list(pages.iterdir()) if pages.is_dir() else []
            system_files = list(systems.iterdir()) if systems.is_dir() else []
            if any(
                linked(f)
                or not f.is_file()
                or not re.fullmatch(r"page_\d+\.png", f.name)
                for f in page_files
            ) or any(
                linked(f)
                or not f.is_file()
                or not re.fullmatch(r"p\d+_r\d+\.png", f.name)
                for f in system_files
            ):
                continue
            files = [*page_files, *system_files]
            if any(f.stat().st_mtime >= cutoff for f in [job, *entries, *files]):
                continue
            for file in files:
                file.unlink()
            for folder in (pages, systems):
                if folder.is_dir():
                    folder.rmdir()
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
        "run_id": uuid.uuid4().hex,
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


def format_ai_json(data):
    text = json.dumps(data, ensure_ascii=False, indent=2)
    return re.sub(
        r'\{\n + "d": [^{}]*?\n +\}',
        lambda m: json.dumps(json.loads(m[0]), ensure_ascii=False),
        text,
    )


def parse_bar_range(spec, total):
    match = re.fullmatch(r"\s*(\d+)(?:\s*-\s*(\d+))?\s*", spec)
    if not match:
        raise SystemExit(f"无效的小节范围：{spec}（请使用如 1-15 或 5）")
    start = int(match[1])
    end = int(match[2] or match[1])
    if not (1 <= start <= end <= total):
        raise SystemExit(f"小节范围 {start}-{end} 超出当前总小节数 1-{total}")
    return start, end


def cmd_slice(draft, page, bars_spec, summary=False, offset=0, limit=6):
    data = json.loads(draft.read_text(encoding="utf-8-sig"))
    bars = data.get("bars", [])
    if page is None and not bars_spec:
        print(
            json.dumps(
                {
                    "total_bars": len(bars),
                    "metadata": data.get("metadata", {}),
                    "chords": data.get("chords", {}),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return
    info = review_tools.page_info(draft, data, page)
    if summary:
        row = info.get("review_page")
        if not row or offset < 0 or not 1 <= limit <= 50:
            raise SystemExit("摘要需要受管草稿、--page，offset >= 0，limit 为 1–50")
        compact = assurance.page_summary(row)
        compact.update(
            findings=row["findings"][offset : offset + limit],
            offset=offset,
            more=len(row["findings"]) > offset + limit,
        )
        print(json.dumps({"review_page": compact}, ensure_ascii=False))
        return
    if page is not None:
        picked = [(i, bar) for i, bar in enumerate(bars, 1) if bar.get("page") == page]
        if not picked and 1 <= page <= len(
            data.get("recognition", {}).get("pages", [])
        ):
            print(
                format_ai_json(
                    dict(
                        total_bars=len(bars),
                        page=page,
                        bars=[],
                        coverage=data["recognition"]["pages"][page - 1],
                        **info,
                    )
                )
            )
            return
        if not picked:
            raise SystemExit(f"未找到第 {page} 页对应的小节")
    else:
        start, end = parse_bar_range(bars_spec, len(bars))
        picked = [(i, bars[i - 1]) for i in range(start, end + 1)]
    selected_nos = [i for i, _ in picked]
    selected_set = set(selected_nos)
    out = {
        **info,
        "total_bars": len(bars),
        "selected_range": f"{selected_nos[0]}-{selected_nos[-1]}",
        "metadata": data.get("metadata", {}),
        "chords": data.get("chords", {}),
        "bars": [dict(bar, bar=i) for i, bar in picked],
    }
    if data.get("recognition"):
        rec = data["recognition"]
        out["recognition"] = {k: v for k, v in rec.items() if k != "pages"}
        out["recognition"]["pages"] = [
            dict(
                {k: v for k, v in row.items() if k not in ("layout", "evidence")},
                page=i,
            )
            for i, row in enumerate(rec.get("pages", []), 1)
            if i in {b.get("page") for _, b in picked}
        ]
        if bars_spec:
            full = review_tools.assess(data, review_tools.baseline(draft, data))
            out["findings"] = [
                x
                for pg in full["pages"]
                for x in pg["findings"]
                if x.get("bar") in selected_set
            ]
    issues = [
        item
        for item in data.get("review_issues", [])
        if item.get("bar") in selected_set
    ]
    if issues:
        out["snapshot_issues"] = issues
    print(format_ai_json(out))


def cmd_patch(draft, patch_source, python, root, env, preview=False):
    raw_patch = (
        sys.stdin.read()
        if patch_source == "-"
        else Path(patch_source).read_text(encoding="utf-8-sig")
    )
    try:
        patch = json.loads(raw_patch)
    except ValueError as exc:
        raise SystemExit(f"补丁 JSON 解析失败：{exc}")
    if not isinstance(patch, dict):
        raise SystemExit("补丁必须是 JSON 对象")

    data = json.loads(draft.read_text(encoding="utf-8-sig"))
    bars = list(data.get("bars", []))
    touched_bars = set()
    summary_parts = []
    if draft.name == "raw.tab.json":
        raise SystemExit("原始底稿只读，请对 review.tab.json 应用补丁")
    if set(patch) - {
        "metadata",
        "review",
        "chords",
        "replace_bars",
        "update_bars",
        "update_beats",
        "expect",
        "remap_reviewed",
        "confirm",
    }:
        raise SystemExit("未知补丁字段")
    original = review_tools.baseline(draft, data)
    protected = (
        *review_tools.FORM,
        "meter",
        "tempo",
        "section",
        "is_anacrusis",
        "page",
        "row",
    )
    losses = []

    def removed(no, old, new):
        fields = {k: old[k] for k in protected if k in old and k not in new}
        if fields:
            losses.append(dict(bar=no, removed=fields))

    if "expect" in patch:
        data["expect"] = patch["expect"]
        summary_parts.append("原图预期")
    partial = patch.get("update_beats", [])
    if not isinstance(partial, list):
        raise SystemExit("update_beats 须为列表")
    if partial:
        edits = patch.setdefault("update_bars", [])
        if not isinstance(edits, list):
            raise SystemExit("update_bars 须为列表")
        for item in partial:
            if (
                not isinstance(item, dict)
                or set(item) != {"bar", "beats"}
                or type(item["bar"]) is not int
                or not 1 <= item["bar"] <= len(bars)
                or not isinstance(item["beats"], list)
            ):
                raise SystemExit("update_beats 每项需要有效 bar 和 beats 数组")
            edits.append({**bars[item["bar"] - 1], **item})
    if "confirm" in patch:
        if len(patch) != 1:
            raise SystemExit("请先完成修改，再单独确认当前页")
        review_tools.confirm(draft, data, patch["confirm"])
        summary_parts.append(f"确认第 {patch['confirm']['page']} 页")

    if "metadata" in patch:
        if not isinstance(patch["metadata"], dict):
            raise SystemExit("patch.metadata 必须是对象")
        data.setdefault("metadata", {}).update(patch["metadata"])
        summary_parts.append("metadata")

    report = data.get("recognition", {})
    if report:
        for k in patch.get("metadata", {}):
            if k in report.setdefault("sources", {}):
                report["sources"][k] = "manual"
        if "review" in patch:
            report.setdefault("sources", {})
            review = patch["review"]
            if not isinstance(review, dict) or set(review) - {
                "meter_reviewed",
                "pages",
            }:
                raise SystemExit("review 仅支持 meter_reviewed 与 pages")
            if (
                "meter_reviewed" in review
                and type(review["meter_reviewed"]) is not bool
            ):
                raise SystemExit("meter_reviewed 必须是布尔值")
            if review.get("meter_reviewed") is True:
                report["meter_reviewed"] = True
                report["sources"]["meter"] = "manual"
            for k, fields in review.get("pages", {}).items():
                i = int(k)
                if not 1 <= i <= len(report["pages"]):
                    raise SystemExit("无效页号")
                for name, value in fields.items():
                    if name == "row_counts":
                        if (
                            not isinstance(value, list)
                            or not value
                            or not all(type(v) is int and v >= 0 for v in value)
                        ):
                            raise SystemExit("row_counts 须按行列出非负整数")
                    elif name == "expected":
                        if type(value) is not int or value < 1:
                            raise SystemExit("expected 须为正整数")
                    elif (
                        name not in ("non_music", "strings_reviewed")
                        or type(value) is not bool
                    ):
                        raise SystemExit("无效复核字段")
                    report["pages"][i - 1][name] = value
            summary_parts.append("分页与拍号复核")
    elif "review" in patch:
        raise SystemExit("草稿缺少 recognition 记录，无法复核")
    if "chords" in patch:
        if not isinstance(patch["chords"], dict):
            raise SystemExit("patch.chords 必须是对象")
        chords = data.setdefault("chords", {})
        for name, shape in patch["chords"].items():
            if shape is None:
                chords.pop(name, None)
            else:
                chords[name] = shape
        summary_parts.append("chords")

    replaced_ranges = []
    if "replace_bars" in patch:
        raw_spec = patch["replace_bars"]
        specs = raw_spec if isinstance(raw_spec, list) else [raw_spec]
        if not specs:
            raise SystemExit("replace_bars 不能为空")
        planned = []
        for spec in specs:
            if not isinstance(spec, dict) or not isinstance(spec.get("bars"), list):
                raise SystemExit("replace_bars 每项必须包含 bars 列表")
            new_bars = [dict(b) for b in spec["bars"]]
            if "page" in spec:
                page_no = int(spec["page"])
                idxs = [i for i, b in enumerate(bars, 1) if b.get("page") == page_no]
                if idxs:
                    start, end = idxs[0], idxs[-1]
                elif 1 <= page_no <= len(report.get("pages", [])):
                    start = next(
                        (
                            i
                            for i, b in enumerate(bars, 1)
                            if (b.get("page") or 0) > page_no
                        ),
                        len(bars) + 1,
                    )
                    end = start - 1
                else:
                    raise SystemExit(f"未找到第 {page_no} 页对应的小节")
                for b in new_bars:
                    b.setdefault("page", page_no)
            elif "from" in spec and "to" in spec:
                start, end = int(spec["from"]), int(spec["to"])
                if not (1 <= start <= end <= len(bars)):
                    raise SystemExit(
                        f"replace_bars 范围 {start}-{end} 超出当前 1-{len(bars)}"
                    )
            else:
                raise SystemExit("replace_bars 须提供 page 或 from/to")
            planned.append((start, end, new_bars))
        planned.sort(key=lambda item: item[0])
        for prev, curr in zip(planned, planned[1:]):
            if prev[1] >= curr[0]:
                raise SystemExit(
                    f"replace_bars 存在重叠范围：{prev[0]}-{prev[1]} 与 {curr[0]}-{curr[1]}"
                )
        length_changed = any(
            len(new_bars) != end - start + 1 for start, end, new_bars in planned
        )
        if "update_bars" in patch and length_changed:
            raise SystemExit(
                "replace_bars 改变了总小节数，请先单独提交 replace_bars 重排编号，再提交 update_bars"
            )
        if length_changed:
            if data.get("expect") and "expect" not in patch:
                raise SystemExit("拆并小节后须同时更新 expect 中的原图位置")
            if original and patch.get("remap_reviewed") is not True and not preview:
                raise SystemExit(
                    "拆并前请 --preview，核实重排后的页行、拍号及曲式边界，再显式提交 remap_reviewed=true"
                )
        delta = 0
        for start, end, new_bars in planned:
            for j in range(end - start + 1):
                removed(
                    start + j,
                    bars[start + delta - 1 + j],
                    new_bars[j] if j < len(new_bars) else {},
                )
            adj_start = start + delta
            adj_end = end + delta
            bars[adj_start - 1 : adj_end] = new_bars
            if new_bars:
                touched_bars.update(range(adj_start, adj_start + len(new_bars)))
                replaced_ranges.append((adj_start, adj_start + len(new_bars) - 1))
                summary_parts.append(
                    f"第 {adj_start}-{adj_start + len(new_bars) - 1} 小节"
                )
            else:
                summary_parts.append(f"删除原第 {start}-{end} 小节")
            delta += len(new_bars) - (end - start + 1)

    if "update_bars" in patch:
        items = patch["update_bars"]
        if not isinstance(items, list):
            raise SystemExit("update_bars 必须是列表")
        updated_nos = []
        for item in items:
            if not isinstance(item, dict) or "bar" not in item:
                raise SystemExit("update_bars 每项必须包含 1-based 的 bar 字段")
            bar_no = int(item["bar"])
            if not 1 <= bar_no <= len(bars):
                raise SystemExit(f"小节号 {bar_no} 超出当前范围 1-{len(bars)}")
            if any(lo <= bar_no <= hi for lo, hi in replaced_ranges):
                raise SystemExit(
                    f"第 {bar_no} 小节同时出现在 replace_bars 和 update_bars 中，请只保留其一"
                )
            if bar_no in updated_nos:
                raise SystemExit(f"重复修改第 {bar_no} 小节")
            old = bars[bar_no - 1]
            # A metadata-only correction must not erase all the other beats.
            updated = {**old, **item} if "beats" not in item else dict(item)
            for hint in ("page", "row"):
                if hint not in updated and hint in old:
                    updated[hint] = old[hint]
            removed(bar_no, old, updated)
            bars[bar_no - 1] = updated
            touched_bars.add(bar_no)
            updated_nos.append(bar_no)
        if updated_nos:
            summary_parts.append(
                "第 " + ",".join(str(n) for n in sorted(set(updated_nos))) + " 小节"
            )

    for idx, bar in enumerate(bars, 1):
        bar["bar"] = idx
    data["bars"] = bars
    if preview:
        print(
            json.dumps(
                dict(
                    would_remove=losses,
                    changes=review_tools.compare(
                        json.loads(draft.read_text(encoding="utf-8-sig"))["bars"], bars
                    ),
                ),
                ensure_ascii=False,
            )
        )
        return
    if losses:
        print(
            "整节替换将清除 " + json.dumps(losses, ensure_ascii=False), file=sys.stderr
        )
        if original and patch.get("remap_reviewed") is not True:
            raise SystemExit(
                "请用 update_beats 保留属性，或核对清除项后提交 remap_reviewed=true"
            )
    assurance.validate(data.get("expect", {}), len(bars))
    if original:
        results = review_tools.assess(data, original)
        pending = results["pending"]
        for n in pending:
            data.get("page_reviews", {}).pop(str(n), None)
        if pending:
            summary_parts.append(f"待对图确认页 {pending}")
    formatted = format_ai_json(data)

    # 先用引擎验证结构合法性并计算实时告警，通过解析后再原子落盘。
    with TemporaryDirectory() as temp:
        candidate = Path(temp) / "candidate.tab.json"
        candidate.write_text(formatted, encoding="utf-8")
        probe = (
            "import json, sys; "
            "from fretscan.models.ai_format import load_score_from_json, review_issues; "
            "s = load_score_from_json(sys.argv[1]); "
            "print(json.dumps({'bars': len(s.tracks[0].bars), 'issues': review_issues(s)}, ensure_ascii=False))"
        )
        res = subprocess.run(
            [python, "-c", probe, str(candidate)],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        if res.returncode != 0:
            err = (res.stderr or res.stdout).strip()
            raise SystemExit(f"补丁校验失败，未修改原稿：\n{err}")
        report = json.loads(res.stdout)

    tmp = draft.with_name(f".{draft.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp.write_text(formatted, encoding="utf-8")
        tmp.replace(draft)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise

    issues = report["issues"]
    local_issues = [
        i
        for i in issues
        if i["bar"] is None or (touched_bars and i["bar"] in touched_bars)
    ]
    what = "、".join(summary_parts) or "无改动"
    print(
        f"已更新 {what}（全谱共 {report['bars']} 小节）；"
        f"本次涉及告警 {len(local_issues)} 条，全谱剩余告警 {len(issues)} 条"
    )
    for issue in local_issues:
        loc = f"第 {issue['bar']} 小节" if issue["bar"] else "全谱"
        print(f"  {loc} {issue['code']} {issue['message']}")


def print_extract_index(work, raw):
    pages_dir = work / "pages"
    systems_dir = work / "systems"
    page_count = (
        sum(1 for f in pages_dir.iterdir() if re.fullmatch(r"page_\d+\.png", f.name))
        if pages_dir.is_dir()
        else 0
    )
    system_count = (
        sum(1 for f in systems_dir.iterdir() if re.fullmatch(r"p\d+_r\d+\.png", f.name))
        if systems_dir.is_dir()
        else 0
    )
    print(f"页图目录 {pages_dir}（共 {page_count} 页）")
    print(f"行图目录 {systems_dir}（共 {system_count} 行）")
    try:
        data = json.loads(raw.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return
    rec = data.get("recognition", {})
    for i, row in enumerate(rec.get("pages", []), 1):
        print(
            f"P{i} | {row['detected']} 小节 / 预计 {row['expected'] or '未知'} | {row['strings'] or '?'} 弦 | {row['method']}"
        )
    if rec:
        print(
            "参数及来源",
            " ".join(
                f"{k}={data['metadata'].get(k, data['bars'][0].get('meter') if data['bars'] else '?')}({v})"
                for k, v in rec["sources"].items()
            ),
        )
        for issue in data.get("review_issues", []):
            if not issue.get("bar"):
                print(issue["code"], issue["message"])
    issues_by_bar = {}
    for issue in data.get("review_issues", []):
        bar_no = issue.get("bar")
        if bar_no is not None:
            issues_by_bar[bar_no] = issues_by_bar.get(bar_no, 0) + 1
    rows = {}
    for idx, bar in enumerate(data.get("bars", []), 1):
        bar_no = bar.get("bar", idx)
        key = (bar.get("page"), bar.get("row"))
        rows.setdefault(key, []).append(bar_no)
    if not rows:
        return
    print("页行索引：")
    for (page, row), bar_nos in rows.items():
        if len(bar_nos) == 1:
            span = f"第 {bar_nos[0]} 小节"
        elif bar_nos == list(range(bar_nos[0], bar_nos[-1] + 1)):
            span = f"第 {bar_nos[0]}-{bar_nos[-1]} 小节"
        else:
            span = "第 " + ",".join(str(n) for n in bar_nos) + " 小节"
        issue_count = sum(issues_by_bar.get(n, 0) for n in bar_nos)
        if page is not None and row is not None:
            img_name = f"p{page}_r{row}.png"
            img_label = (
                f"systems/{img_name}"
                if (systems_dir / img_name).is_file()
                else f"pages/page_{page}.png"
            )
            layout = rec.get("pages", [{}] * page)[page - 1].get("layout", [])
            flags = next((r["flags"] for r in layout if r["row"] == row), [])
            print(
                f"  P{page} R{row} | {img_label} | {span} | 告警 {issue_count} 条",
                *flags,
            )
        else:
            print(f"  未定位 | {span} | 告警 {issue_count} 条")


def _norm_chord_label(name):
    text = (name or "").strip().replace("♯", "#").replace("♭", "b")
    text = re.sub(r"\s+", "", text)
    text = re.sub(
        r"(^|/)([#b])([A-Ga-g])", lambda m: f"{m[1]}{m[3].upper()}{m[2]}", text
    )
    if text:
        text = text[0].upper() + text[1:]
    return text.lower()


def verify(path, score):
    with zipfile.ZipFile(path) as archive:
        if archive.testzip() is not None:
            raise ValueError("GP 压缩包校验失败")
        raw_xml = archive.read("Content/score.gpif")
        root = ET.fromstring(raw_xml)
        part_cfg = archive.read("Content/PartConfiguration")
    master_bars = root.findall("./MasterBars/MasterBar")
    tracks = root.findall("./Tracks/Track")
    bars_map = {el.attrib.get("id"): el for el in root.findall("./Bars/Bar")}
    voices_map = {el.attrib.get("id"): el for el in root.findall("./Voices/Voice")}
    beats_map = {el.attrib.get("id"): el for el in root.findall("./Beats/Beat")}
    notes_map = {el.attrib.get("id"): el for el in root.findall("./Notes/Note")}
    rhythms_map = {el.attrib.get("id"): el for el in root.findall("./Rhythms/Rhythm")}
    expected_tracks = 1 + len(score.get("extra_tracks", []))
    if not master_bars or not notes_map or len(tracks) != expected_tracks:
        raise ValueError("导出音轨或音符异常")
    if [b.findtext("Time") for b in master_bars] != [
        b.get("meter", "4/4") for b in score["bars"]
    ]:
        raise ValueError("导出的小节数量或拍号与精修稿不一致")
    # 校验 PartConfiguration 视图与音轨数一致
    if len(part_cfg) < 10:
        raise ValueError("PartConfiguration 数据截断")
    view_count = struct.unpack_from(">I", part_cfg, 0)[0]
    first_view_tracks = struct.unpack_from(">I", part_cfg, 5)[0]
    if view_count != len(tracks) + 1 or first_view_tracks != len(tracks):
        raise ValueError("PartConfiguration 与音轨数量不一致")
    # 逐轨校验和弦集合必须为非负整数 ID，且两套集合与弦数一致
    track_diagrams = []
    for t_idx, track in enumerate(tracks):
        pitches = (
            track.findtext("./Staves/Staff/Properties/Property[@name='Tuning']/Pitches")
            or ""
        ).split()
        collections = {}
        for kind in ("DiagramCollection", "DiagramWorkingSet"):
            items = track.findall(
                f"./Staves/Staff/Properties/Property[@name='{kind}']/Items/Item"
            )
            mapping = {}
            for item in items:
                cid = item.attrib.get("id", "")
                if not re.fullmatch(r"\d+", cid):
                    raise ValueError(
                        f"第 {t_idx + 1} 轨 {kind} 存在非整数和弦 ID：{cid!r}"
                    )
                if cid in mapping:
                    raise ValueError(f"第 {t_idx + 1} 轨 {kind} 存在重复和弦 ID：{cid}")
                diag = item.find("Diagram")
                if diag is not None and pitches:
                    sc = diag.attrib.get("stringCount")
                    if sc != str(len(pitches)):
                        raise ValueError(
                            f"第 {t_idx + 1} 轨和弦 {item.attrib.get('name')} 弦数与音轨不符"
                        )
                mapping[cid] = item.attrib.get("name", "")
            collections[kind] = mapping
        if collections["DiagramCollection"] != collections["DiagramWorkingSet"]:
            raise ValueError(
                f"第 {t_idx + 1} 轨 DiagramCollection 与 DiagramWorkingSet 不一致"
            )
        track_diagrams.append(collections["DiagramCollection"])
    # 校验 MasterBar -> Bar -> Voice -> Beat -> Rhythm/Note/Chord 引用完整性与和弦名称还原
    resolved_chords = [[] for _ in tracks]
    for mb in master_bars:
        bar_ids = (mb.findtext("Bars") or "").split()
        if len(bar_ids) != len(tracks):
            raise ValueError("MasterBar 与音轨数量不匹配")
        for t_idx, bar_id in enumerate(bar_ids):
            bar_el = bars_map.get(bar_id)
            if bar_el is None:
                raise ValueError(f"缺失 Bar 引用：{bar_id}")
            for voice_id in (bar_el.findtext("Voices") or "").split():
                if voice_id == "-1":
                    continue
                voice_el = voices_map.get(voice_id)
                if voice_el is None:
                    raise ValueError(f"缺失 Voice 引用：{voice_id}")
                for beat_id in (voice_el.findtext("Beats") or "").split():
                    beat_el = beats_map.get(beat_id)
                    if beat_el is None:
                        raise ValueError(f"缺失 Beat 引用：{beat_id}")
                    rhythm_el = beat_el.find("Rhythm")
                    if (
                        rhythm_el is None
                        or rhythm_el.attrib.get("ref") not in rhythms_map
                    ):
                        raise ValueError(f"Beat {beat_id} 缺失有效 Rhythm 引用")
                    for note_id in (beat_el.findtext("Notes") or "").split():
                        if note_id not in notes_map:
                            raise ValueError(
                                f"Beat {beat_id} 缺失 Note 引用：{note_id}"
                            )
                    chord_el = beat_el.find("Chord")
                    if chord_el is not None:
                        cid = (chord_el.text or "").strip()
                        if not re.fullmatch(r"\d+", cid):
                            raise ValueError(
                                f"Beat {beat_id} 存在非整数和弦引用：{cid!r}"
                            )
                        if cid not in track_diagrams[t_idx]:
                            raise ValueError(
                                f"Beat {beat_id} 引用了不存在的和弦 ID：{cid}"
                            )
                        resolved_chords[t_idx].append(track_diagrams[t_idx][cid])
    # GP8 ignores plain XML text here even when the ID is valid XML.
    if len(re.findall(rb"<Chord>\s*<!\[CDATA\[\d+\]\]>\s*</Chord>", raw_xml)) != len(
        root.findall("./Beats/Beat/Chord")
    ):
        raise ValueError("GP8 和弦引用必须使用 CDATA")
    source_tracks = [score, *score.get("extra_tracks", [])]
    for t_idx, src_track in enumerate(source_tracks):
        src_chords = [
            b["chord"]
            for bar in src_track.get("bars", [])
            for b in bar.get("beats", [])
            if b.get("chord")
        ]
        gp_chords = resolved_chords[t_idx]
        if len(src_chords) != len(gp_chords):
            raise ValueError(
                f"第 {t_idx + 1} 轨导出和弦引用数（{len(gp_chords)}）与精修稿（{len(src_chords)}）不一致"
            )
        for src_name, gp_name in zip(src_chords, gp_chords):
            if _norm_chord_label(src_name) != _norm_chord_label(gp_name):
                raise ValueError(
                    f"第 {t_idx + 1} 轨导出和弦名称不匹配：原稿 {src_name}，导出 {gp_name}"
                )
    print(
        f"GP 回读通过，{len(tracks)} 轨，{len(master_bars)} 小节，{len(notes_map)} 个音符"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project")
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("setup", help="预装独立环境并检查引擎")
    extract = actions.add_parser("extract")
    extract.add_argument("--strings", type=int, choices=[4, 6])
    extract.add_argument(
        "--alternate", action="append", default=[], metavar="PAGE=IMAGE"
    )
    extract.add_argument("--dpi", type=int, default=220)
    extract.add_argument("inputs", nargs="+", type=Path)
    extract.add_argument(
        "--work", type=Path, help="自定义工作目录，默认存入 ~/.fretscan/temp"
    )
    report_cmd = actions.add_parser("report", help="查看逐页差异、复核进度与当前告警")
    report_cmd.add_argument("draft", type=Path)
    report_cmd.add_argument("--summary", action="store_true")
    report_cmd.add_argument("--previous", help="宿主上次记录的进度 token")
    delivery = actions.add_parser(
        "delivery", help="检查本轮实际发布的 GP 与草稿、验收凭据"
    )
    delivery.add_argument("draft", type=Path)
    delivery.add_argument("output", type=Path)
    delivery.add_argument("--run-id", help="可选，本轮 extract 的 run_id")
    check = actions.add_parser("check")
    check.add_argument("draft", type=Path)
    slc = actions.add_parser("slice", help="按页或小节范围局部读取精修稿")
    slc.add_argument("draft", type=Path)
    slc.add_argument("--summary", action="store_true")
    slc.add_argument("--offset", type=int, default=0)
    slc.add_argument("--limit", type=int, default=6)
    slc_group = slc.add_mutually_exclusive_group()
    slc_group.add_argument("--page", type=int, help="只读取指定页码（1-based）的小节")
    slc_group.add_argument("--bars", help="只读取指定小节范围，如 1-15 或 5")
    ptc = actions.add_parser("patch", help="局部更新精修稿并校验本次涉及小节")
    ptc.add_argument("--preview", action="store_true")
    ptc.add_argument("draft", type=Path)
    ptc.add_argument("patch_file", help="补丁 JSON 文件路径，或传 - 从标准输入读取")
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
    inspect = actions.add_parser("inspect", help="检查 GP 引用、曲式和播放顺序")
    inspect.add_argument("input", type=Path)
    edit = actions.add_parser("edit", help="在已有 GP 的副本添加教学标注")
    edit.add_argument("input", type=Path)
    edit.add_argument("output", type=Path, nargs="?")
    edit.add_argument("--edits", type=Path)
    for cmd in (export, edit):
        cmd.add_argument(
            "--mode", choices=["original", "chord", "practice"], default="original"
        )
        cmd.add_argument("--track", type=int, default=1)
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

    suffix = {
        "original": "（标注版）",
        "chord": "（和弦指法版）",
        "practice": "（实际演奏指法版）",
    }

    def annotate(source, temp):
        product = Path(temp) / "annotated.gp"
        edits = getattr(args, "edits", None)
        run(
            "annotate",
            source,
            "-o",
            product,
            "--track",
            str(args.track),
            "--mode",
            args.mode,
            *(["--edits", edits.resolve(strict=True)] if edits else []),
        )
        return product

    if args.action in ("inspect", "edit"):
        source = args.input.resolve(strict=True)
        if source.suffix.lower() != ".gp":
            raise SystemExit("仅支持原生 .gp 文件")
        if args.action == "inspect":
            run("annotate", source)
            return
        dest = (
            args.output.absolute()
            if args.output
            else source.with_name(source.stem + suffix[args.mode] + ".gp")
        )
        if dest.suffix.lower() != ".gp":
            raise SystemExit("请使用 .gp 输出路径")
        with TemporaryDirectory() as temp:
            print(publish(annotate(source, temp), dest, numbered=args.output is None))
        return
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
        run(
            "extract",
            *inputs,
            "--dpi",
            str(args.dpi),
            *(["--strings", str(args.strings)] if args.strings else []),
            *(
                v
                for a in args.alternate
                for v in (
                    "--alternate",
                    a.split("=", 1)[0]
                    + "="
                    + str(Path(a.partition("=")[2]).resolve(strict=True)),
                )
            ),
            "-o",
            raw,
            "--pages-dir",
            work / "pages",
            "--systems-dir",
            work / "systems",
        )
        initial = json.loads(raw.read_text(encoding="utf-8-sig"))
        current = {**initial, "recognition": dict(initial.get("recognition", {}))}
        if current.get("recognition", {}).get("pages"):
            current["recognition"].update(
                review_required=True, baseline=review_tools.stamp(initial)
            )
        (work / "review.tab.json").write_text(format_ai_json(current), encoding="utf-8")
        print_extract_index(work, raw)
        print("run_id", json.loads((work / JOB).read_text(encoding="utf8"))["run_id"])
        print(work / "review.tab.json")
        return
    if args.action == "slice":
        draft = args.draft.resolve(strict=True)
        cmd_slice(draft, args.page, args.bars, args.summary, args.offset, args.limit)
        return
    draft = args.draft.resolve(strict=True)
    marker = draft.parent / JOB
    if (
        marker.is_file()
        and not linked(marker)
        and draft.name in {"review.tab.json", "raw.tab.json"}
    ):
        marker.touch()
    if args.action == "patch":
        cmd_patch(draft, args.patch_file, python, root, env, args.preview)
        return

    def capture(*cmd):
        result = subprocess.run(
            [python, "-m", "fretscan", *cmd],
            cwd=root,
            env=env,
            check=True,
            stdout=subprocess.PIPE,
            encoding="utf-8",
        )
        return json.loads(result.stdout)

    digest = hashlib.sha256(draft.read_bytes()).hexdigest()
    run_id = (
        json.loads(marker.read_text(encoding="utf8")).get("run_id")
        if marker.is_file() and not linked(marker)
        else None
    )
    if args.action == "delivery":
        record = draft.with_name("acceptance.json")
        output = args.output.absolute()
        if (
            not record.is_file()
            or linked(record)
            or not output.is_file()
            or linked(output)
        ):
            raise SystemExit("缺少本轮验收文件或实际 GP")
        saved = json.loads(record.read_text(encoding="utf8"))
        if (
            saved.get("delivery") != "gp_read_back"
            or saved.get("draft_sha256") != digest
            or saved.get("run_id") != run_id
            or (args.run_id and args.run_id != run_id)
            or saved.get("output_path") != str(output.resolve())
            or saved.get("output_sha256")
            != hashlib.sha256(output.read_bytes()).hexdigest()
            or saved.get("gp") != capture("annotate", output)
        ):
            raise SystemExit("成品与本轮凭据、路径、哈希或 GP 回读不匹配")
        print(
            json.dumps(
                {
                    "delivery": saved["delivery"],
                    "run_id": run_id,
                    "audition": saved["audition"],
                    "verification": saved["verification"],
                },
                ensure_ascii=False,
            )
        )
        return
    report = capture("build", draft, "--report-json")
    report["run_id"] = run_id
    prior = draft.with_name("acceptance.json")
    current = False
    if prior.is_file() and not linked(prior):
        try:
            previous = json.loads(prior.read_text("utf8"))
            current = (
                previous.get("draft_sha256") == digest
                and previous.get("run_id") == run_id
                and previous.get("delivery") == "gp_read_back"
            )
        except (ValueError, OSError, AttributeError):
            pass

    report["draft_sha256"] = digest

    def save_report():
        if report["managed"]:
            dest = draft.with_name("acceptance.json")
            if dest == draft or dest.is_symlink():
                raise SystemExit("验收报告路径冲突")
            tmp = dest.with_suffix(f".{uuid.uuid4().hex}.tmp")
            try:
                tmp.write_text(
                    json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                tmp.replace(dest)
            finally:
                tmp.unlink(missing_ok=True)
            print(f"验收报告 {dest}")

    if args.action == "report":
        if current:
            report["delivery"] = "recorded_check_with_delivery"
            report["last_verification"] = previous.get("verification")
        report["progress"] = assurance.progress(
            json.loads(draft.read_text(encoding="utf-8-sig")), report, args.previous
        )
        print(
            json.dumps(
                assurance.summary(report) if args.summary else report,
                ensure_ascii=False,
                indent=2,
            )
        )
        return
    if report["issues"] or args.action == "check":
        if report["issues"] or not current:
            save_report()
        run("build", draft, "--check", "--strict")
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
    if args.mode != "original":
        if fmt != "gp":
            raise SystemExit("教学模式仅支持 .gp")
        if not args.output:
            output = output.with_name(output.stem + suffix[args.mode] + ".gp")
    with TemporaryDirectory() as temp:
        product = Path(temp) / ("score." + fmt)
        run("build", draft, "--strict", "-o", product)
        if fmt == "gp":
            verify(product, score)
            if args.mode != "original":
                product = annotate(product, temp)
        elif fmt == "musicxml":
            ET.parse(product)
        elif not product.read_bytes().startswith(b"\x18FICHIER GUITAR PRO"):
            raise ValueError("GP5 文件头校验失败")
        if fmt == "gp":
            report["gp"] = capture("annotate", product)
            report["verification"] = assurance.inspect_delivery(
                report["expect"], report["gp"]
            )
            if (
                report["verification"]["route"]["status"] == "mismatch"
                or report["gp"]["playback"] != report["simulation"]
            ):
                report["delivery"] = "route_mismatch"
                save_report()
                raise SystemExit("GP 回读与原谱预期或导出前模拟不符，未发布")
        if hashlib.sha256(draft.read_bytes()).hexdigest() != digest:
            raise SystemExit("复核过程中草稿有变化，请重新导出")
        dest = publish(product, output, numbered=args.output is None)
        report.update(
            file=dest.name,
            output_path=str(dest.resolve()),
            delivery="gp_read_back" if fmt == "gp" else "format_checked",
            mode=args.mode,
            format=fmt,
            output_sha256=hashlib.sha256(product.read_bytes()).hexdigest(),
        )
        if hashlib.sha256(dest.read_bytes()).hexdigest() != report["output_sha256"]:
            raise SystemExit("发布内容变化，未确认交付")
        save_report()
        if "gp" in report:
            print(
                "原图预期比对", json.dumps(report["verification"], ensure_ascii=False)
            )
            g = report["gp"]
            print(
                f"成品实测 {g['bars']} 小节，实际引用 {len(g['used_chords'])} 种和弦，延音连接 {g['ties']}，琶音 {g['arpeggios']}，歌词轨.行及小节 {g['lyric_bars']}。未试听。"
            )
        print(dest)


if __name__ == "__main__":
    try:
        main()
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    except subprocess.CalledProcessError as exc:
        raise SystemExit(exc.returncode) from None
