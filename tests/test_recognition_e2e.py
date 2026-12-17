"""多样化输入端到端识谱与三格式导出集成测试。"""

from __future__ import annotations

import io
import json
import subprocess
from pathlib import Path

import guitarpro as gp

from tabforge.exporters import export_gp5_bytes, export_gp7_bytes, export_musicxml_bytes
from tabforge.recognition import recognize_documents
from tests.fixtures_generator import (
    make_chinese_pop_tab_png,
    make_numeric_tab_png,
    make_vector_staff_plus_tab_pdf,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ALPHATAB_JS = PROJECT_ROOT / "tabforge" / "static" / "vendor" / "alphatab" / "alphaTab.min.js"


def _alphatab_bar_count(raw_bytes: bytes) -> int:
    script = f"""
const fs = require("fs");
const at = require({json.dumps(str(ALPHATAB_JS))});
const score = at.importer.ScoreLoader.loadScoreFromBytes(new Uint8Array(fs.readFileSync(0)), new at.Settings());
console.log(score.masterBars.length);
"""
    proc = subprocess.run(["node", "-e", script], input=raw_bytes, capture_output=True, check=True)
    return int(proc.stdout.decode().strip())


def test_vector_pdf_skips_5line_staff_and_reads_tab_and_lyrics():
    pdf_bytes = make_vector_staff_plus_tab_pdf()
    out = recognize_documents([("五线配六线.pdf", pdf_bytes)])

    assert out.pages[0].source_type == "pdf_vector"
    assert out.summary["bar_count"] == 2
    assert out.score.tracks[0].capo == 3
    assert out.score.metadata.tempo == 84

    bar0 = out.score.tracks[0].bars[0]
    bar1 = out.score.tracks[0].bars[1]
    assert [b.notes[0].fret for b in bar0.beats] == [0, 2, 2, 1]
    assert "".join(b.lyric for b in bar0.beats) == "夜空最亮"
    # 第 2 小节是 C 和弦的 × 拨弦：5弦3品、3弦0品、2弦1品、1弦0品
    assert [b.notes[0].fret for b in bar1.beats] == [3, 0, 1, 0]
    assert "".join(b.lyric for b in bar1.beats) == "的星光啊"

    # 三格式导出全部可被 alphaTab / PyGuitarPro 回读
    gp7 = export_gp7_bytes(out.score)
    gp5 = export_gp5_bytes(out.score)
    mxml = export_musicxml_bytes(out.score)
    assert _alphatab_bar_count(gp7) == 2
    assert _alphatab_bar_count(gp5) == 2
    assert _alphatab_bar_count(mxml) == 2


def test_raster_numeric_tab_and_skewed_photo():
    clean_png = make_numeric_tab_png()
    out = recognize_documents([("指弹.png", clean_png)], tab_style="numeric")
    assert out.summary["bar_count"] == 2
    assert out.score.tracks[0].bars[0].beats[0].notes[0].fret == 0
    # 含两位品位 12 识别
    bar0_frets = [n.fret for b in out.score.tracks[0].bars[0].beats for n in b.notes]
    assert 12 in bar0_frets

    # 倾斜 + 不均匀光照模拟手机拍照
    photo_png = make_numeric_tab_png(skew_deg=2.2, uneven_lighting=True)
    out_photo = recognize_documents([("拍照谱.png", photo_png)], tab_style="numeric")
    assert abs(out_photo.pages[0].deskew_angle) > 1.5
    assert out_photo.summary["bar_count"] == 2


def test_raster_chinese_pop_tab_x_chords_lyrics_and_strum():
    pop_png = make_chinese_pop_tab_png()
    out = recognize_documents([("弹唱.png", pop_png)], tab_style="auto")

    assert out.summary["bar_count"] == 2
    assert out.score.tracks[0].capo == 2
    assert out.score.metadata.tab_style == "pop_strum"

    bar0 = out.score.tracks[0].bars[0]
    bar1 = out.score.tracks[0].bars[1]
    # C 和弦 × 拨弦：5弦->3品, 3弦->0品, 2弦->1品, 1弦->0品
    assert [b.notes[0].fret for b in bar0.beats] == [3, 0, 1, 0]
    assert "".join(b.lyric for b in bar0.beats) == "风吹过街"
    # G 和弦小节含下扫箭头
    assert any(b.strum != "none" for b in bar1.beats)
    assert "C" in out.score.chords

    # 中文 GBK .gp5 回读验证
    gp5_bytes = export_gp5_bytes(out.score)
    parsed = gp.parse(io.BytesIO(gp5_bytes), encoding="gbk")
    assert parsed.tracks[0].offset == 2
    assert "风" in parsed.lyrics.lines[0].lyrics


def test_multipage_image_stitching_into_single_song():
    img1 = make_numeric_tab_png()
    img2 = make_chinese_pop_tab_png()
    out = recognize_documents([("第1页.png", img1), ("第2页.png", img2)])

    assert out.summary["page_count"] == 2
    assert len(out.score.tracks) == 1
    assert out.summary["bar_count"] == 4
    assert [b.index for b in out.score.tracks[0].bars] == [0, 1, 2, 3]
    assert out.score.metadata.tab_style == "mixed"

    gp7_bytes = export_gp7_bytes(out.score)
    assert _alphatab_bar_count(gp7_bytes) == 4
