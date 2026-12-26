"""CPU 六线谱识别。除整页引导检测外，所有几何尺度均取自当前系统。"""

from dataclasses import dataclass, field
from functools import lru_cache
from threading import Event, Lock
import re
import unicodedata

import cv2
import numpy as np

from ..models.chords import (
    get_chord_diagram,
    infer_chord_name_from_diagram,
    normalize_chord_name,
)
from ..models.score import (
    Bar,
    BarWarning,
    Beat,
    ChordDiagram,
    DurationValue,
    SourceBox,
    TabNote,
)
from .pdf_vector import (
    PageRecognitionResult,
    _quantize,
    apply_technique,
    detect_style,
    is_section_label,
    parse_metadata_from_lines,
    header_count,
)
from .preprocess import PageInput
from . import marks

_ocr_lock = Lock()


@dataclass
class _RasterResult(PageRecognitionResult):
    # 保存测得的时值和横坐标，拼接时若继承了不同拍号，仅重算估计拍。
    layout: list = field(default_factory=list)
    rhythm: dict = field(default_factory=dict)
    meter_votes: list[tuple[int, int]] = field(default_factory=list)


@lru_cache(maxsize=1)
def _get_ocr():
    try:
        from rapidocr_onnxruntime import RapidOCR

        return RapidOCR(intra_op_num_threads=3, inter_op_num_threads=1)
    except Exception:
        return None


def _ocr(gray, detect=True):
    if not gray.size or gray.min() == gray.max():
        return []
    try:
        with _ocr_lock:
            engine = _get_ocr()
            if engine is None:
                return []
            rows, _ = engine(
                np.ascontiguousarray(gray), use_det=detect, use_cls=False, use_rec=True
            )
        return rows or []
    except Exception:
        # ONNX 加载失败或单次推理失败均允许继续几何识别。
        return []


def _text(gray):
    for points, word, confidence in _ocr(gray):
        p = np.asarray(points)
        x, y = p.min(axis=0)
        r, b = p.max(axis=0)
        yield float(x), float(y), float(r), float(b), word.strip()


def _read(crop):
    h, w = crop.shape
    pad = max(1, round(0.18 * h))
    image = cv2.copyMakeBorder(
        255 - crop, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=255
    )
    rows = _ocr(
        cv2.resize(image, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC), False
    )
    if not rows:
        return "", 0.0
    text, score = rows[0][:2]
    return unicodedata.normalize("NFKC", text).strip(), float(np.clip(score, 0, 1))


def _runs(mask):
    edges = np.flatnonzero(np.diff(np.r_[False, mask, False]))
    return [(int(a), int(b)) for a, b in edges.reshape(-1, 2)]


def _open(ink, w=1, h=1):
    return cv2.morphologyEx(
        ink, cv2.MORPH_OPEN, np.ones((max(1, int(h)), max(1, int(w))), np.uint8)
    )


def _components(ink):
    return cv2.connectedComponentsWithStats(ink)[2][1:].tolist() if ink.size else []


