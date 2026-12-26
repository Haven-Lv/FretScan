"""原图坐标与 CPU 识别图分离，保留原始 PDF 供矢量直读。"""

from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
import re
from typing import Literal

import cv2
import numpy as np
from PIL import Image, ImageOps, ImageSequence
import pymupdf as fitz

from ..models.chords import normalize_chord_name


@dataclass(slots=True)
class PageInput:
    page_index: int
    source_name: str
    source_type: Literal["image", "pdf_vector", "pdf_raster"]
    width: int
    height: int
    image_bgr: np.ndarray = field(repr=False)
    gray_clean: np.ndarray = field(repr=False)
    deskew_angle: float = 0.0
    pdf_path: Path | None = None
    pdf_page_no: int | None = None
    pdf_bytes: bytes | None = field(default=None, repr=False)


def drawing_segments(drawings):
    """统一直线、细矩形与实心细条路径，返回两端坐标。"""
    for path in drawings:
        items = path["items"]
        rect = path["rect"]
        # Guitar Pro 等软件常以 4 条直线围出实心填充细条绘制符杠或小节线，统一压成中心单线避免重复计数。
        if (
            path.get("fill") is not None
            and items
            and all(it[0] in ("l", "re") for it in items)
        ):
            if rect.height <= 3.5 and rect.width > rect.height * 1.5:
                y = (rect.y0 + rect.y1) / 2
                yield rect.x0, y, rect.x1, y
                continue
            if rect.width <= 3.5 and rect.height > rect.width * 1.5:
                x = (rect.x0 + rect.x1) / 2
                yield x, rect.y0, x, rect.y1
                continue
        for kind, *args in items:
            if kind == "l":
                a, b = args
                yield a.x, a.y, b.x, b.y
            elif kind == "re":
                r = args[0]
                if r.height <= 3 and r.width > r.height:
                    y = (r.y0 + r.y1) / 2
                    yield r.x0, y, r.x1, y
                elif r.width <= 3 and r.height > r.width:
                    x = (r.x0 + r.x1) / 2
                    yield x, r.y0, x, r.y1


def merge_horizontal_lines(
    horizontal: list[tuple[float, float, float]], width: float
) -> list[tuple[float, float, float]]:
    """合并同一纵坐标上的共线水平线段，兼容在品位数字处断开的矢量弦线。"""
    grouped: list[tuple[float, float, float, list[tuple[float, float]]]] = []
    tol = width * 0.001
    for y, left, right in sorted(horizontal):
        if right - left <= 1.0:
            continue
        if grouped and y - grouped[-1][0] <= tol:
            oy, oa, ob, segs = grouped[-1]
            segs.append((left, right))
            grouped[-1] = (oy, min(oa, left), max(ob, right), segs)
        else:
            grouped.append((y, left, right, [(left, right)]))
    rows: list[tuple[float, float, float]] = []
    for y, a, b, segs in grouped:
        span = b - a
        if span < width * 0.25:
            continue
        segs.sort()
        covered = 0.0
        cl, cr = segs[0]
        for left, r in segs[1:]:
            if left <= cr:
                cr = max(cr, r)
            else:
                covered += cr - cl
                cl, cr = left, r
        covered += cr - cl
        if covered >= span * 0.55:
            rows.append((y, a, b))
    return rows


def is_vector_tab_page(page: fitz.Page) -> bool:
    width = page.cropbox.width
    horizontal = [
        ((y + y1) / 2, min(x, x1), max(x, x1))
        for x, y, x1, y1 in drawing_segments(page.get_drawings())
        if abs(y1 - y) <= width * 0.001 and abs(x1 - x) > 1.0
    ]
    if len(merge_horizontal_lines(horizontal, width)) < 6:
        return False
    return (
        sum(
            bool(
                re.search(r"\d|[×↑↓♩~]|^[xXhpsb/\\]$", word)
                or normalize_chord_name(word)
            )
            for word in (row[4] for row in page.get_text("words"))
        )
        >= 4
    )


