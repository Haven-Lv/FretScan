"""合成多样化吉他谱测试样本（纯数字谱、国内弹唱谱、倾斜暗影拍照图、矢量 PDF）。"""

from __future__ import annotations

from io import BytesIO

import cv2
import numpy as np
import pymupdf as fitz
from PIL import Image, ImageDraw, ImageFont


def _chinese_font(size: int) -> ImageFont.FreeTypeFont:
    data = fitz.Font("china-s").buffer
    return ImageFont.truetype(BytesIO(data), size)


def _pil_to_png_bytes(img: Image.Image) -> bytes:
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def make_numeric_tab_png(*, skew_deg: float = 0.0, uneven_lighting: bool = False) -> bytes:
    """生成清晰数字六线谱 PNG（含两位品位、符杆连杠、页眉标题/速度/拍号）。"""
    w, h = 1520, 620
    img = Image.new("RGB", (w, h), "white")
    draw = ImageDraw.Draw(img)
    f_title = _chinese_font(40)
    f_meta = _chinese_font(24)
    f_num = _chinese_font(28)

    draw.text((760, 48), "指弹练习曲", font=f_title, anchor="mm", fill="#111111")
    draw.text((760, 96), "作者: 测试吉他手    速度 = 92    4/4    变调夹 0 品", font=f_meta, anchor="mm", fill="#222222")

    left, right = 90, 1430
    top, gap = 210, 32
    ys = [top + i * gap for i in range(6)]
    bottom = ys[-1]

    for y in ys:
        draw.line((left, y, right, y), fill="#111111", width=2)

    mid = (left + right) // 2
    for bx in (left, mid, right):
        draw.line((bx, top, bx, bottom), fill="#111111", width=3)

    # 第 1 小节：4 个四分音符（品位 0, 2, 3, 12）
    bar1_notes = [
        (left + 120, 5, "0"),
        (left + 260, 4, "2"),
        (left + 400, 3, "3"),
        (left + 540, 1, "12"),
    ]
    for cx, s, txt in bar1_notes:
        cy = ys[s - 1]
        pad_w = 24 if len(txt) == 2 else 16
        draw.rectangle((cx - pad_w, cy - 15, cx + pad_w, cy + 15), fill="white")
        draw.text((cx, cy), txt, font=f_num, anchor="mm", fill="#111111")
        # 四分音符符杆
        draw.line((cx, bottom + 14, cx, bottom + 68), fill="#111111", width=3)

    # 第 2 小节：4 个八分音符（连 1 条横杠）+ 2 个四分音符
    bar2_notes = [
        (mid + 90, 6, "3"),
        (mid + 190, 5, "2"),
        (mid + 290, 4, "0"),
        (mid + 390, 3, "0"),
        (mid + 500, 2, "3"),
        (mid + 600, 1, "3"),
    ]
    for idx, (cx, s, txt) in enumerate(bar2_notes):
        cy = ys[s - 1]
        draw.rectangle((cx - 16, cy - 15, cx + 16, cy + 15), fill="white")
        draw.text((cx, cy), txt, font=f_num, anchor="mm", fill="#111111")
        draw.line((cx, bottom + 14, cx, bottom + 68), fill="#111111", width=3)
    # 连杠：前 4 拍八分音符
    draw.line((mid + 90, bottom + 68, mid + 390, bottom + 68), fill="#111111", width=5)

    bgr = cv2.cvtColor(np.asarray(img), cv2.COLOR_RGB2BGR)
    if uneven_lighting:
        yy, xx = np.indices((h, w), dtype=np.float32)
        shade = 0.72 + 0.28 * (xx / w) - 0.14 * (yy / h)
        bgr = np.clip(bgr.astype(np.float32) * shade[..., None], 0, 255).astype(np.uint8)
    if skew_deg:
        mat = cv2.getRotationMatrix2D((w / 2, h / 2), skew_deg, 1.0)
        bgr = cv2.warpAffine(bgr, mat, (w, h), borderValue=(255, 255, 255))
    ok, buf = cv2.imencode(".png", bgr)
    assert ok
    return buf.tobytes()


