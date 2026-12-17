"""本地会话、识谱、校对及下载接口。"""

import json
import re
import shutil
from collections import deque
from tempfile import TemporaryDirectory
from threading import Event, RLock, Thread
from time import monotonic
from io import BytesIO
from pathlib import Path
from typing import Literal
from urllib.parse import quote
from uuid import uuid4

import cv2
import numpy as np
import pymupdf
from fastapi import FastAPI, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response, JSONResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageDraw, ImageFont
from pydantic import BaseModel, Field

from .. import __version__, config
from ..config import AppSettings, VlmSettings
from ..exporters import (
    export_gp5_bytes,
    export_gp7_bytes,
    export_musicxml_bytes,
)
from ..log_store import log_event, read_recent_logs, session_logs
from ..exporters.validator import resolve_score
from ..models.ai_format import load_score_from_json, score_to_ai_json
from ..models.score import (
    Bar,
    BarWarning,
    Beat,
    ScoreDocument,
    ScoreMetadata,
    SourceBox,
    TabNote,
    Track,
)
from ..recognition import (
    PageInput,
    RecognitionCancelled,
    recognize_documents,
    review_flagged_bars_with_vlm,
    test_vlm_connection,
)
from ..recognition.preprocess import crop_source_box, encode_png_bytes
from ..recognition.raster_pipeline import _get_ocr
from ..recognition.vlm_client import check_cancelled

STATIC = Path(__file__).resolve().parents[1] / "static"
EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".pdf"}
EXPORTERS = {
    "gp": export_gp7_bytes,
    "gp5": export_gp5_bytes,
    "musicxml": export_musicxml_bytes,
}


class FileOrder(BaseModel):
    file_ids: list[str]


class RecognizeRequest(BaseModel):
    tab_style: Literal["auto", "numeric", "pop_strum", "mixed"] = "auto"
    engine_mode: Literal["cpu", "vlm_hybrid", "vlm_full"] = "cpu"
    dpi: int = Field(220, gt=0)
    vlm_override: VlmSettings | None = None


def _write(path: Path, content: bytes):
    temp = path.with_name(uuid4().hex + ".tmp")
    try:
        temp.write_bytes(content)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def _new_session():
    root = config.get_data_dir() / "sessions" / uuid4().hex[:12]
    root.mkdir(parents=True)
    (root / "uploads").mkdir()
    (root / "pages").mkdir()
    return root, dict(files=[], summary={}, pages=[])


def _session(session_id: str):
    if not re.fullmatch(r"[0-9a-f]{12}", session_id):
        raise HTTPException(400, "会话编号无效")
    base = (config.get_data_dir() / "sessions").resolve()
    root = base / session_id
    if root.resolve().parent != base or not (root / "manifest.json").is_file():
        raise HTTPException(404, "会话不存在")
    return root, json.loads((root / "manifest.json").read_text("utf-8"))


def _save_manifest(root, manifest):
    _write(
        root / "manifest.json",
        json.dumps(manifest, ensure_ascii=False, indent=2).encode(),
    )
    return dict(session_id=root.name, files=manifest["files"])


def _file_info(name, size):
    name = Path(name.replace("\\", "/")).name
    suffix = Path(name).suffix.lower()
    if suffix not in EXTENSIONS:
        raise HTTPException(400, f"不支持的文件格式：{name}，请上传图片或 PDF")
    key = uuid4().hex
    return dict(file_id=key, filename=name, size=size, stored_name=key + suffix)


def _upload_path(root, info):
    name = info["stored_name"]
    if not re.fullmatch(r"[a-f0-9]{32}\.[a-z]+", name):
        raise HTTPException(400, "上传文件记录无效")
    return root / "uploads" / name


def _add_files(files, session=None):
    if not files:
        raise HTTPException(400, "请至少上传一个文件")
    entries = [_file_info(f.filename or "", f.size) for f in files]
    root, manifest = session or _new_session()
    for entry, upload in zip(entries, files):
        with _upload_path(root, entry).open("xb") as out:
            while chunk := upload.file.read(1024 * 1024):
                out.write(chunk)
            entry["size"] = out.tell()
    manifest["files"].extend(entries)
    return _save_manifest(root, manifest)