def _angle(gray):
    w = gray.shape[1]
    unit = max(1, round(w / 200))
    lines = cv2.HoughLinesP(
        cv2.Canny(gray, 50, 150),
        1,
        np.pi / 1800,
        12 * unit,
        minLineLength=24 * unit,
        maxLineGap=3 * unit,
    )
    if lines is None:
        return 0.0
    lines = lines.reshape(-1, 1, 4)
    dx, dy = (lines[:, 0, 2:] - lines[:, 0, :2]).T
    angles = np.degrees(np.arctan2(dy, dx))
    near = angles[np.abs(angles) < 15]
    angle = float(np.median(near)) if near.size else 0.0
    return angle if 0.25 < abs(angle) <= 6 else 0.0


def preprocess_for_ocr(image_bgr: np.ndarray) -> tuple[np.ndarray, float]:
    gray = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape
    if w < 1000:
        scale = min(1400 / w, 2.5)
        gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        h, w = gray.shape
    angle = _angle(gray)
    if angle:
        matrix = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1)
        nw, nh = np.ceil(np.abs(matrix[:, :2]) @ [w, h]).astype(int)
        matrix[:, 2] += [(nw - w) / 2, (nh - h) / 2]
        gray = cv2.warpAffine(
            gray, matrix, (int(nw), int(nh)), flags=cv2.INTER_CUBIC, borderValue=255
        )
    # 在缩略图上估计纸面亮度，避免大核模糊长图。
    scale = min(1.0, 256 / gray.shape[1])
    small = cv2.resize(
        gray,
        (round(gray.shape[1] * scale), max(1, round(gray.shape[0] * scale))),
        interpolation=cv2.INTER_AREA,
    )
    k = max(1, small.shape[1] // 32) | 1
    bg = cv2.morphologyEx(small, cv2.MORPH_CLOSE, np.ones((k, k), np.uint8))
    low, high = np.percentile(bg, [5, 95])
    if low < 220 or high - low > 28:
        bg = cv2.GaussianBlur(bg, (k, k), 0)
        background = cv2.resize(bg, gray.shape[::-1])
        gray = cv2.divide(gray, np.maximum(background, 1), scale=255)
        gray = cv2.createCLAHE(clipLimit=1.4).apply(gray)
    return gray, angle


def load_inputs(
    files: list[Path | tuple[str, bytes]], dpi: int = 220
) -> list[PageInput]:
    pages = []

    def append(bgr, kind, **source):
        gray, angle = preprocess_for_ocr(bgr)
        h, w = bgr.shape[:2]
        pages.append(
            PageInput(len(pages), name, kind, w, h, bgr, gray, angle, **source)
        )

    for item in files:
        path, data = (item, None) if isinstance(item, Path) else (None, item[1])
        name = path.name if path else Path(item[0]).name
        suffix = Path(name).suffix.lower()
        if suffix == ".pdf":
            with fitz.open(path, stream=data, filetype="pdf") as doc:
                for page in doc:
                    kind = "pdf_vector" if is_vector_tab_page(page) else "pdf_raster"
                    pix = page.get_pixmap(dpi=dpi, colorspace=fitz.csRGB, alpha=False)
                    rgb = np.frombuffer(pix.samples, np.uint8).reshape(
                        pix.height, pix.width, 3
                    )
                    append(
                        cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR),
                        kind,
                        pdf_path=path,
                        pdf_page_no=page.number,
                        pdf_bytes=data,
                    )
        elif suffix in {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}:
            with Image.open(path or BytesIO(data)) as image:
                for frame in ImageSequence.Iterator(image):
                    rgba = ImageOps.exif_transpose(frame).convert("RGBA")
                    white = Image.new("RGB", rgba.size, "white")
                    white.paste(rgba, mask=rgba.getchannel("A"))
                    append(cv2.cvtColor(np.asarray(white), cv2.COLOR_RGB2BGR), "image")
        else:
            raise ValueError(f"不支持的文件格式：{name}")
    return pages


def encode_png_bytes(image_bgr: np.ndarray) -> bytes:
    ok, buf = cv2.imencode(".png", image_bgr)
    if not ok:
        raise ValueError("PNG 编码失败")
    return buf.tobytes()
