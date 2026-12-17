"""原图坐标与 CPU 识别图分离，保留上传 PDF 供矢量直读。"""

from dataclasses import dataclass, field
from io import BytesIO
from math import ceil, floor
from pathlib import Path
import re
from typing import Literal

import cv2
import numpy as np
from PIL import Image, ImageOps, ImageSequence
import pymupdf as fitz

from ..models.chords import normalize_chord_name
from ..models.score import SourceBox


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
    """统一直线与细矩形，返回两端坐标。"""
    for path in drawings:
        for kind, *args in path["items"]:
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


def is_vector_tab_page(page: fitz.Page) -> bool:
    width = page.cropbox.width
    count = sum(
        abs(x1 - x) >= width * 0.25 and abs(y1 - y) <= width * 0.001
        for x, y, x1, y1 in drawing_segments(page.get_drawings())
    )
    if count < 6:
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


def crop_source_box(
    image_bgr: np.ndarray,
    box: SourceBox,
    pad_y_ratio: float = 0.0,
    pad_x_ratio: float = 0.0,
) -> np.ndarray:
    h, w = image_bgr.shape[:2]
    sx, sy = (w, h) if box.coord_unit == "ratio" else (1, 1)
    x0 = max(0, floor((box.x - box.w * pad_x_ratio) * sx))
    y0 = max(0, floor((box.y - box.h * pad_y_ratio) * sy))
    x1 = min(w, ceil((box.x + box.w * (1 + pad_x_ratio)) * sx))
    y1 = min(h, ceil((box.y + box.h * (1 + pad_y_ratio)) * sy))
    if x1 <= x0 or y1 <= y0:
        raise ValueError("切片为空或超出页面")
    return image_bgr[y0:y1, x0:x1].copy()


def encode_png_bytes(image_bgr: np.ndarray) -> bytes:
    ok, buf = cv2.imencode(".png", image_bgr)
    if not ok:
        raise ValueError("PNG 编码失败")
    return buf.tobytes()