def _score(root):
    path = root / "score.json"
    if not path.is_file():
        raise HTTPException(404, "请先识别乐谱")
    return ScoreDocument.model_validate_json(path.read_bytes())


def _save_score(root, manifest, score):
    return _persist_score(root, manifest, resolve_score(score))


def _persist_score(root, manifest, score):
    bars = score.tracks[0].bars if score.tracks else []
    warnings = score.warnings + [w for bar in bars for w in bar.warnings]
    summary = manifest["summary"]
    summary.update(
        page_count=score.page_count,
        bar_count=len(bars),
        recognition_engine=score.recognition_engine,
        tab_style=score.metadata.tab_style,
        warning_count=sum(w.severity != "info" for w in warnings),
        vlm_reviewed_bars=sum(
            any(w.code == "VLM_REVIEWED" for w in b.warnings) for b in bars
        ),
    )
    _write(root / "score.json", score.model_dump_json(indent=2).encode())
    _save_manifest(root, manifest)
    return dict(session_id=root.name, score=score.model_dump(), summary=summary)


def _page_path(root, manifest, index):
    if not 0 <= index < len(manifest["pages"]):
        raise HTTPException(404, "页面不存在")
    path = root / "pages" / f"page_{index}.png"
    if not path.is_file():
        raise HTTPException(404, "原图不存在")
    return path


def _bar_image(root, manifest, score, index):
    if not score.tracks or not 0 <= index < len(score.tracks[0].bars):
        raise HTTPException(404, "小节不存在")
    box = score.tracks[0].bars[index].source_slice
    if not box:
        raise HTTPException(404, "该小节没有原图切片")
    path = _page_path(root, manifest, box.page)
    image = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise HTTPException(400, "无法读取原图")
    return box, image