def _detect_systems(gray: np.ndarray, *, faint=None, required=None):
    width = gray.shape[1]
    t_otsu, otsu = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
    local = cv2.adaptiveThreshold(
        gray,
        255,
        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY_INV,
        max(3, width // 32 | 1),
        11,
    )
    # 局部阈值补全暗角细线，同时阻止浅灰水印像素进入前景。
    local &= (gray < min(215, int(t_otsu) + 22)).astype(np.uint8) * 255
    ink = cv2.bitwise_or(otsu, local)
    if faint is not None:
        # Recover low-contrast rulings only. Do not thicken digits or stems globally.
        light = (gray < faint).astype(np.uint8) * 255
        bridges = cv2.morphologyEx(
            light, cv2.MORPH_CLOSE, np.ones((1, max(5, width // 100)), np.uint8)
        )
        ink |= _open(bridges, w=max(30, width // 7)) & light
    # 桥接音符与穿弦符杆造成的小断点，同时要求长连续横线并校验填充率，彻底排除成排和弦图网格。
    joined = cv2.morphologyEx(
        ink, cv2.MORPH_CLOSE, np.ones((1, max(7, width // 90)), np.uint8)
    )
    lines = _open(joined, w=max(40, int(width * 0.20)))
    systems = _line_groups(lines, len(gray), required=required)
    count = len(systems[0][0]) if systems else required
    gap = np.median([row[3] for row in systems]) if systems else None
    free = np.ones(len(gray), bool)
    for ys, _, _, _ in systems:
        free[ys[0] : ys[-1] + 1] = False
    for a, b in _runs(free):
        short = _open(joined[a:b], w=round(width * 0.14))
        # 只用未桥接的短线确定窗口，窗口内重新投影时包含跨窗口的长线。
        clusters = []
        for x, _, sw, _, _ in _components(short):
            if not 0.18 * width <= sw <= 0.78 * width:
                continue
            for cluster in clusters:
                x0, r = cluster[0]
                if max(abs(x0 - x), abs(r - x - sw)) <= 0.08 * width:
                    cluster.append((x, x + sw))
                    break
            else:
                clusters.append([(x, x + sw)])
        for cluster in clusters:
            if len(cluster) < 3:
                continue
            x0, r = map(int, np.median(cluster, axis=0))
            if r - x0 < 0.19 * width:
                continue
            for ys, x, end, g in _line_groups(short[:, x0:r], len(gray), True, count):
                if gap is None or 0.65 * gap <= g <= 1.50 * gap:
                    systems.append((tuple(y + a for y in ys), x0 + x, x0 + end, g))
    return ink, [s for row in _visual_rows(systems) for s in row]


def _choose_systems(gray, preferred=None):
    """Rank actual line groups before running the much costlier OCR."""
    ink, base = _detect_systems(gray)

    def rank(rows):
        if not rows:
            return (0, 0, 0)
        count = len(rows[0][0])
        matching = [r for r in rows if len(r[0]) == count]
        return (int(count == preferred), len(matching), count)

    best = (gray, ink, base, "standard")
    if (
        base
        and len(base[0][0]) == 6
        and preferred != 4
        and base[-1][0][-1] > 0.76 * len(gray)
    ):
        return best
    for scale, threshold in ((1, 208), (1, 232), (0.80, 222)):
        img = (
            gray
            if scale == 1
            else cv2.resize(
                gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA
            )
        )
        alt, rows = _detect_systems(img, faint=threshold, required=preferred)
        if rank(rows) > rank(best[2]):
            best = (img, alt, rows, f"retry:{threshold}@{scale}")
    return best


def _visual_rows(systems):
    rows = []
    for system in sorted(systems, key=lambda s: s[0][0]):
        ys, left, right, _ = system
        for row in reversed(rows):
            if any(
                min(ys[-1], v[-1]) - max(ys[0], v[0])
                > 0.30 * min(ys[-1] - ys[0], v[-1] - v[0])
                for v, *_ in row
            ):
                if not any(
                    min(right, r) - max(left, x0) > 0.7 * min(right - left, r - x0)
                    for _, x0, r, _ in row
                ):
                    row.append(system)
                break
        else:
            rows.append([system])
    return [sorted(row, key=lambda s: s[1]) for row in rows]


def _line_groups(lines, height, partial=False, required=None):
    width = lines.shape[1]
    projection = np.count_nonzero(lines, axis=1)
    rows = []
    for a, b in _runs(projection >= (0.70 if partial else 0.22) * width):
        xs = np.flatnonzero(lines[a:b].any(axis=0))
        span = int(xs[-1] - xs[0])
        fill = float(projection[a:b].max()) / max(1, span)
        if span >= 0.30 * width and fill >= 0.62:
            rows.append(((a + b - 1) // 2, int(xs[0]), int(xs[-1])))
    for count in (required,) if required else (6, 4):
        systems = []
        i = 0
        while i + count <= len(rows):
            # 用邻域内的间距中位数合并双边缘，再用整组平均间距复验。
            gaps = np.diff([r[0] for r in rows[i : i + count + 1]])
            scale = float(np.median(gaps))
            group = []
            j = i
            while j < len(rows):
                y, x0, r = rows[j]
                if group and y - group[-1][0] <= 0.25 * scale:
                    old, a, b = group.pop()
                    group.append(((old + y) // 2, min(a, x0), max(b, r)))
                elif len(group) < count:
                    group.append((y, x0, r))
                else:
                    break
                j += 1
            i += 1
            if len(group) != count:
                continue
            ys, ls, rs = zip(*group)
            g = (ys[-1] - ys[0]) / (count - 1)
            if (
                not 3.0 <= g <= min(0.05 * height, 0.08 * width)
                or min(rs) - max(ls) < 0.30 * width
                or np.max(abs(np.diff(ys) - g)) > 0.20 * g
            ):
                continue
            prev = ys[0] - rows[i - 2][0] if i > 1 else np.inf
            following = rows[j][0] - ys[-1] if j < len(rows) else np.inf
            if count == 4 and min(prev, following) < 1.5 * g:
                continue
            if (
                count == 6
                and following < 1.4 * g
                and j + 4 < len(rows)
                and (j + 5 == len(rows) or rows[j + 5][0] - rows[j + 4][0] > 1.4 * g)
            ):
                # 遇到 5+6 紧邻时优先保留完整的下方六线。
                tail = [row[0] for row in rows[j - 1 : j + 5]]
                if np.all(abs(np.diff(tail) - g) <= 0.2 * g):
                    i = j - 1
                    continue
            systems.append((ys, int(np.median(ls)), int(np.median(rs)), g))
            i = j
        if systems:
            return systems
    return []


def _remove_staff_lines(ink_strip, rel_ys, g):
    clean = ink_strip.copy()
    horizontal = _open(ink_strip, w=max(5, int(0.45 * g)) | 1)
    d = max(2, round(0.16 * g))
    kernel = np.ones((1, 2 * (d // 2) + 1), np.uint8)
    for y in rel_ys:
        keep = np.zeros(clean.shape[1], bool)
        for k in (y - d, y + d):
            if 0 <= k < len(clean):
                keep |= cv2.dilate(ink_strip[k : k + 1], kernel)[0] > 0
        for row in range(max(0, y - d + 1), min(len(clean), y + d)):
            if np.count_nonzero(ink_strip[row]) >= 0.22 * clean.shape[1]:
                clean[row, (horizontal[row] > 0) & ~keep] = 0
    return clean


def _tab_label(gray, ys, start, g):
    """Restrict suppression to an OCR-confirmed tall vertical label."""
    pad = round(0.6 * g)
    roi = gray[max(0, ys[0] - pad) : ys[-1] + pad, start : start + round(4 * g)]
    for x, y, r, b, word in _text(roi):
        if (
            word.upper().replace(" ", "") == "TAB"
            and b - y >= 2.2 * g
            and 0 < r - x <= 2 * g
            and r <= 3 * g
        ):
            return start + x, start + r
    return None


def _paired_boundaries(ink, systems, boundaries, layouts):
    """Cross-check adjacent staves and restore jointly supported rules."""
    h, w = ink.shape
    ruled = _open(ink, w=max(40, int(w * 0.20)))
    staffs = _line_groups(ruled, h, required=5)
    for i, (ys, left, right, g) in enumerate(systems):
        prev = systems[i - 1][0][-1] if i else -1
        matches = [
            staff
            for staff in staffs
            if prev < staff[0][0]
            and 0 < ys[0] - staff[0][-1] <= 16 * g
            and abs(left - staff[1]) <= 3 * g
            and abs(right - staff[2]) <= 3 * g
        ]
        if len(matches) != 1:
            continue
        staff = matches[0]
        above = _detect_barlines(ink, *staff)
        layouts[i]["upper_staff"] = [round(float(x / w), 5) for x in above]
        below = boundaries[i]
        # Stems and barlines can both span a five-line staff. Only restore
        # broken rules when almost the entire TAB column also supports them.
        supported = [above[0]]
        for x in above[1:-1]:
            radius = max(2, round(0.25 * g))
            col = ink[ys[0] : ys[-1] + 1, max(0, x - radius) : x + radius + 1]
            if not col.size:
                continue
            density = float((col > 0).mean(axis=0).max())
            distance = min(abs(x - b) for b in below)
            if distance <= g or density >= 0.74:
                supported.append(x)
            if (
                distance >= 3.5 * g
                and density >= 0.97
                and col.any(axis=1).mean() >= 0.98
            ):
                below.append(x)
                layouts[i]["flags"].append("RESTORED_RULE")
        below.sort()
        supported.append(above[-1])

        def agrees(x, seq):
            return any(abs(x - b) <= 1.2 * g for b in seq)

        if (
            (len(below) == 2 and len(above) > 2)
            or any(not agrees(x, below) for x in supported)
            or any(not agrees(x, supported) for x in below)
        ):
            layouts[i]["flags"].append("STAFF_CONFLICT")
        layouts[i]["paired_rules"] = [round(float(v / w), 5) for v in supported]
        layouts[i]["count"] = len(below) - 1


def _layout_rows(boundaries, systems, shape):
    """Flag geometry, never force a particular bar count or erase pickups."""
    h, w = shape[:2]
    widths = [
        (b - a) / g
        for cuts, (_, _, _, g) in zip(boundaries, systems)
        for a, b in zip(cuts, cuts[1:])
        if b - a >= 3.5 * g
    ]
    typical = float(np.median(widths)) if len(widths) >= 3 else None
    layouts = []
    for row, (cuts, (ys, left, right, g)) in enumerate(zip(boundaries, systems), 1):
        flags = []
        for a, b in zip(cuts, cuts[1:]):
            if typical and (b - a) / g > 2.15 * typical:
                flags.append("WIDE_BAR")
            if (
                a != left
                and b != right
                and (b - a) / g < max(2.5, (typical or 0) * 0.28)
            ):
                flags.append("NARROW_BAR")
        layouts.append(
            dict(
                row=row,
                count=len(cuts) - 1,
                spans=[],
                timing=[],
                flags=flags,
                staff=[
                    round(float(x), 5)
                    for x in (left / w, ys[0] / h, right / w, ys[-1] / h)
                ],
            )
        )
    return layouts


def _append_word(beat, verse, word):
    lines = beat.verses().copy()
    lines.extend([""] * (verse + 1 - len(lines)))
    prior = lines[verse]
    space = (
        prior
        and prior[-1].isascii()
        and prior[-1].isalpha()
        and word[0].isascii()
        and word[0].isalpha()
    )
    lines[verse] += (" " if space else "") + word
    beat.lyric = lines[0]
    if len(lines) > 1:
        beat.lyrics = lines


def _detect_barlines(ink, ys, left, right, g):
    top, bottom = ys[0], ys[-1]
    a = max(0, round(top - 0.15 * g))
    strip = ink[a : round(bottom + 0.15 * g) + 1, left : right + 1]
    vertical = _open(strip, h=min(int(3.6 * g), bottom - top))
    cuts = [left]
    clean = _remove_staff_lines(strip, [y - a for y in ys], g)
    for x0, r in _runs(np.count_nonzero(vertical, axis=0) >= 0.75 * (bottom - top)):
        x = left + (x0 + r - 1) // 2
        if x - cuts[-1] < 0.55 * g or right - x < 1.2 * g:
            continue
        rows = np.flatnonzero(strip[:, x0:r].any(axis=1))
        if (
            rows.size == 0
            or rows[0] + a > top + 0.19 * g
            or rows[-1] + a < bottom - 0.19 * g
        ):
            continue
        # 两侧同时伸出的斜翼属于扫弦箭头（排除弦线交叉处残留的 T 型角点）。
        span = round(0.65 * g)
        pad = max(2, round(0.22 * g))
        wings = clean[:, max(0, x0 - span) : max(0, x0 - pad)].any(axis=1) & clean[
            :, r + pad : r + span
        ].any(axis=1)
        band_d = max(2, round(0.18 * g))
        for y_s in ys:
            rel_y = y_s - a
            wings[max(0, rel_y - band_d) : rel_y + band_d + 1] = False
        if any(
            np.count_nonzero(part) > 0.25 * g
            for part in (wings[: round(g)], wings[-round(g) :])
        ):
            continue
        if not strip[top - a : bottom - a + 1, x0:r].any(axis=1).all():
            continue
        cuts.append(x)
    return cuts + [right]


def _norm(crop):
    # 固定的是特征向量维度，与输入分辨率无关。
    return (
        cv2.resize(crop, (32, 32), interpolation=cv2.INTER_AREA).astype(np.float32)
        / 255
    )


def _x_cross_score(crop):
    if not crop.size:
        return 0.0
    m = _norm(crop)
    y, x = np.indices(m.shape) / 31
    d1, d2 = abs(x - y), abs(x + y - 1)
    diag = min(m[d < 0.12].mean() for d in (d1, d2))
    center = m[(abs(x - 0.5) < 0.14) & (abs(y - 0.5) < 0.14)].mean()
    sides = m[
        ((abs(x - 0.5) < 0.15) & (abs(y - 0.5) > 0.33))
        | ((abs(y - 0.5) < 0.15) & (abs(x - 0.5) > 0.33))
    ].mean()
    corners = min(
        block.max() for half in (m[:9], m[-9:]) for block in (half[:, :9], half[:, -9:])
    )
    return float(
        (0.48 * min(1, diag * 1.45) + 0.22 * center + 0.30 * (1 - sides))
        * (0.45 + 0.55 * corners)
    )


@lru_cache(maxsize=1)
def _templates():
    result = []
    for char in "0123456789xhpsb/\\~":
        for font in (cv2.FONT_HERSHEY_SIMPLEX, cv2.FONT_HERSHEY_DUPLEX):
            for thickness in (3, 6):
                m = np.zeros((96, 96), np.uint8)
                cv2.putText(m, char, (8, 68), font, 2, 255, thickness, cv2.LINE_AA)
                x, y, w, h = cv2.boundingRect(m)
                result.append((char, _norm(m[y : y + h, x : x + w])))
    return result


_FIX = str.maketrans("OoDlI|ZSsbBgq", "0001112556899")


def _symbol(crop, parts=()):
    raw, conf = _read(crop)
    value = raw.translate(_FIX)
    if parts:
        if len(value) == 2 and value.isdecimal() and int(value) > 24 and conf >= 0.85:
            return "invalid", conf
        if (
            len(value) == 2
            and value.isdecimal()
            and 10 <= int(value) <= 24
            and conf >= 0.78
        ):
            return value, conf
        digits = [_symbol(p) for p in parts]
        value = "".join(c for c, _ in digits)
        if len(value) == 2 and value.isdecimal() and 10 <= int(value) <= 24:
            return value, min(s for _, s in digits)
        return "", 0.0
    cross = _x_cross_score(crop)
    h, w = crop.shape
    if w > 1.8 * h:
        return "~", conf if raw == "~" else 0.58
    if h > w and w > 1 and np.count_nonzero(crop) > 1:
        yy, xx = np.nonzero(crop)
        if np.ptp(xx) and np.ptp(yy):
            slope = np.corrcoef(yy, xx)[0, 1]
            if abs(slope) > 0.90:
                return ("/" if slope < 0 else "\\"), float(abs(slope))
    if 0.55 * h <= w <= 1.65 * h and (
        cross >= 0.76 or (raw in {"x", "X", "×", "*", "✕"} and cross > 0.54)
    ):
        return "x", max(cross, conf if raw in {"x", "X", "×", "*"} else 0)
    feature = _norm(crop)
    best, char = max(
        (float(cv2.matchTemplate(feature, t, cv2.TM_CCOEFF_NORMED)[0, 0]), c)
        for c, t in _templates()
    )
    if raw in {"h", "p", "/", "\\", "~"} or (raw in {"b", "s"} and char == raw):
        return raw, conf
    if char in {"s", "b", "h", "p"} and best > 0.62 and raw.lower() == char:
        return char, best
    if {char, value} <= {"0", "8"} and h >= 8:
        # Count enclosed counters, including the height of the opening. Broken glyphs fall through.
        _, _, holes, _ = cv2.connectedComponentsWithStats(
            np.pad((crop == 0).astype(np.uint8), 1, constant_values=1)
        )
        inner = [bh for _, _, _, bh, area in holes[2:] if area >= 0.026 * h * w]
        if len(inner) == 1 and inner[0] >= 0.55 * h:
            return "0", max(best, conf if value == "0" else 0.72)
        if len(inner) == 2 and min(inner) >= 0.16 * h:
            return "8", max(best, conf if value == "8" else 0.72)
    if best > 0.83 and (char != "x" or cross > 0.56):
        return char, max(best, conf if char == value else 0.0)
    if value.isdecimal() and len(value) <= 2 and int(value) <= 24 and conf >= 0.58:
        return value, conf
    if best > 0.50 and char != "x":
        return char, best
    return "", 0.0


def _arrow(crop, g):
    n = max(1, round(0.85 * g))
    widths = np.count_nonzero(crop, axis=1)
    # 六线谱上 1 弦在顶、6 弦在底：箭头朝上（顶宽）为从 6 弦扫向 1 弦的下扫（down），朝下（底宽）为上扫（up）。
    direction = "up" if widths[-n:].sum() >= widths[:n].sum() else "down"
    mid = crop[n // 2 : len(crop) - n // 2]
    centers = np.array([np.flatnonzero(row).mean() for row in mid if row.any()])
    if (
        centers.size
        and np.ptp(centers) > 0.18 * g
        and len(_runs(centers > centers.mean())) >= 2
    ):
        direction = "arpeggio_" + direction
    return direction


def _grid_axis(mask, axis):
    runs = _runs(np.mean(mask > 0, axis=axis) > 0.68)
    return np.array([(a + b - 1) // 2 for a, b in runs])


def _detect_chord_diagrams(ink_strip, g, gray=None):
    if not ink_strip.size:
        return
    if gray is None:
        gray = 255 - ink_strip
    v = cv2.morphologyEx(ink_strip, cv2.MORPH_CLOSE, np.ones((5, 1), np.uint8))
    hmask = cv2.morphologyEx(ink_strip, cv2.MORPH_CLOSE, np.ones((1, 5), np.uint8))
    v = _open(v, h=max(8, round(1.1 * g)))
    hmask = _open(hmask, w=max(12, round(1.5 * g)))
    for x, y, w, h, _ in _components(v | hmask):
        if not (1.6 * g <= w <= 6.5 * g and 1.4 * g <= h <= 6.5 * g):
            continue
        ys = _grid_axis(hmask[y : y + h, x : x + w], 1)
        if len(ys) < 3:
            continue
        # 从底边往上取连续等距品线（支持常见 4 品 5 线与 5 品 6 线和弦图），排除上方非等距空弦圈。
        while len(ys) > 3 and (
            len(ys) > 6
            or ys[1] - ys[0] < 0.8 * np.median(np.diff(ys))
            or np.std(np.diff(ys)) > 0.2 * np.mean(np.diff(ys))
        ):
            ys = ys[1:]
        dy = np.mean(np.diff(ys))
        if np.std(np.diff(ys)) > 0.2 * dy:
            continue
        if len(ys) == 3:
            if h - ys[-1] < 0.75 * dy:
                continue
            ys = np.append(ys, round(ys[-1] + dy))
        # 仅在品格纵向上下界内投影弦线，避免紧贴琴枕上方的和弦文字稀释垂直投影。
        grid_v = v[y + ys[0] : min(y + h, y + ys[-1] + 1), x : x + w]
        xs = _grid_axis(grid_v, 0)
        if not 4 <= len(xs) <= 6:
            continue
        # 水印有时擦掉内弦。仅在两侧边框完整且剩余弦均对齐时补线。
        if len(xs) < 6 and xs[-1] - xs[0] >= 0.86 * w:
            expected = np.linspace(xs[0], xs[-1], 6)
            if all(min(abs(expected - col)) < 0.04 * w for col in xs):
                xs = np.rint(expected).astype(int)
        if len(xs) < 5 or np.std(np.diff(xs)) > 0.2 * np.mean(np.diff(xs)):
            continue
        dx = np.mean(np.diff(xs))
        nut = y + ys[0]
        mark_top = max(0, nut - round(1.25 * dx))
        frets = [0] * 6
        radius = round(0.46 * dx)
        # 在完整横条上做连通域检测，避免把跨列印刷的和弦名字母切片后误判为禁弹叉。
        m_left = max(0, x - radius)
        m_right = min(ink_strip.shape[1], x + w + radius)
        marker_band = ink_strip[mark_top : max(0, nut - 1), m_left:m_right]
        for a, b, mw, mh, _ in _components(marker_band):
            if not (
                0.24 * dx < mh <= 0.92 * dx
                and 0.24 * dx < mw <= 0.92 * dx
                and 0.62 <= mw / mh <= 1.50
            ):
                continue
            symbol = marker_band[b : b + mh, a : a + mw]
            if _x_cross_score(symbol) <= 0.76:
                continue
            mcx = m_left + a + mw / 2
            nearest_i = min(range(len(xs)), key=lambda idx: abs((x + xs[idx]) - mcx))
            if abs((x + xs[nearest_i]) - mcx) <= 0.35 * dx:
                frets[nearest_i] = None
        bg = float(gray[y : y + h, x : x + w].max())
        for i, col in enumerate(xs):
            cx = x + col
            for fret, (a, b) in enumerate(zip(ys, ys[1:]), 1):
                mid = y + (a + b) // 2
                d = max(1, round(0.18 * min(dx, b - a)))
                dot = gray[mid - d : mid + d + 1, max(0, cx - radius) : cx + radius + 1]
                if not dot.size:
                    continue
                cell = gray[
                    max(0, y + a + 2) : max(y + a + 3, y + b - 1),
                    max(0, cx - round(dx)) : min(gray.shape[1], cx + round(dx) + 1),
                ]
                local_bg = float(np.percentile(cell, 85)) if cell.size else bg
                widths = np.count_nonzero(dot < bg * 0.58, axis=1)
                # 半透明水印下用单元格局部对比度判断圆点，防止整格浅灰水印被误当黑点。
                faded = np.count_nonzero(dot < local_bg * 0.70, axis=1)
                if np.median(widths) >= max(3, round(0.36 * dx)) or np.median(
                    faded
                ) >= max(5, round(0.58 * dx)):
                    frets[i] = fret
        yield (x, mark_top, x + w, y + h), frets


def _normalize_diagram_bass_mutes(name, frets):
    """国内吉他谱和弦图常省略顶部禁弹叉 ×，对已知标准和弦补回未按的低音禁弹弦。"""
    if len(frets) != 6:
        return frets
    ref = get_chord_diagram(name)
    if ref is None or ref.base_fret != 1 or len(ref.frets) != 6:
        return frets
    matches = sum(a == b for a, b in zip(frets[2:], ref.frets[2:]))
    if ref.frets[1] is not None and frets[1] == ref.frets[1]:
        matches += 1
    if matches < 3:
        return frets
    patched = list(frets)
    for i in (0, 1):
        if patched[i] == 0 and ref.frets[i] is None:
            patched[i] = None
    return patched


def _chords(gray, ink, g, offset=0, x0=0, y0=0, sections=None, instructions=None):
    names = []
    ocr_boxes = []
    for x, y, r, b, word in _text(gray):
        ocr_boxes.append((x, y, r, b))
        if instructions is not None:
            instructions.append(word)
        if is_section_label(word):
            if sections is not None:
                sections.append((x0 + (x + r) / 2, word.strip()))
            continue
        tokens = list(re.finditer(r"\S+", word))
        if name := normalize_chord_name(word):
            names.append((x, r, (x + r) / 2, (y + b) / 2, name))
        elif len(tokens) > 1:
            for t in tokens:
                if name := normalize_chord_name(t[0]):
                    tx0 = x + (r - x) * t.start() / len(word)
                    tx1 = x + (r - x) * t.end() / len(word)
                    names.append((tx0, tx1, (tx0 + tx1) / 2, (y + b) / 2, name))
    # 检测头常漏掉独立的 C、G 等单字母；按完整文字框排重，避免把 Cadd9/A7sus4/1=G 的单个字母拆成幽灵和弦。
    for x, y, w, h, _ in _components(ink):
        if not (0.54 * g < h < 1.9 * g and 0.25 * g < w < 1.65 * g):
            continue
        cx, cy = x + w / 2, y + h / 2
        if any(
            xl - 0.5 * g <= cx <= xr + 0.5 * g and abs(cy - b) < g
            for xl, xr, _, b, _ in names
        ):
            continue
        if any(
            bx0 - 0.3 * g <= cx <= bx1 + 0.3 * g
            and by0 - 0.3 * g <= cy <= by1 + 0.3 * g
            for bx0, by0, bx1, by1 in ocr_boxes
        ):
            continue
        raw, confidence = _read(ink[y : y + h, x : x + w])
        if (
            confidence > 0.68
            and raw[:1].isupper()
            and (name := normalize_chord_name(raw))
        ):
            names.append((x, x + w, cx, cy, name))
    boxes = []
    hits = []
    for (x, t, r, b), frets in _detect_chord_diagrams(ink, g, gray):
        cx = (x + r) / 2
        boxes.append((x0 + x - 2, y0 + t, x0 + r + 2, y0 + b + 1))
        names = [
            item
            for item in names
            if not (x - 2 <= item[2] <= r + 2 and t <= item[3] <= b)
        ]
        candidates = [
            (abs(item[2] - cx) + 0.25 * (t - item[3]), item)
            for item in names
            if item[3] < t and abs(item[2] - cx) < (r - x) * 0.65
        ]
        if candidates:
            label = min(candidates)[1]
            names.remove(label)
            name = label[4]
        else:
            name = infer_chord_name_from_diagram(frets) or f"Chord{offset+len(boxes)}"
        frets = _normalize_diagram_bass_mutes(name, frets)
        hits.append(
            (cx + x0, name, ChordDiagram(name=name, frets=frets, source="diagram"))
        )
    # 过滤紧贴和弦图左侧的前缀文字幽灵和弦（如 Cadd9 旁的 C、A7sus4 旁的 A）。
    for _, _, u, _, n in names:
        ux = u + x0
        if any(
            diag is not None
            and 0 <= dcx - ux <= 2.8 * g
            and dname != n
            and dname.startswith(n)
            for dcx, dname, diag in hits
        ):
            continue
        hits.append((ux, n, None))
    return sorted(hits, key=lambda hit: hit[0]), boxes


_LYRIC_NON_WORD_RE = re.compile(
    r"^(?:d\.?s\.?|d\.?c\.?|ds|dc|fine|coda|tocoda|segno|tab|capo|bpm|p\.?m\.?|rit\.?|n\.?c\.?|nc)$",
    re.I,
)
_RAP_RHYTHM_RE = re.compile(r"^[xXoO0>|/\\.\s-]+$")
_JIANPU_NOISE_RE = re.compile(r"^[0-9iIl#b♭♯.\-\[\]()/\\\s>]+$")
_LYRIC_TOKEN_RE = re.compile(
    r"[一-鿿]|[A-Z][a-z]+(?:'[a-z]+)?|[A-Za-z]+(?:'[A-Za-z]+)?"
)


def _is_chord_like_token(token: str) -> bool:
    if normalize_chord_name(token):
        return True
    # 兼容 OCR 常把 maj 识别成 mai（如 Cmai7）的和弦名。
    fixed = re.sub(r"mai", "maj", token, flags=re.I)
    return fixed != token and normalize_chord_name(fixed) is not None


def _is_lyric_box(word: str) -> bool:
    text = unicodedata.normalize("NFKC", word).strip()
    if not text:
        return False
    if is_section_label(text) or re.fullmatch(
        r"(?:[A-Z]段|结束句|过门|第\s*\d+\s*页|Page\s*\d+(?:\s*of\s*\d+)?|Dal?\s+Segno(?:\s+Segno)?|let\s+ring(?:\s+throughout)?)",
        text,
        re.I,
    ):
        return False
    if re.search("[一-鿿]", text):
        return True
    if not re.search("[A-Za-z]", text):
        return False
    if is_section_label(text):
        return False
    if _RAP_RHYTHM_RE.fullmatch(text) or _JIANPU_NOISE_RE.fullmatch(text):
        return False
    parts = [p.strip(".,:;!?()[]") for p in text.split() if p.strip(".,:;!?()[]")]
    if not parts:
        return False
    if all(_LYRIC_NON_WORD_RE.fullmatch(p) or _is_chord_like_token(p) for p in parts):
        return False
    return True


def _lyrics(gray, x0=0, boxes=None):
    lines = _verse_rows(gray, x0, boxes)
    return lines[0] if lines else []


def _verse_rows(gray, x0=0, boxes=None):
    raw_words = [
        ((y + b) / 2, b - y, x, r, b, word)
        for x, y, r, b, word in (_text(gray) if boxes is None else boxes)
        if _is_lyric_box(word)
    ]
    if not raw_words:
        return []
    heights = [w[1] for w in raw_words]
    median_h = float(np.median(heights))
    # 过滤简谱区被误认成汉字或字母的小符号。
    words = [w for w in raw_words if w[1] >= 0.55 * median_h]
    if not words:
        return []
    # 若某框因上下粘连简谱而异常偏高（如 "i等"、"1但"），改按底边对齐回真实歌词行。
    normalized = [
        (b - median_h / 2 if h > 1.85 * median_h else cy, h, x, r, word)
        for cy, h, x, r, b, word in words
    ]
    threshold = max(0.65 * median_h, 1.0)
    rows: list[list[tuple]] = []
    for item in sorted(normalized, key=lambda w: w[0]):
        if rows and abs(item[0] - np.mean([w[0] for w in rows[-1]])) <= threshold:
            rows[-1].append(item)
        else:
            rows.append([item])
    verses = []
    last = None
    for row in rows:
        cy = float(np.mean([w[0] for w in row]))
        if last is not None and cy - last > 2.6 * median_h:
            break
        has_cjk = any(re.search("[一-鿿]", w[4]) for w in row)

        # 纯英文行要求具备足够的字母/单词证据，避免孤立误识字符充当歌词。
        en_tokens = [
            m.group(0)
            for w in row
            for m in _LYRIC_TOKEN_RE.finditer(unicodedata.normalize("NFKC", w[4]))
        ]
        if has_cjk or len(en_tokens) >= 2 or sum(map(len, en_tokens)) >= 3:
            tokens = _lyric_tokens(row, x0)
            if tokens:
                verses.append(tokens)
                last = cy
    return verses[:5]


def _lyric_tokens(chosen, x0):
    result = []
    for _, _, x, r, word in chosen:
        text = unicodedata.normalize("NFKC", word)
        total = max(1, len(text))
        for m in _LYRIC_TOKEN_RE.finditer(text):
            token = m.group(0)
            if not re.search("[一-鿿]", token):
                if (
                    _LYRIC_NON_WORD_RE.fullmatch(token)
                    or _RAP_RHYTHM_RE.fullmatch(token)
                    or _JIANPU_NOISE_RE.fullmatch(token)
                ):
                    continue
                if len(token) == 1 and re.search("[一-鿿]", text):
                    # 忽略与汉字混在同框中的孤立简谱字母残影（如 "i等" 中的 "i"）。
                    continue
            pos = (m.start() + m.end()) / 2
            result.append((x0 + x + (r - x) * pos / total, token))
    return sorted(result, key=lambda item: item[0])


def _wing_direction(crop, g):
    """从尖端向内找同时向两侧张开的斜翼，避免把符杆起点的叉当箭头。

    六线谱上箭头朝上（尖端在顶部）表示从粗弦扫向细弦的下扫（down），
    箭头朝下（尖端在底部）表示从细弦扫向粗弦的上扫（up）。
    """
    col_counts = np.count_nonzero(crop, axis=0)
    if not col_counts.any():
        return None
    peak_cols = np.flatnonzero(col_counts >= 0.9 * col_counts.max())
    center = float(np.median(peak_cols))
    span = min(len(crop), round(0.85 * g))
    for direction, tip in (("up", crop[::-1]), ("down", crop)):
        rows, cols = np.nonzero(tip[:span])
        left = np.zeros(span)
        right = np.zeros(span)
        np.maximum.at(left, rows, center - cols)
        np.maximum.at(right, rows, cols - center)
        widths = np.minimum(left, right)
        peak = int(len(widths) - 1 - widths[::-1].argmax())
        if (
            peak >= 0.16 * g
            and widths[peak] >= 0.22 * g
            and widths[peak] - widths[: max(1, peak // 3)].mean() >= 0.08 * g
            and np.count_nonzero(widths[: peak + 1] >= 0.12 * g)
            >= max(1, int(0.06 * g))
        ):
            return direction
    return None


def _remove_internal_stems(clean, g):
    length = max(5, round(0.85 * g))
    vertical = _open(clean, h=length)
    if length % 2 == 0:
        # OpenCV 偶数核默认锚点使开运算结果向下偏移一行。
        vertical[:-1] = vertical[1:]
        vertical[-1] = 0
    d = max(2, round(0.16 * g))
    padded = np.pad(clean, ((0, 0), (d, d)))
    erase = (vertical > 0) & (padded[:, : -2 * d] == 0) & (padded[:, 2 * d :] == 0)
    _, labels, stats, _ = cv2.connectedComponentsWithStats(clean)
    for x, y, w, h, _ in _components(vertical):
        if h < 1.25 * g and not (y + h >= len(clean) - 2 and h >= 0.85 * g):
            erase[y : y + h, x : x + w] = False
            continue
        if w < 2 * d and w > d:
            # 粗符杆的边缘像素会在偏移处看到符杆自身，补查整段左右外侧。
            band = padded[y : y + h]
            bare = ~(
                band[:, x : x + d].any(axis=1)
                | band[:, x + w + d : x + w + 2 * d].any(axis=1)
            )
            erase[y : y + h, x : x + w] |= bare[:, None]
        # Digits joined by a stem have a glyph at BOTH ends. A strum has only one head.
        lbl = int(labels[y + h // 2, x + w // 2])
        if lbl > 0:
            bx, by, bw, bh, _ = stats[lbl]
            body = labels[by : by + bh, bx : bx + bw] == lbl
            head = max(2, round(0.85 * g))
            if (
                bh > 2.4 * g
                and bw <= 1.35 * g
                and all(
                    np.sum(np.count_nonzero(end, axis=1) >= max(w + 2, 0.3 * g))
                    >= 0.12 * g
                    for end in (body[:head], body[-head:])
                )
            ):
                erase[y : y + h, x : x + w] = False
                erase[by + head : by + bh - head, bx : bx + bw] |= body[head:-head]
                continue
        # 优先在所属独立连通域上检测箭翼，避免矩形列裁剪带入下方符杆而破坏下指箭头判定。
        lbl = int(labels[y + h // 2, x + w // 2])
        if lbl > 0:
            cx0, cy0, cw, ch, _ = stats[lbl]
            if (
                ch >= 1.55 * g
                and cw <= 1.45 * g
                and _wing_direction(clean[cy0 : cy0 + ch, cx0 : cx0 + cw], g)
            ):
                erase[y : y + h, x : x + w] = False
                continue
        cx = x + w // 2
        radius = min(round(0.65 * g), cx, clean.shape[1] - cx - 1)
        column = clean[:, cx - radius : cx + radius + 1]
        # 符杆可能从叉的中心开始，先向两端扩展至完整符号高度，再做箭翼判定，避免误删 2~3 弦短扫弦箭头。
        top, bottom = y, y + h
        while top > max(0, y - round(0.65 * g)) and column[top - 1].any():
            top -= 1
        while (
            bottom < min(len(clean), y + h + round(0.65 * g)) and column[bottom].any()
        ):
            bottom += 1
        if bottom - top >= 1.55 * g and _wing_direction(column[top:bottom], g):
            erase[y : y + h, x : x + w] = False
    result = clean.copy()
    result[erase] = 0
    return result


def _missing_glyph(crop, g):
    h, w = crop.shape
    if not (0.7 * g <= min(w, h) <= max(w, h) <= 1.6 * g and 0.8 <= w / h <= 1.25):
        return False
    edge = max(1, round(0.12 * min(w, h)))
    for view in (crop, crop.T):
        if any(
            np.max(np.mean(side > 0, axis=1)) < 0.88
            for side in (view[:edge], view[-edge:])
        ):
            return False
    inner = crop[edge:-edge, edge:-edge]
    return _x_cross_score(inner) > 0.5


def _rolled_notes(clean, waves, start, a, ys, g, box):
    """Read explicit rolled notes in string-height cells before touching shared stems."""
    notes = []
    for x, y, w, h, _ in waves:
        # Localize the adjacent vertical stack by ink density, independent of pixel size.
        left = x + w
        band = clean[y : y + h, left : left + round(1.42 * g)]
        if not band.size:
            continue
        mass = np.count_nonzero(band, axis=0)
        dense = np.flatnonzero(mass > 0.18 * h)
        if not dense.size:
            continue
        cx = round(left + float(np.average(dense, weights=mass[dense])))
        lo = max(left, cx - round(0.50 * g))
        hi = min(clean.shape[1], cx + round(0.51 * g))
        local = []
        for s, cy in enumerate(ys, 1):
            mid = cy - a
            if not y - 0.22 * g <= mid <= y + h + 0.22 * g:
                continue
            upper = max(0, mid - round(0.48 * g))
            cell = clean[upper : mid + round(0.48 * g) + 1, lo:hi]
            # Straight stems can be misread as a 1. A numeral also needs a visible head.
            if np.count_nonzero(np.count_nonzero(cell, axis=1) >= 0.30 * g) < max(
                2, 0.10 * g
            ):
                continue
            yy, xx = np.nonzero(cell)
            u, v = int(xx.min()), int(yy.min())
            r, b = int(xx.max() + 1), int(yy.max() + 1)
            if b - v < 0.5 * g or r - u > 0.95 * g:
                continue
            token, conf = _symbol(cell[v:b, u:r])
            if not token.isdecimal() or int(token) > 24:
                continue
            local.append(
                (
                    start + cx,
                    TabNote(
                        string=s,
                        fret=int(token),
                        confidence=conf,
                        bbox=box(
                            start + lo + u, a + upper + v, start + lo + r, a + upper + b
                        ),
                    ),
                    None,
                )
            )
        if len(local) >= 3:
            clean[:, lo:hi] = 0
            notes.extend(local)
    return notes


def _events(
    ink, ys, start, end, g, box, diagram_boxes=(), first_in_system: bool = False
):
    a = max(0, round(ys[0] - 0.65 * g))
    strip = ink[a : round(ys[-1] + 0.65 * g) + 1, start:end]
    clean = _remove_staff_lines(strip, [y - a for y in ys], g)
    for x0, t, r, b in diagram_boxes:
        if r > start and x0 < end and b > a:
            clean[max(0, t - a) : b - a, max(0, x0 - start) : r - start] = 0
    for x, y, w, h, _ in _components(clean[:, : round(2.9 * g)]):
        if x < 1.2 * g and _missing_glyph(clean[y : y + h, x : x + w], g):
            clean[y : y + h, x : x + w] = 0
    waves = marks.wavy_columns(clean, g)
    for x, y, w, h, _ in waves:
        clean[y : y + h, x : x + w] = 0
    rolled = _rolled_notes(clean, waves, start, a, ys, g, box)
    clean = _remove_internal_stems(clean, g)
    # 仅在弦线实际厚度占弦距比例过高（>= 28%）时才标记为遮挡待核对，避免误伤清晰印刷谱的正常弦线。
    win = max(2, round(0.28 * g))
    obscured = [
        float(
            np.count_nonzero(
                np.mean(strip[max(0, y - a - win) : y - a + win + 1] > 0, axis=1) > 0.5
            )
        )
        / max(1.0, g)
        for y in ys
    ]
    events, modifiers = (
        [
            (start + x + w / 2, None, "arpeggio_" + direction)
            for x, y, w, h, direction in waves
        ],
        [],
    )
    events.extend(rolled)
    strings = [[] for _ in ys]
    arrow_boxes = []
    candidates = []
    for x, y, w, h, area in _components(clean):
        cx = start + x + w / 2
        if area < 0.023 * g * g or min(cx - start, end - cx) < 0.23 * g:
            continue
        crop = clean[y : y + h, x : x + w]
        if (
            h >= 0.93 * (ys[-1] - ys[0])
            and min(cx - start, end - cx) < 0.86 * g
            and w < 0.58 * g
            and area > 0.68 * w * h
        ):
            continue
        if h >= 2.2 * g and h >= 1.6 * w:
            direction = _wing_direction(crop, g) or _arrow(crop, g)
            events.append((cx, None, direction))
            arrow_boxes.append((x, y, x + w, y + h))
            continue
        if h >= 1.55 * g and h >= 1.6 * w:
            direction = _wing_direction(crop, g)
            if direction:
                events.append((cx, None, direction))
                arrow_boxes.append((x, y, x + w, y + h))
                continue
        candidates.append((x, y, w, h, area, cx))
    # 过滤贯穿多条弦的竖向点状虚线（如国内弹唱谱的切分换和弦虚线），避免被误识为一列假数字。
    small_dots = [
        (x + w / 2, y + h / 2)
        for x, y, w, h, area, _ in candidates
        if w <= 0.48 * g and h <= 0.48 * g and area >= 0.45 * w * h
    ]
    dotted_cols: list[float] = []
    for dx_c, _ in small_dots:
        if any(abs(dx_c - col) <= 0.28 * g for col in dotted_cols):
            continue
        col_ys = [dy_c for ux, dy_c in small_dots if abs(ux - dx_c) <= 0.28 * g]
        if len(col_ys) >= 4 and max(col_ys) - min(col_ys) >= 2.2 * g:
            dotted_cols.append(dx_c)
    for x, y, w, h, area, cx in candidates:
        rel_cx = x + w / 2
        if (
            dotted_cols
            and w <= 0.72 * g
            and h <= 0.55 * g
            and any(abs(rel_cx - col) <= 0.35 * g for col in dotted_cols)
        ):
            continue
        # 屏蔽扫弦箭头同列残影（箭翼碎片、弦线交叉残块及正下方细竖符杆残段），避免被误识为品位 1/11 或揉弦。
        rel_cx = x + w / 2
        if any(
            ax0 - 0.22 * g <= rel_cx <= ax1 + 0.22 * g
            and y + h >= ay0 - 0.35 * g
            and (y <= ay1 + 0.35 * g or w <= 0.42 * g)
            for ax0, ay0, ax1, ay1 in arrow_boxes
        ):
            continue
        cy = a + y + h / 2
        s = min(range(len(ys)), key=lambda i: abs(ys[i] - cy))
        # 行首小节号偏离一弦中心，保留正压在弦线上的品位。
        if (
            first_in_system
            and s == 0
            and cx - start <= 4.8 * g
            and abs(ys[0] - cy) >= 0.30 * g
        ):
            continue
        if s == 0 and a + y + h <= ys[0] + 0.12 * g:
            continue
        # 过滤小节线内侧弦间的反复记号圆点（:）。
        if (
            min(cx - start, end - cx) <= 1.3 * g
            and w <= 0.38 * g
            and h <= 0.38 * g
            and area >= 0.60 * w * h
            and abs(ys[s] - cy) >= 0.30 * g
        ):
            continue
        if abs(ys[s] - cy) > 0.48 * g or not (
            0.17 * g <= h <= 1.32 * g and w <= 1.65 * g
        ):
            continue
        # 过滤符杆穿过弦线后残留的极细短边角碎块，避免被误识为品位 1 或拼成 11。
        if w <= 0.18 * g and h <= 0.44 * g:
            continue
        strings[s].append((x, y, x + w, y + h))
    for s, rects in enumerate(strings, 1):
        rects.sort()
        rects, wrapped = marks.brackets(rects, clean, g)
        i = 0
        while i < len(rects):
            x, y, r, b = rects[i]
            paren = rects[i] in wrapped
            i += 1
            parts = []
            if i < len(rects):
                u, v, q, z = rects[i]
                if (
                    0 <= u - r < 0.75 * g
                    and abs((b - y) - (z - v)) < 0.23 * g
                    and abs(y - v) < 0.22 * g
                ):
                    parts = [clean[y:b, x:r], clean[v:z, u:q]]
                    token, conf = _symbol(clean[min(y, v) : max(b, z), x:q], parts)
                    if token:
                        y, r, b = min(y, v), q, max(b, z)
                        i += 1
                    else:
                        parts = []
            if not parts:
                token, conf = _symbol(clean[y:b, x:r])
            cx = start + (x + r) / 2
            if token == "x" or token.isdecimal():
                if obscured[s - 1] >= 0.28:
                    conf = min(conf, 0.65)
                note = TabNote(
                    string=s,
                    fret=0 if token == "x" else int(token),
                    source_symbol="pluck_x" if token == "x" else "number",
                    parenthesized=paren,
                    confidence=conf,
                    bbox=box(start + x, a + y, start + r, a + b),
                )
                events.append((cx, note, None))
            elif token and token != "invalid":
                modifiers.append((cx, s, token))
    parens = [x for x, n, _ in events if n and n.parenthesized]
    if parens:
        events = [
            (x, n, d)
            for x, n, d in events
            if not (
                n
                and n.source_symbol == "pluck_x"
                and any(abs(x - c) < 0.25 * g for c in parens)
                and any(
                    abs(x - cx) < 0.15 * g
                    and w < 0.42 * g
                    and h < 0.42 * g
                    and abs(a + y + h / 2 - ys[n.string - 1]) < 0.45 * g
                    for _, y, w, h, _, cx in candidates
                )
            )
        ]
    for x, s, token in modifiers:
        near = [
            (abs(x - u), n)
            for u, n, _ in events
            if n and n.string == s and abs(x - u) <= 2.5 * g
        ]
        if near:
            apply_technique(min(near, key=lambda item: item[0])[1].technique, token)
    return sorted(events, key=lambda e: e[0])


def _merge_leading_arpeggio(bar, xs, g):
    for j in range(len(xs) - 2, 0, -1):
        arrow, group = bar.beats[j : j + 2]
        if (
            arrow.strum.startswith("arpeggio_")
            and not arrow.notes
            and group.strum == "none"
            and xs[j + 1] - xs[j] <= 1.65 * g
            and len({n.string for n in group.notes}) >= 2
        ):
            group.strum = arrow.strum
            del bar.beats[j], xs[j]
    # 琶音箭头紧贴音组左侧。以音组的符杆位置读节奏，保留逐弦指法。
    if len(xs) < 2 or xs[1] - xs[0] > 1.6 * g:
        return
    arrow, group = bar.beats[:2]
    if (
        arrow.strum != "none"
        and not arrow.notes
        and group.strum == "none"
        and (
            arrow.strum.startswith("arpeggio_")
            or (
                xs[1] - xs[0] <= g
                and {n.source_symbol for n in group.notes} == {"number", "pluck_x"}
            )
        )
        and len({n.string for n in group.notes}) >= 3
    ):
        group.strum = "arpeggio_" + arrow.strum.removeprefix("arpeggio_")
        del bar.beats[0], xs[0]


def _beam_groups(beams, xs, g):
    """按相邻音位之间的连续横线数读连杠，兼容符杆短于一个弦距的谱。"""
    links = []
    for left, right in zip(xs, xs[1:]):
        # 不计入符杆本身；要求横线覆盖两个音位之间的绝大部分。
        lo, hi = round(left + 0.14 * g), round(right - 0.14 * g)
        if hi - lo < 0.45 * g:
            links.append(0)
            continue
        runs = _runs(np.count_nonzero(beams[:, lo:hi], axis=1) >= 0.80 * (hi - lo))
        links.append(min(2, sum(0.10 * g <= b - a <= 0.6 * g for a, b in runs)))
    return links


def _meter_vote(links):
    # 只从完整的单层连杠分组投票。六个八分音符可能是 3+3 或 2+2+2。
    if not links or max(links) != 1:
        return None
    groups = [1]
    for link in links:
        if link:
            groups[-1] += 1
        else:
            groups.append(1)
    if len(set(groups)) != 1 or not 2 <= len(groups) <= 4:
        return None
    if groups[0] == 3:
        return (3 * len(groups), 8)
    if groups[0] == 2:
        return (len(groups), 4)
    if groups == [4, 4]:
        return (4, 4)
    return None


def _rhythm(bar, xs, end, ink, bottom, g, votes=None):
    a = round(bottom + 0.25 * g)
    band = ink[a : round(bottom + 2.8 * g)]
    if not band.size:
        band = np.zeros_like(ink[:1])
    stems = _open(band, h=0.85 * g)
    beams = _open(band, w=0.8 * g)
    # 限制在符杆区，避免下方歌词的横画被当作短符杠。
    links = _beam_groups(beams[: round(1.38 * g)], xs, g)
    depths = [max(a, b) for a, b in zip([0] + links, links + [0])]
    dots = [
        (x + w / 2, y + h / 2)
        for x, y, w, h, area in _components(band)
        if not (
            y == 0
            and a > bottom + 1
            and ink[bottom + 1 : a, x : x + w].any(axis=1).all()
        )
        and 0.10 * g <= w <= 0.45 * g
        and 0.10 * g <= h <= 0.45 * g
        and 0.55 <= w / h <= 1.75
        and area > 0.5 * w * h
    ]
    known = {}
    for i, x in enumerate(xs):
        if depths[i]:
            dotted = any(
                0.16 * g < dx - x < 0.75 * g and 0.18 * g < dy < 0.8 * g
                for dx, dy in dots
            )
            known[i] = DurationValue(base=4 << depths[i], dots=int(dotted))
        x0 = max(0, round(x - 0.6 * g))
        region = stems[:, x0 : round(x + 0.6 * g)]
        if not region.any():
            continue
        sx = x0 + int(np.argmax(np.count_nonzero(region, axis=0)))
        rows = np.flatnonzero(stems[:, sx])
        if rows[0] > 0.72 * g or rows[-1] < g:
            continue
        pad = max(1, round(0.19 * g))
        across = beams[:, max(0, sx - pad) : sx + pad + 1].any(axis=1)
        count = len(
            _runs(across[max(0, rows[-1] - round(1.35 * g)) : rows[-1] + pad + 1])
        )
        dotted = any(
            0.16 * g < dx - sx < 0.75 * g and dy <= rows[-1] + 0.3 * g
            for dx, dy in dots
        )
        # 单独的八分音符有向右弯出的符尾，没有连接到下一根符杆。
        if not count and not depths[i] and rows[-1] - rows[0] >= 1.2 * g:
            wing = band[
                rows[0] : rows[-1] + 1, sx + round(0.34 * g) : sx + round(0.82 * g)
            ]
            if np.count_nonzero(wing.any(axis=1)) >= 0.45 * g:
                count = 1
        known[i] = DurationValue(
            base=4 << max(depths[i], min(count, 2)), dots=int(dotted)
        )
    # 兼容孤立四分扫弦在六弦下方只有较短符杆（0.45g~0.85g）的写法，避免首拍四分音符漏判。
    if any(i not in known and not depths[i] for i in range(len(xs))):
        short_band = band[: round(1.35 * g)]
        short_stems = _open(short_band, h=max(4, round(0.45 * g)))
        for i, x in enumerate(xs):
            if i in known or depths[i]:
                continue
            x0 = max(0, round(x - 0.42 * g))
            region = short_stems[:, x0 : round(x + 0.42 * g)]
            if not region.any():
                continue
            comps = [
                (cx0, cy0, cw, ch)
                for cx0, cy0, cw, ch, _ in _components(region)
                if cw <= 0.32 * g and cy0 <= 0.65 * g and cy0 + ch >= 0.65 * g
            ]
            if not comps:
                continue
            cx0, cy0, cw, ch = max(comps, key=lambda item: item[3])
            sx = x0 + cx0 + cw // 2
            dotted = any(
                0.16 * g < dx - sx < 0.75 * g and dy <= cy0 + ch + 0.3 * g
                for dx, dy in dots
            )
            known[i] = DurationValue(base=4, dots=int(dotted))
    vote = _meter_vote(links)
    if (
        vote
        and votes is not None
        and all(d.base == 8 and not d.dots for d in known.values())
    ):
        votes.append(vote)
    elif votes is not None and len(known) == len(xs) and len(xs) >= 3:
        total = sum(d.to_fraction() for d in known.values())
        if total in (2, 3, 4) and any(d.base == 4 for d in known.values()):
            votes.append((int(total), 4))
    _fit_duration(bar, xs, end, known)
    return (xs, end, known)


def _fit_duration(bar, xs, end, known):
    # 把已知时值（含附点）从拍号中扣除，仅对剩余拍做有理数配平。
    missing = [i for i in range(len(xs)) if i not in known]
    remaining = bar.expected_quarter_beats() - sum(
        d.to_fraction() for d in known.values()
    )
    if missing and remaining > 0:
        meter = remaining / 4
        partial = Bar(
            index=0,
            time_numerator=meter.numerator,
            time_denominator=meter.denominator,
            beats=[bar.beats[i] for i in missing],
        )
        widths = np.diff(xs + [end])
        if len(xs) > 1:
            typical = np.median(widths[:-1])
            if not 0.55 * typical <= widths[-1] <= 1.6 * typical:
                widths[-1] = typical
        positions = np.r_[0, np.cumsum(widths[missing])].tolist()
        _quantize(partial, positions[:-1], positions[-1], [], [], 0, 1)
    for i, beat in enumerate(bar.beats):
        if i in known:
            beat.duration = known[i]
        else:
            beat.confidence = min(beat.confidence, 0.70)


def _box_mapper(page, scale=(1.0, 1.0)):
    h, w = page.gray_clean.shape
    angle = page.deskew_angle
    inverse = cv2.getRotationMatrix2D((w / 2, h / 2), -angle, 1)
    # 反解 preprocess 扩展画布前的宽高，兼容任意预缩放比例。
    sw, sh = np.linalg.solve(np.abs(inverse[:, :2]), [w, h])
    inverse[:, 2] += [(sw - w) / 2, (sh - h) / 2]

    inverse[:, :2] /= scale

    def box(x0, t, r, b):
        pts = np.array([[x0, t, 1], [x0, b, 1], [r, t, 1], [r, b, 1]]) @ inverse.T
        pts = np.clip(pts / [sw, sh], 0, 1)
        x, y = pts.min(axis=0)
        u, v = pts.max(axis=0)
        return SourceBox(page=page.page_index, x=x, y=y, w=u - x, h=v - y)

    return box


def _valley(density, lo, hi, target):
    if hi <= lo:
        return hi
    band = density[lo : hi + 1]
    runs = _runs(band <= band.min() + 2)

    # 宽白带优先，距离惩罚避免截在远处的简谱间隙。
    def score(run):
        a, b = run
        return b - a - 0.45 * abs(lo + (a + b) / 2 - target)

    a, b = max(runs, key=score)
    return lo + (a + b) // 2


def _system_bounds(systems, index, height, ink=None):
    ys, left, right, g = systems[index]
    top, bot = ys[0], ys[-1]
    prev = max((v[-1] for v, *_ in systems if v[-1] < top), default=None)
    nxt = min((v[0] for v, *_ in systems if v[0] > bot), default=None)
    above = max(0, top - round(8.5 * g), prev + 1 if prev is not None else 0)
    extra_gap = nxt is not None and nxt - bot > 18 * g
    below = min(height, bot + round((18 if extra_gap else 13) * g))
    if ink is not None:
        density = np.count_nonzero(ink[:, left:right], axis=1)
        if prev is not None:
            # 大行距印刷谱的和弦名可紧贴搜索区上沿，优先保留此处的白边。
            if (
                top - prev <= 12 * g
                or not density[above : above + round(0.6 * g)].any()
            ):
                above = _valley(
                    density,
                    max(prev + round(1.8 * g), above),
                    max(prev + 1, top - round(2.3 * g)),
                    top - 6.5 * g,
                )
        if nxt is not None:
            hi = min(below, nxt - round(2.3 * g))
            lo = bot + round(1.8 * g)
            if extra_gap:
                lo = max(lo, min(bot + round(13.5 * g), nxt - round(6.5 * g)))
                target = min(nxt - 5 * g, bot + 16 * g)
            else:
                if nxt - bot > 12 * g:
                    lo = max(lo, min(bot + round(9.6 * g), nxt - round(5 * g)))
                target = min(nxt - 4 * g, bot + 11 * g)
            below = _valley(density, lo, hi, target)
    elif nxt is not None:
        below = min(below, nxt - round(3.8 * g))
    return above, min(height, nxt if nxt is not None else height, max(bot + 1, below))


def _slice_bottom(ink, bottom, below, g, start, end):
    a = bottom + round(2.2 * g)
    rows = np.flatnonzero(
        np.count_nonzero(ink[a:below, int(start) : int(end)], axis=1) > 1
    )
    last = a + int(rows[-1]) + 1 + round(0.6 * g) if rows.size else a
    return min(below, max(bottom + round(2.4 * g), last))


def recognize_raster_page(
    page_input: PageInput,
    tab_style: str = "auto",
    *,
    on_progress=None,
    preferred_strings=None,
    cancel_event: Event | None = None,
) -> PageRecognitionResult:
    from .cancel import check_cancelled

    check_cancelled(cancel_event)
    result = _RasterResult()
    gray = page_input.gray_clean
    h, w = gray.shape
    gray, ink, systems, result.detection = _choose_systems(gray, preferred_strings)
    if not systems and w > h:
        # 紧裁的横向单行图片可能缺少页边距。仅在检测时补白。
        pad = round(0.1 * h)
        padded = cv2.copyMakeBorder(gray, 0, pad, 0, 0, cv2.BORDER_CONSTANT, value=255)
        _, systems = _detect_systems(padded)
    check_cancelled(cancel_event)
    if not systems:
        result.warnings.append(
            BarWarning(code="LOW_CONFIDENCE", message="未检测到独立六线或四线谱系统")
        )
        return result
    result.string_count = len(systems[0][0])
    gap = float(np.median([row[3] for row in systems]))
    if gap < 14.5:
        factor = min(2.2, 18 / gap)
        enlarged = cv2.resize(
            gray, None, fx=factor, fy=factor, interpolation=cv2.INTER_CUBIC
        )
        new_ink, found = _detect_systems(enlarged)
        if len(found) >= len(systems) and len(found[0][0]) == result.string_count:
            gray, ink, systems = enlarged, new_ink, found
    box = _box_mapper(page_input, (gray.shape[1] / w, gray.shape[0] / h))
    first, _, _, gap = systems[0]
    if first[0] > 4.2 * gap:
        header = sorted(
            _text(gray[: round(first[0] - 0.5 * gap)]),
            key=lambda t: (t[1] - t[3], t[1]),
        )
        result.expected_bars = header_count([t[4] for t in header])
        if marks.ring_text([t[4] for t in header]):
            result.let_ring_from = 1
        meta = (
            parse_metadata_from_lines([t[4] for t in header])
            if page_input.page_index == 0
            else {}
        )
        result.time_signature = meta.pop("time_signature", None)
        result.capo = meta.pop("capo", None)
        result.metadata_patch = meta
    try:
        with _ocr_lock:
            available = _get_ocr() is not None
    except Exception:
        available = False
    if not available:
        result.warnings.append(
            BarWarning(
                code="OCR_UNAVAILABLE", message="OCR 不可用，仅使用几何和模板识别"
            )
        )
    # Measure every system before interpreting attacks or fitting durations.
    boundaries = [_detect_barlines(ink, *system) for system in systems]
    result.layout = _layout_rows(boundaries, systems, gray.shape)
    _paired_boundaries(ink, systems, boundaries, result.layout)
    for index, (ys, left, right, g) in enumerate(systems):
        check_cancelled(cancel_event)
        top, bottom = ys[0], ys[-1]
        above, below = _system_bounds(systems, index, len(gray), ink=ink)
        x0 = max(0, left - round(1.5 * g))
        x1 = min(gray.shape[1], right + round(1.5 * g))
        band = np.s_[above : max(above, round(top - 0.14 * g)), x0:x1]
        sections = []
        instructions = []
        hits, boxes = _chords(
            gray[band],
            ink[band],
            g,
            len(result.chords),
            x0,
            above,
            sections,
            instructions,
        )
        if result.let_ring_from is None and marks.ring_text(instructions):
            result.let_ring_from = index + 1
        for _, name, diagram in hits:
            if diagram:
                result.chords.setdefault(name, diagram)
        words = None
        lyric_top = round(bottom + 1.8 * g)
        lyric_end = below
        if below - bottom < 6 * g:
            # 紧排谱有时会把两行同列的字合并成一个 OCR 框，先沿空白带分开。
            lyric_top = round(bottom + 1.05 * g)
            bands = _runs(ink[lyric_top:below, left:right].any(axis=1))
            if len(bands) >= 2 and all(
                0.6 * g <= b - a <= 1.45 * g for a, b in bands[-2:]
            ):
                mid = lyric_top + (bands[-2][1] + bands[-1][0]) // 2
                words = list(_text(gray[lyric_top:mid, x0:x1]))
                words.extend(
                    (x, y + mid - lyric_top, r, b + mid - lyric_top, t)
                    for x, y, r, b, t in _text(gray[mid:lyric_end, x0:x1])
                )
        elif below - bottom > 9 * g:
            # 简谱区的数字、连线可能被识别为汉字，且偶发上下粘连成超高框；
            # 仅采信正常字高汉字的最小纵坐标，避免被粘连超高框误拉低，也避免被更下方附加文字拉高跳过真歌词。
            probe = gray[lyric_top:lyric_end, x0:x1]
            words = list(_text(probe))
            centers = [
                (y + b) / 2
                for _, y, _, b, word in words
                if re.search("[一-鿿]", word) and 0.85 * g <= b - y <= 3.6 * g
            ]
            if centers and min(centers) > 4.8 * g:
                lyric_top = round(bottom + 5.4 * g)
                words = None
        lyrics = _verse_rows(gray[lyric_top:lyric_end, x0:x1], x0, words)
        layout = result.layout[index]
        cuts = boundaries[index]
        prev = max((v[-1] for v, *_ in systems if v[-1] < top), default=-1)
        endings = marks.voltas(ink, top, prev, cuts, g, _symbol)
        marker_top = min(
            (y - round(0.9 * g) for _, y, _ in endings.values()), default=above
        )
        # Include the top staff and navigation marks in a paired system.
        view_top = max(
            0, prev + 1, min(above - round(1.7 * g), marker_top, top - round(17 * g))
        )
        layout["context"] = [max(1, index), min(len(systems), index + 2)]
        lyric_left = left
        labels = {}
        for start, end in zip(cuts, cuts[1:]):
            check_cancelled(cancel_event)
            events = _events(
                ink, ys, start, end, g, box, boxes, first_in_system=start == left
            )
            if start == left and any(
                x - start < 2.4 * g and n is not None for x, n, _ in events
            ):
                labels[start] = _tab_label(gray, ys, start, g)
            if labels.get(start):
                a, b = labels[start]
                events = [
                    (x, n, k) for x, n, k in events if n is None or not a <= x <= b
                ]
            if (
                not events
                and end != right
                and not marks.repeat_marks(ink, ys, start, end, g)
            ):
                if labels.get(start) and end - start < 7 * g:
                    layout["flags"].append("TAB_PREFIX")
                    continue
                if (
                    start != left
                    and end - start < 4 * g
                    and "STAFF_CONFLICT" in layout["flags"]
                ):
                    labels[end] = _tab_label(gray, ys, end, g)
                    if labels[end]:
                        layout["flags"].append("SYSTEM_GAP")
                        continue
            if end == right and start != left and not events and end - start < 2.2 * g:
                continue
            if (
                start == left
                and end != right
                and end - start < 3.5 * g
                and not events
                and not marks.repeat_marks(ink, ys, start, end, g)
            ):
                continue
            lyric_start = lyric_left
            lyric_left = end
            num, den = result.time_signature or (4, 4)
            bar = Bar(
                index=len(result.bars),
                system_index=index,
                time_numerator=num,
                time_denominator=den,
                source_slice=box(
                    start,
                    view_top,
                    end,
                    _slice_bottom(ink, bottom, below, g, start, end),
                ),
            )
            for kind in marks.repeat_marks(ink, ys, start, end, g):
                if kind == "repeat_start":
                    bar.repeat_start = True
                else:
                    bar.repeat_end = 2
            if start in endings:
                bar.volta = [endings[start][0]]
            if not bar.section:
                bar.section = next(
                    (
                        label
                        for cx, label in sections
                        if (lyric_start if lyric_start != left else x0) <= cx < end
                    ),
                    "",
                )
            layout["spans"].append(
                [
                    round(float(start / gray.shape[1]), 5),
                    round(float(end / gray.shape[1]), 5),
                ]
            )
            result.bars.append(bar)
            xs = []
            for x, note, direction in events:
                if not xs or x - xs[-1] > 0.60 * g:
                    xs.append(x)
                    bar.beats.append(
                        Beat(
                            bbox=box(
                                x - 0.45 * g,
                                top - 0.5 * g,
                                x + 0.45 * g,
                                bottom + 0.5 * g,
                            )
                        )
                    )
                beat = bar.beats[-1]
                if note:
                    beat.notes.append(note)
                    beat.confidence = min(beat.confidence, note.confidence)
                if direction:
                    beat.strum = direction
            for beat in bar.beats:
                if beat.strum == "none":
                    continue
                crossed = {n.string for n in beat.notes if n.source_symbol == "pluck_x"}
                if len(crossed) >= 3:
                    # 扫弦音组由当前和弦生成，避免重复播放叠印的叉。
                    beat.notes = [n for n in beat.notes if n.source_symbol != "pluck_x"]
                # 清除扫弦箭头同列被弦线交叉、箭翼或下方符杆残段触发的杂音，避免吞掉整拍扫弦展开。
                if beat.notes and (
                    all(n.confidence < 0.88 or n.technique.vibrato for n in beat.notes)
                    or (
                        beat.strum in {"down", "up"}
                        and len(beat.notes) <= 2
                        and all(
                            n.source_symbol == "pluck_x"
                            or (n.string >= 4 and n.fret in {1, 11})
                            for n in beat.notes
                        )
                    )
                ):
                    beat.notes.clear()
                    beat.confidence = 1.0
            _merge_leading_arpeggio(bar, xs, g)
            if not xs:
                layout["flags"].append("EMPTY_CANDIDATE")
                layout["timing"].append([])
                bar.warnings.append(
                    BarWarning(code="LOW_CONFIDENCE", message="小节内未找到音符")
                )
                continue

            def nearest(cx):
                return bar.beats[min(range(len(xs)), key=lambda i: abs(xs[i] - cx))]

            for cx, name, diagram in hits:
                if start == left and diagram is None and cx < start:
                    # 忽略行首左侧调号（如 1=G）落入首小节容差区的无图文字和弦。
                    continue
                if start - 1.2 * g <= cx < end - 0.2 * g:
                    # 重叠容差区的和弦只归属右侧小节。
                    if end != right and cx >= end - 1.2 * g:
                        continue
                    beat_idx = min(range(len(xs)), key=lambda i: abs(xs[i] - cx))
                    # 首拍宽和弦图中心常偏向右半拍，落在首拍前 1/3 区间且相邻于首拍时吸附到第 1 拍。
                    if not bar.beats[0].chord and (
                        cx < xs[0] + 0.8 * g
                        or (
                            beat_idx == 1
                            and cx - xs[0] <= 2.6 * g
                            and cx < start + 0.35 * (end - start)
                        )
                    ):
                        beat_idx = 0
                    beat = bar.beats[beat_idx]
                    if beat.chord_diagram and not diagram:
                        continue
                    beat.chord = name
                    beat.chord_diagram = diagram
            for verse, line in enumerate(lyrics):
                for cx, word in line:
                    if lyric_start <= cx < end:
                        _append_word(nearest(cx), verse, word)
            result.rhythm[bar.index] = _rhythm(
                bar, xs, end, ink, bottom, g, result.meter_votes
            )
            known = result.rhythm[bar.index][2]
            layout["timing"].append([i + 1 for i in range(len(xs)) if i not in known])
            if (
                start == left
                and xs[0] - left < 2.3 * g
                and len(bar.beats[0].notes) == 1
            ):
                # A vertical TAB label may be mistaken for a digit. A nearby
                # pickup is also legal; retain both the note and the evidence.
                layout["head"] = [
                    bar.beats[0].notes[0].string,
                    bar.beats[0].notes[0].fret,
                ]
            if len(xs) > 16 and len(cuts) == 2:
                layout["flags"].append("DENSE_SINGLE_BAR")
        layout["count"] = len(layout["spans"])
        layout["flags"] = sorted(set(layout["flags"]))
        if on_progress:
            on_progress(
                index + 1,
                len(systems),
                f"本地 CPU 识别第 {index + 1}/{len(systems)} 行六线谱",
            )
        check_cancelled(cancel_event)
    heads = [r["head"] for r in result.layout if "head" in r]
    for row in result.layout:
        if "head" in row and heads.count(row["head"]) >= 3:
            row["flags"].append("REPEATED_LEFT_EDGE")
    beats = [beat for bar in result.bars for beat in bar.beats]
    notes = [n for beat in beats for n in beat.notes]
    crosses = [n for n in notes if n.source_symbol == "pluck_x"]
    arrows = sum(beat.strum != "none" for beat in beats)
    if tab_style == "numeric" or (
        tab_style == "auto"
        and not any(b.chord for b in beats)
        and len(crosses) + arrows < 0.3 * (len(notes) + arrows)
    ):
        for n in crosses:
            n.source_symbol = "dead_x"
            n.technique.dead_note = True
    result.detected_style = detect_style(result.bars, tab_style)
    return result