def make_chinese_pop_tab_png() -> bytes:
    """生成国内流行弹唱六线谱 PNG（含变调夹中文描述、C/G 和弦名、和弦图、× 拨弦、扫弦箭头与中文歌词）。"""
    w, h = 1560, 740
    img = Image.new("RGB", (w, h), "white")
    draw = ImageDraw.Draw(img)
    f_title = _chinese_font(42)
    f_meta = _chinese_font(24)
    f_chord = _chinese_font(30)
    f_sym = _chinese_font(32)
    f_lyric = _chinese_font(26)

    draw.text((780, 48), "青春民谣弹唱", font=f_title, anchor="mm", fill="#111111")
    draw.text((780, 96), "演唱: 小明    变调夹夹二品    4/4    BPM 78", font=f_meta, anchor="mm", fill="#222222")

    left, right = 90, 1470
    top, gap = 330, 32
    ys = [top + i * gap for i in range(6)]
    bottom = ys[-1]

    for y in ys:
        draw.line((left, y, right, y), fill="#111111", width=2)
    mid = (left + right) // 2
    for bx in (left, mid, right):
        draw.line((bx, top, bx, bottom), fill="#111111", width=3)

    # 绘制 C 和弦名与 6x4 和弦指法图（x 3 2 0 1 0）
    gx0, gy0, dx, dy = left + 55, 195, 16, 20
    draw.text((gx0 + 2.5 * dx, gy0 - 30), "C", font=f_chord, anchor="mm", fill="#111111")
    for i in range(6):
        draw.line((gx0 + i * dx, gy0, gx0 + i * dx, gy0 + 4 * dy), fill="#111111", width=2)
    for j in range(5):
        draw.line((gx0, gy0 + j * dy, gx0 + 5 * dx, gy0 + j * dy), fill="#111111", width=3 if j == 0 else 2)
    # 6 弦顶部画 x 禁弹标记
    draw.line((gx0 - 5, gy0 - 14, gx0 + 5, gy0 - 4), fill="#111111", width=2)
    draw.line((gx0 + 5, gy0 - 14, gx0 - 5, gy0 - 4), fill="#111111", width=2)
    # C 和弦指法圆点：(5弦3品), (4弦2品), (2弦1品) -> 网格列索引 1, 2, 4
    for col, fret in ((1, 3), (2, 2), (4, 1)):
        cx = gx0 + col * dx
        cy = gy0 + int((fret - 0.5) * dy)
        draw.ellipse((cx - 5, cy - 5, cx + 5, cy + 5), fill="#111111")

    # 第 2 小节上方标 G 和弦名
    draw.text((mid + 100, 275), "G", font=f_chord, anchor="mm", fill="#111111")

    # 第 1 小节：4 拍 × 拨弦 + 中文歌词（风 吹 过 街）
    bar1_beats = [
        (left + 120, 5, "风"),
        (left + 270, 3, "吹"),
        (left + 420, 2, "过"),
        (left + 570, 1, "街"),
    ]
    for cx, s, ch in bar1_beats:
        cy = ys[s - 1]
        draw.rectangle((cx - 16, cy - 15, cx + 16, cy + 15), fill="white")
        # 清晰斜交叉 ×
        draw.line((cx - 10, cy - 10, cx + 10, cy + 10), fill="#111111", width=3)
        draw.line((cx + 10, cy - 10, cx - 10, cy + 10), fill="#111111", width=3)
        draw.line((cx, bottom + 14, cx, bottom + 68), fill="#111111", width=3)
        draw.text((cx, bottom + 110), ch, font=f_lyric, anchor="mm", fill="#111111")

    # 第 2 小节：2 拍 × 拨弦 + 1 拍下扫箭头 + 1 拍 × 拨弦 + 中文歌词（角 的 晚 霞）
    bar2_beats = [
        (mid + 110, 6, "角", False),
        (mid + 260, 3, "的", False),
        (mid + 410, 0, "晚", True),
        (mid + 560, 1, "霞", False),
    ]
    for cx, s, ch, is_strum in bar2_beats:
        if is_strum:
            # 跨弦下扫箭头（底部箭头更宽）
            draw.line((cx, top + 12, cx, bottom - 12), fill="#111111", width=4)
            draw.polygon([(cx, bottom - 4), (cx - 11, bottom - 24), (cx + 11, bottom - 24)], fill="#111111")
        else:
            cy = ys[s - 1]
            draw.rectangle((cx - 16, cy - 15, cx + 16, cy + 15), fill="white")
            draw.line((cx - 10, cy - 10, cx + 10, cy + 10), fill="#111111", width=3)
            draw.line((cx + 10, cy - 10, cx - 10, cy + 10), fill="#111111", width=3)
        draw.line((cx, bottom + 14, cx, bottom + 68), fill="#111111", width=3)
        draw.text((cx, bottom + 110), ch, font=f_lyric, anchor="mm", fill="#111111")

    return _pil_to_png_bytes(img)


def make_vector_staff_plus_tab_pdf() -> bytes:
    """生成带「上方 5 线五线谱 + 下方 6 线吉他谱」的矢量 PDF，验证跳过五线谱并精准读取六线谱。"""
    doc = fitz.open()
    page = doc.new_page(width=620, height=440)

    page.insert_text((230, 42), "矢量五线配六线测试", fontsize=18, fontname="china-s")
    page.insert_text((210, 66), "Capo 3   BPM 84   4/4", fontsize=11)

    # 上方 5 线五线谱（必须被跳过！）
    for k in range(5):
        y = 110 + k * 8
        page.draw_line((40, y), (580, y), width=0.8)

    # 下方 6 线吉他谱
    tab_top, gap = 210, 12
    ys = [tab_top + k * gap for k in range(6)]
    tab_bottom = ys[-1]
    for y in ys:
        page.draw_line((40, y), (580, y), width=0.8)
    for bx in (40, 310, 580):
        page.draw_line((bx, tab_top), (bx, tab_bottom), width=1.2)

    # 和弦与音符
    page.insert_text((95, 194), "Am", fontsize=12)
    for cx, s, val, ch in ((100, 5, "0", "夜"), (160, 4, "2", "空"), (220, 3, "2", "最"), (270, 2, "1", "亮")):
        page.insert_text((cx - 3, ys[s - 1] + 4), val, fontsize=11)
        page.draw_line((cx, tab_bottom + 4), (cx, tab_bottom + 26), width=1.0)
        page.insert_text((cx - 5, tab_bottom + 46), ch, fontsize=11, fontname="china-s")

    page.insert_text((365, 194), "C", fontsize=12)
    for cx, s, val, ch in ((370, 5, "×", "的"), (430, 3, "×", "星"), (490, 2, "×", "光"), (545, 1, "×", "啊")):
        page.insert_text((cx - 3, ys[s - 1] + 4), val, fontsize=11)
        page.draw_line((cx, tab_bottom + 4), (cx, tab_bottom + 26), width=1.0)
        page.insert_text((cx - 5, tab_bottom + 46), ch, fontsize=11, fontname="china-s")

    data = doc.tobytes()
    doc.close()
    return data