def _demo_score():
    track = Track(capo=2)
    score = ScoreDocument(
        metadata=ScoreMetadata(
            title="晴天 · 示例片段",
            artist="周杰伦",
            tempo=88,
            tab_style="mixed",
            notices="原创练习音符与歌词，仅用于演示",
        ),
        tracks=[track],
        recognition_engine="demo",
    )
    for i, chord in enumerate(("C", "G", "Am", "C")):
        box = SourceBox(
            x=70 + 720 * (i % 2), y=170 + 370 * (i // 2), w=720, h=280, coord_unit="px"
        )
        bar = Bar(index=i, system_index=i // 2, source_slice=box)
        track.bars.append(bar)
        for j in range(8):
            beat = Beat(chord=chord if j == 0 else None)
            bar.beats.append(beat)
            if i < 2:
                beat.lyric = ("风吹过了旧操场啊", "阳光落在琴弦上呀")[i][j]
                if j in (4, 7):
                    beat.strum = "down" if j == 4 else "up"
                else:
                    string = (5 + i, 3, 2, 1, 0, 2, 3, 0)[j]
                    beat.notes = [
                        TabNote(string=string, fret=0, source_symbol="pluck_x")
                    ]
            else:
                frets = ((0, 2, 0, 2, 1, 3, 1, 0), (3, 2, 1, 3, 5, 3, 1, 0))[i - 2]
                note = TabNote(string=(5, 4, 3, 3, 2, 2, 2, 1)[j], fret=frets[j])
                beat.notes = [note]
                if i == 2:
                    note.technique.hammer_on = j == 2
                    note.technique.pull_off = j == 5
                else:
                    if j == 4:
                        note.technique.slide = "shift"
                    note.technique.vibrato = j == 6
    return score


def _draw_demo(score):
    image = Image.new("RGB", (1580, 900), "white")
    draw = ImageDraw.Draw(image)
    font_data = pymupdf.Font("china-s").buffer
    fonts = {s: ImageFont.truetype(BytesIO(font_data), s) for s in (24, 30, 46)}
    ink, accent = "#172536", "#086b72"

    def label(x, y, text, size=24, color=ink):
        draw.text((x, y), text, font=fonts[size], anchor="mm", fill=color)

    label(790, 55, score.metadata.title, 46)
    label(
        790, 116, "周杰伦    /    变调夹 2 品    /    4/4    /    88 BPM", color=accent
    )
    for bar in score.tracks[0].bars:
        box = bar.source_slice
        x, y = int(box.x), int(box.y) + 70
        label(x + 24, y - 43, str(bar.index + 1))
        for k in range(6):
            draw.line((x, y + 30 * k, x + 720, y + 30 * k), ink, 2)
        for edge in (x, x + 720):
            draw.line((edge, y, edge, y + 150), ink, 3)
        for j, beat in enumerate(bar.beats):
            cx = x + 67 + 85 * j
            if beat.chord:
                label(cx, y - 43, beat.chord, 30, accent)
            label(cx, y + 195, beat.lyric)
            if beat.strum != "none":
                # 从粗弦扫到细弦时，箭头在六线谱上指向上方。
                tip, delta = (0, 16) if beat.strum == "down" else (150, -16)
                draw.line((cx, y, cx, y + 150), accent, 5)
                draw.polygon(
                    [
                        (cx, y + tip),
                        (cx - 12, y + tip + delta),
                        (cx + 12, y + tip + delta),
                    ],
                    accent,
                )
                continue
            note = beat.notes[0]
            cy = y + 30 * (note.string - 1)
            draw.rectangle((cx - 16, cy - 14, cx + 16, cy + 14), "white")
            label(
                cx, cy, "×" if note.source_symbol == "pluck_x" else str(note.fret), 30
            )
            tech = note.technique
            mark = (
                "H"
                if tech.hammer_on
                else "P"
                if tech.pull_off
                else "/"
                if tech.slide != "none"
                else "~"
                if tech.vibrato
                else ""
            )
            if mark:
                label(cx + 41, cy - 15, mark, 24, accent)
    buf = BytesIO()
    image.save(buf, "PNG")
    return buf.getvalue(), image.size


def _export(root, fmt):
    if fmt not in EXPORTERS:
        raise HTTPException(400, "仅支持 gp、gp5 和 musicxml 格式")
    score = _score(root)
    try:
        data = EXPORTERS[fmt](score)
    except Exception as exc:
        raise HTTPException(400, f"导出 {fmt} 失败，请检查乐谱：{exc}") from exc
    return data, _download_title(score)


def _download_title(score):
    title = (
        re.sub(r'[\x00-\x1f<>:"/\\|?*]', "_", score.metadata.title).strip(" .")
        or "tabforge"
    )
    return quote(title, safe="")


class _Job:
    def __init__(self, session_id):
        self.event = Event()
        self.started = monotonic()
        self.finished = None
        self.logs = deque(maxlen=12)
        self.state = dict(
            session_id=session_id,
            status="running",
            stage="load",
            stage_label="准备识谱",
            current=0,
            total=0,
            percent=0,
            error=None,
            result=None,
        )

    def snapshot(self):
        return dict(
            **self.state,
            recent_logs=list(self.logs),
            elapsed_sec=round((self.finished or monotonic()) - self.started, 2),
        )

    def record(self, message, level="INFO"):
        self.logs.append(log_event(f"[{self.state['session_id']}] {message}", level))

    def cancel(self):
        if self.state["status"] == "running":
            self.event.set()
            self.state.update(status="cancelling", stage_label="正在中断识别")
            self.record("已请求中断识别")

    def finish(self, status, label, **fields):
        self.finished = monotonic()
        self.state.update(status=status, stage=status, stage_label=label, **fields)
        self.record(
            f"{label}，总耗时 {self.finished-self.started:.2f} 秒",
            "ERROR" if status == "error" else "INFO",
        )


def create_app() -> FastAPI:
    jobs: dict[Path, _Job] = {}
    lock = RLock()
    api = FastAPI(title="TabForge", version=__version__)
    api.mount("/static", StaticFiles(directory=STATIC, check_dir=False), name="static")

    @api.exception_handler(OSError)
    async def storage_error(request, exc):
        return JSONResponse(
            {"detail": "文件读写失败，请检查数据目录权限和磁盘空间"}, status_code=500
        )

    @api.get("/")
    def home():
        index = STATIC / "index.html"
        return (
            FileResponse(index)
            if index.is_file()
            else {"message": "TabForge 服务已启动，前端尚未安装"}
        )

    @api.get("/api/health")
    def health():
        return dict(
            status="ok",
            version=__version__,
            ocr_available=_get_ocr() is not None,
            alphatab_available=(STATIC / "vendor/alphatab/alphaTab.min.js").is_file(),
        )

    @api.get("/api/settings")
    def settings():
        return config.load_settings()

    @api.put("/api/settings")
    def update_settings(settings: AppSettings):
        return config.save_settings(settings)

    @api.post("/api/vlm/test")
    def test_connection(settings: VlmSettings):
        try:
            return test_vlm_connection(settings)
        except Exception:
            return dict(ok=False, message="连接失败，请检查模型地址与配置", models=[])

    def read_upload(file):
        try:
            return load_score_from_json(file.file.read())
        except ValueError as exc:
            raise HTTPException(400, f"谱面 JSON 无效：{exc}") from exc

    @api.post("/api/sessions/import-json")
    def import_json(file: UploadFile):
        score = read_upload(file)
        root, manifest = _new_session()
        return dict(**_persist_score(root, manifest, score), files=[], pages=[])

    @api.post("/api/sessions/{session_id}/import-json")
    def replace_json(session_id: str, file: UploadFile):
        score = read_upload(file)
        with lock:
            root, manifest = _session(session_id)
            if (root / "score.json").is_file():
                previous = _score(root)
                score.page_count = previous.page_count
                for old, new in zip(previous.tracks, score.tracks):
                    if len(old.bars) == len(new.bars):
                        for src, dest in zip(old.bars, new.bars):
                            dest.source_slice = src.source_slice
                            dest.system_index = src.system_index
            return _persist_score(root, manifest, score)

    @api.get("/api/sessions/{session_id}/export/ai-json")
    def export_json(session_id: str):
        score = _score(_session(session_id)[0])
        filename = _download_title(score) + ".tab.json"
        return Response(
            score_to_ai_json(score),
            media_type="application/json",
            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
        )

    @api.post("/api/sessions")
    def create_session(files: list[UploadFile] = []):
        return _add_files(files)

    @api.post("/api/sessions/{session_id}/files")
    def add_files(session_id: str, files: list[UploadFile] = []):
        return _add_files(files, _session(session_id))

    @api.put("/api/sessions/{session_id}/files/order")
    def reorder(session_id: str, order: FileOrder):
        root, manifest = _session(session_id)
        by_id = {f["file_id"]: f for f in manifest["files"]}
        ids = order.file_ids
        if len(set(ids)) != len(ids) or not set(ids) <= by_id.keys():
            raise HTTPException(400, "文件编号不存在或重复")
        manifest["files"] = [by_id[key] for key in ids]
        result = _save_manifest(root, manifest)
        for key in by_id.keys() - set(ids):
            _upload_path(root, by_id[key]).unlink(missing_ok=True)
        return result

    def recognition_session(session_id):
        root, manifest = _session(session_id)
        if not manifest["files"]:
            raise HTTPException(400, "请先上传图片或 PDF")
        return root, manifest

    def run_recognition(root, manifest, req, job=None):
        event = job.event if job else None

        def receive(line):
            with lock:
                if not event.is_set():
                    job.logs.append(line)

        def progress(data):
            with lock:
                check_cancelled(event)
                fields = data.copy()
                line = fields.pop("log", None)
                if line and (not job.logs or job.logs[-1] != line):
                    job.logs.append(line)
                if fields["percent"] >= 100:
                    fields.update(stage="save", stage_label="准备保存乐谱", percent=95)
                job.state.update(fields)

        vlm = req.vlm_override or config.load_settings().vlm
        vlm = vlm.model_copy(
            update=dict(
                enabled=req.engine_mode != "cpu",
                mode="full" if req.engine_mode == "vlm_full" else "hybrid",
            )
        )
        inputs = []
        for entry in manifest["files"]:
            check_cancelled(event)
            inputs.append((entry["filename"], _upload_path(root, entry).read_bytes()))
        try:
            callbacks = dict(on_progress=progress, cancel_event=event) if job else {}
            with session_logs(root.name, receive if job else None):
                output = recognize_documents(
                    inputs,
                    tab_style=req.tab_style,
                    dpi=req.dpi,
                    vlm_settings=vlm,
                    **callbacks,
                )
        except RecognitionCancelled:
            raise
        except Exception as exc:
            log_event(f"[{root.name}] 识别失败 {type(exc).__name__}", "ERROR")
            raise HTTPException(
                400, "识别失败，请检查图片或 PDF 是否完整、清晰且未加密"
            ) from exc

        # 暂存到会话目录之外，取消、替换或删除任务时不改动已发布页图。
        pages = []
        with TemporaryDirectory(dir=root.parent) as staging:
            for p in output.pages:
                check_cancelled(event)
                path = Path(staging) / f"page_{p.page_index}.png"
                path.write_bytes(encode_png_bytes(p.image_bgr))
                pages.append(
                    dict(
                        page_index=p.page_index,
                        source_name=p.source_name,
                        source_type=p.source_type,
                        width=p.width,
                        height=p.height,
                    )
                )
                if job:
                    total = len(output.pages)
                    progress(
                        dict(
                            stage="save",
                            stage_label=f"保存页图 {len(pages)}/{total}",
                            current=len(pages),
                            total=total,
                            percent=95 + 4 * len(pages) // total,
                        )
                    )
            with lock:
                check_cancelled(event)
                if job and jobs.get(root) is not job:
                    raise RecognitionCancelled("已中断识别")
                for path in Path(staging).glob("*.png"):
                    path.replace(root / "pages" / path.name)
                manifest.update(pages=pages, summary=output.summary)
                result = {**_save_score(root, manifest, output.score), "pages": pages}
                if job:
                    job.finish("done", "识谱已保存", percent=100, result=result)
                return result

    def background(root, manifest, req, job):
        try:
            run_recognition(root, manifest, req, job)
        except Exception as exc:
            with lock:
                if isinstance(exc, RecognitionCancelled) or job.event.is_set():
                    job.finish("cancelled", "已中断识别")
                else:
                    message = (
                        exc.detail
                        if isinstance(exc, HTTPException)
                        else f"识谱任务失败（{type(exc).__name__}）"
                    )
                    job.finish("error", message, error=message)

    @api.post("/api/sessions/{session_id}/recognize")
    def recognize(session_id: str, body: RecognizeRequest | None = None):
        root, manifest = recognition_session(session_id)
        return run_recognition(root, manifest, body or RecognizeRequest())

    @api.post("/api/sessions/{session_id}/recognize/start")
    def start(session_id: str, body: RecognizeRequest | None = None):
        with lock:
            root, manifest = recognition_session(session_id)
            if root in jobs:
                jobs[root].cancel()
            job = _Job(session_id)
            job.record("启动后台识谱")
            jobs[root] = job
            Thread(
                target=background,
                args=(root, manifest, body or RecognizeRequest(), job),
                daemon=True,
            ).start()
            return job.snapshot()

    @api.get("/api/sessions/{session_id}/recognize/status")
    def status(session_id: str):
        with lock:
            root, _ = _session(session_id)
            if root in jobs:
                return jobs[root].snapshot()
            return {
                **_Job(session_id).snapshot(),
                "status": "idle",
                "stage": "idle",
                "stage_label": "等待识谱",
                "elapsed_sec": 0,
            }

    @api.post("/api/sessions/{session_id}/recognize/cancel")
    def cancel(session_id: str):
        with lock:
            root, _ = _session(session_id)
            if root in jobs:
                jobs[root].cancel()
            return dict(session_id=session_id, cancelled=True, message="已请求中断识别")

    @api.get("/api/logs")
    def logs(lines: int = 120):
        path, recent = read_recent_logs(lines)
        return dict(log_file=str(path), lines=recent)

    @api.post("/api/sessions/demo")
    def demo():
        score = _demo_score()
        png, (width, height) = _draw_demo(score)
        root, manifest = _new_session()
        entry = _file_info(score.metadata.title + ".png", len(png))
        manifest["files"].append(entry)
        _write(_upload_path(root, entry), png)
        _write(root / "pages/page_0.png", png)
        manifest["pages"].append(
            dict(
                page_index=0,
                source_name=entry["filename"],
                source_type="image",
                width=width,
                height=height,
            )
        )
        return {**_save_score(root, manifest, score), **manifest}

    @api.get("/api/sessions/{session_id}")
    def get_session(session_id: str):
        root, manifest = _session(session_id)
        score = _score(root) if (root / "score.json").is_file() else None
        return dict(session_id=session_id, score=score, **manifest)

    @api.delete("/api/sessions/{session_id}")
    def delete_session(session_id: str):
        with lock:
            root, _ = _session(session_id)
            job = jobs.pop(root, None)
            if job:
                job.cancel()
            shutil.rmtree(root, ignore_errors=True)
        return dict(deleted=True, session_id=session_id)

    @api.put("/api/sessions/{session_id}/score")
    def save_score(session_id: str, score: ScoreDocument):
        root, manifest = _session(session_id)
        return _save_score(root, manifest, score)

    @api.post("/api/sessions/{session_id}/bars/{bar_index}/vlm-review")
    def review(session_id: str, bar_index: int, settings: VlmSettings | None = None):
        root, manifest = _session(session_id)
        score = _score(root)
        box, image = _bar_image(root, manifest, score, bar_index)
        page = PageInput(
            **manifest["pages"][box.page],
            image_bgr=image,
            gray_clean=cv2.cvtColor(image, cv2.COLOR_BGR2GRAY),
        )
        # 保留前文和弦，但只让选定小节进入模型候选列表。
        trial = score.model_copy(deep=True)
        for track in trial.tracks:
            for bar in track.bars:
                bar.warnings.clear()
        trial.tracks[0].bars[bar_index].warnings.append(
            BarWarning(code="LOW_CONFIDENCE", message="手动复核")
        )
        vlm = (settings or config.load_settings().vlm).model_copy(
            update={"enabled": True, "mode": "hybrid"}
        )
        try:
            updated, accepted = review_flagged_bars_with_vlm(
                [page], trial, vlm, tab_style=score.metadata.tab_style, max_bars=1
            )
        except Exception as exc:
            raise HTTPException(400, "复核失败，请检查视觉模型配置与原图") from exc
        if accepted:
            target = score.tracks[0].bars[bar_index]
            target.beats = updated.tracks[0].bars[bar_index].beats
            target.warnings = [
                w
                for w in target.warnings
                if not w.beat_id
                and w.code
                not in {"UNKNOWN_CHORD", "MUTED_STRING_PLUCK", "VLM_REVIEWED"}
            ]
            target.warnings.append(
                BarWarning(
                    code="VLM_REVIEWED",
                    severity="info",
                    message="已采用视觉模型复核结果",
                )
            )
            score.chords.update(updated.chords)
        message = (
            "已采用复核结果" if accepted else "未获得更可靠的复核结果，已保留原小节"
        )
        return dict(
            reviewed=bool(accepted),
            message=message,
            **_save_score(root, manifest, score),
        )

    @api.get("/api/sessions/{session_id}/pages/{page_index}")
    def page(session_id: str, page_index: int):
        root, manifest = _session(session_id)
        return FileResponse(
            _page_path(root, manifest, page_index), media_type="image/png"
        )

    @api.get("/api/sessions/{session_id}/bars/{bar_index}/slice")
    def bar_slice(session_id: str, bar_index: int):
        root, manifest = _session(session_id)
        box, image = _bar_image(root, manifest, _score(root), bar_index)
        try:
            crop = crop_source_box(image, box, pad_y_ratio=0.03, pad_x_ratio=0.02)
            return Response(encode_png_bytes(crop), media_type="image/png")
        except (ValueError, OverflowError) as exc:
            raise HTTPException(400, "小节坐标无效或超出页面") from exc

    @api.get("/api/sessions/{session_id}/preview.gp")
    def preview(session_id: str):
        data, _ = _export(_session(session_id)[0], "gp")
        return Response(
            data,
            media_type="application/octet-stream",
            headers={"Cache-Control": "no-store"},
        )

    @api.get("/api/sessions/{session_id}/export/{fmt}")
    def export(session_id: str, fmt: str):
        data, title = _export(_session(session_id)[0], fmt)
        disposition = (
            f"""attachment; filename="tabforge.{fmt}"; filename*=UTF-8''{title}.{fmt}"""
        )
        mime = (
            "application/vnd.recordare.musicxml+xml"
            if fmt == "musicxml"
            else "application/octet-stream"
        )
        return Response(
            data, media_type=mime, headers={"Content-Disposition": disposition}
        )

    return api


app = create_app()
