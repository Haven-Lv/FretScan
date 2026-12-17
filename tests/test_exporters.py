"""三格式导出测试（.gp / .gp5 / .musicxml），含 PyGuitarPro GBK 与 alphaTab 回读验证。"""

from __future__ import annotations

import io
import json
import shutil
import subprocess
from pathlib import Path
from xml.etree import ElementTree as ET

import guitarpro as gp
import pytest

from tabforge.exporters import export_gp5_bytes, export_gp7_bytes, export_musicxml_bytes
from tabforge.models.score import (
    Bar,
    Beat,
    ChordDiagram,
    DurationValue,
    NoteTechnique,
    ScoreDocument,
    ScoreMetadata,
    TabNote,
    Track,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ALPHATAB_JS = PROJECT_ROOT / "tabforge" / "static" / "vendor" / "alphatab" / "alphaTab.min.js"


def _build_chinese_pop_and_technique_score() -> ScoreDocument:
    """构造同时包含中文元数据、歌词、变调夹、国内弹唱 × 拨弦、扫弦和指弹技巧的乐谱。"""
    return ScoreDocument(
        metadata=ScoreMetadata(
            title="晴天·测试版",
            subtitle="木吉他弹唱与指弹综合测试",
            artist="周杰伦",
            album="叶惠美",
            tabber="TabForge 测试",
            tempo=76,
            key_signature="G",
            original_key="A",
            tab_style="mixed",
            notices="中文备注：变调夹夹2品",
        ),
        chords={
            "Bm": ChordDiagram(
                name="Bm",
                frets=[None, 2, 4, 4, 3, 2],
                base_fret=2,
                barres=[2],
                source="diagram",
            )
        },
        tracks=[
            Track(
                name="民谣吉他",
                instrument_program=25,
                string_count=6,
                tuning=[64, 59, 55, 50, 45, 40],
                capo=2,
                bars=[
                    # 第1小节：国内弹唱谱 C 和弦 × 拨弦 + 中文歌词
                    Bar(
                        index=0,
                        section="主歌",
                        repeat_start=True,
                        beats=[
                            Beat(
                                chord="C",
                                duration=DurationValue(base=8),
                                notes=[TabNote(string=5, fret=0, source_symbol="pluck_x")],
                                lyric="故",
                            ),
                            Beat(
                                duration=DurationValue(base=8),
                                notes=[TabNote(string=3, fret=0, source_symbol="pluck_x")],
                                lyric="事",
                            ),
                            Beat(
                                duration=DurationValue(base=8),
                                notes=[TabNote(string=2, fret=0, source_symbol="pluck_x")],
                                lyric="的",
                            ),
                            Beat(
                                duration=DurationValue(base=8),
                                notes=[TabNote(string=1, fret=0, source_symbol="pluck_x")],
                                lyric="小",
                            ),
                            Beat(
                                chord="G/B",
                                duration=DurationValue(base=4),
                                strum="down",
                                lyric="黄",
                            ),
                            Beat(
                                duration=DurationValue(base=4),
                                strum="up",
                                lyric="花",
                            ),
                        ],
                    ),
                    # 第2小节：数字指弹技巧（击弦、滑音、推弦、揉弦、闷音、附点、三连音）
                    Bar(
                        index=1,
                        repeat_end=2,
                        beats=[
                            Beat(
                                chord="Bm",
                                duration=DurationValue(base=8),
                                notes=[
                                    TabNote(
                                        string=2,
                                        fret=3,
                                        technique=NoteTechnique(hammer_on=True),
                                    )
                                ],
                            ),
                            Beat(
                                duration=DurationValue(base=8),
                                notes=[
                                    TabNote(
                                        string=2,
                                        fret=5,
                                        technique=NoteTechnique(slide="legato"),
                                    )
                                ],
                            ),
                            Beat(
                                duration=DurationValue(base=4),
                                notes=[
                                    TabNote(
                                        string=1,
                                        fret=7,
                                        technique=NoteTechnique(
                                            bend_semitones=2.0, vibrato=True
                                        ),
                                    )
                                ],
                            ),
                            Beat(
                                duration=DurationValue(base=4),
                                notes=[
                                    TabNote(
                                        string=6,
                                        fret=0,
                                        source_symbol="dead_x",
                                        technique=NoteTechnique(dead_note=True),
                                    )
                                ],
                            ),
                            Beat(
                                duration=DurationValue(base=4),
                                is_rest=True,
                            ),
                        ],
                    ),
                ],
            )
        ],
    )


def _parse_with_alphatab(raw_bytes: bytes) -> dict:
    assert shutil.which("node"), "需要本机 Node.js 用于 alphaTab 校验"
    assert ALPHATAB_JS.exists(), f"未找到离线 alphaTab: {ALPHATAB_JS}"
    script = f"""
const fs = require("fs");
const at = require({json.dumps(str(ALPHATAB_JS))});
const buf = new Uint8Array(fs.readFileSync(0));
const score = at.importer.ScoreLoader.loadScoreFromBytes(buf, new at.Settings());
const track = score.tracks[0];
const staff = track.staves[0];
const bar0 = staff.bars[0];
const bar1 = staff.bars[1];
const out = {{
  title: score.title,
  artist: score.artist,
  tempo: score.tempo,
  capo: staff.capo,
  tuning: staff.tuning,
  barCount: score.masterBars.length,
  bar0Beats: bar0.voices[0].beats.map(b => ({{
    chord: b.chord ? b.chord.name : null,
    lyrics: b.lyrics,
    notes: b.notes.map(n => [n.string, n.fret, n.realValue]),
  }})),
  bar1Beats: bar1.voices[0].beats.map(b => ({{
    isRest: b.isRest,
    notes: b.notes.map(n => [n.string, n.fret, n.isDead]),
  }})),
}};
console.log(JSON.stringify(out));
"""
    proc = subprocess.run(
        ["node", "-e", script],
        input=raw_bytes,
        capture_output=True,
        check=True,
    )
    return json.loads(proc.stdout.decode("utf-8"))


def test_export_gp7_roundtrip_with_alphatab():
    score = _build_chinese_pop_and_technique_score()
    gp_bytes = export_gp7_bytes(score)
    assert len(gp_bytes) > 500

    parsed = _parse_with_alphatab(gp_bytes)
    assert parsed["title"] == "晴天·测试版"
    assert parsed["artist"] == "周杰伦"
    assert parsed["tempo"] == 76
    assert parsed["capo"] == 2
    assert parsed["barCount"] == 2
    # 第一拍 C 和弦 5 弦 × 解析为 3 品，MIDI = 45(A2) + 2(capo) + 3(fret) = 50
    first_beat = parsed["bar0Beats"][0]
    assert first_beat["chord"] == "C"
    assert first_beat["lyrics"] == ["故"]
    assert first_beat["notes"][0][1] == 3
    assert first_beat["notes"][0][2] == 50
    # 第2小节含闷音和休止
    assert parsed["bar1Beats"][3]["notes"][0][2] is True
    assert parsed["bar1Beats"][4]["isRest"] is True


def test_export_gp5_gbk_roundtrip_pyguitarpro_and_alphatab():
    score = _build_chinese_pop_and_technique_score()
    gp5_bytes = export_gp5_bytes(score)
    assert len(gp5_bytes) > 300

    # 1. PyGuitarPro 用 GBK 回读验证中文完整保留
    parsed_gp = gp.parse(io.BytesIO(gp5_bytes), encoding="gbk")
    assert parsed_gp.title == "晴天·测试版"
    assert parsed_gp.artist == "周杰伦"
    assert parsed_gp.tempo == 76
    assert parsed_gp.tracks[0].offset == 2
    assert "故 事 的 小 黄 花" in parsed_gp.lyrics.lines[0].lyrics
    first_note = parsed_gp.tracks[0].measures[0].voices[0].beats[0].notes[0]
    assert first_note.string == 5
    assert first_note.value == 3

    # 2. alphaTab 回读验证 GP5 二进制结构合法
    parsed_at = _parse_with_alphatab(gp5_bytes)
    assert parsed_at["tempo"] == 76
    assert parsed_at["capo"] == 2
    assert parsed_at["barCount"] == 2
    assert parsed_at["bar0Beats"][0]["notes"][0][1] == 3


def test_export_musicxml_roundtrip_with_alphatab():
    score = _build_chinese_pop_and_technique_score()
    xml_bytes = export_musicxml_bytes(score)
    root = ET.fromstring(xml_bytes)
    assert root.tag == "score-partwise"
    assert root.findtext("./work/work-title") == "晴天·测试版"
    assert root.findtext(".//capo") == "2"

    parsed = _parse_with_alphatab(xml_bytes)
    assert parsed["title"] == "晴天·测试版"
    assert parsed["capo"] == 2
    assert parsed["barCount"] == 2
    assert parsed["bar0Beats"][0]["notes"][0][1] == 3
    assert parsed["bar0Beats"][0]["lyrics"] == ["故"]


def test_gp5_rejects_8_string_gracefully():
    doc = ScoreDocument(
        tracks=[
            Track(
                string_count=8,
                tuning=[64, 59, 55, 50, 45, 40, 35, 30],
                bars=[Bar(index=0)],
            )
        ]
    )
    with pytest.raises(ValueError, match="GP5"):
        export_gp5_bytes(doc)
    # GP7 与 MusicXML 应正常支持 8 弦
    assert len(export_gp7_bytes(doc)) > 200
    assert b"score-partwise" in export_musicxml_bytes(doc)


def test_export_gp7_has_real_gp8_instrument_set_tuning_and_chord_display():
    import struct
    import zipfile

    score = _build_chinese_pop_and_technique_score()
    score.tracks[0].bars[0].beats[0].strum = "arpeggio_down"
    gp_bytes = export_gp7_bytes(score)
    with zipfile.ZipFile(io.BytesIO(gp_bytes)) as zf:
        root = ET.fromstring(zf.read("Content/score.gpif"))
        bss = zf.read("Content/BinaryStylesheet")

    assert root.findtext("./Encoding/EncodingDescription") == "GP8"
    track = root.find("./Tracks/Track")
    assert track is not None
    assert track.findtext("./InstrumentSet/Type") == "steelGuitar"
    assert (
        track.findtext("./InstrumentSet/Elements/Element/Articulations/Articulation/Noteheads")
        == "noteheadBlack noteheadHalf noteheadWhole"
    )
    assert track.findtext("./AudioEngineState") == "MIDI"
    assert track.findtext("./PlayingStyle") == "StringedPick"
    tuning = track.find("./Staves/Staff/Properties/Property[@name='Tuning']")
    assert tuning is not None
    assert tuning.findtext("./Instrument") == "Guitar"
    assert tuning.findtext("./Pitches") == "40 45 50 55 59 64"
    diagram = track.find(
        "./Staves/Staff/Properties/Property[@name='DiagramCollection']/Items/Item/Diagram"
    )
    assert diagram is not None
    assert (
        diagram.find("./Property[@name='ShowDiagram']").attrib.get("value") == "true"
    )
    assert diagram.find("./Property[@name='ShowName']").attrib.get("value") == "true"
    assert root.findtext("./Notes/Note/InstrumentArticulation") == "0"
    assert root.findtext("./Beats/Beat/Arpeggio") == "Down"

    # BinaryStylesheet 应启用 System/drawChordInScore = True
    pos = 4
    count = struct.unpack_from(">I", bss, 0)[0]
    flags = {}
    for _ in range(count):
        klen = bss[pos]
        pos += 1
        key = bss[pos : pos + klen].decode("ascii")
        pos += klen
        kind = bss[pos]
        pos += 1
        if kind == 0:
            flags[key] = bool(bss[pos])
            pos += 1
        else:
            flags[key] = struct.unpack_from(">i", bss, pos)[0]
            pos += 4
    assert flags.get("System/drawChordInScore") is True
    assert flags.get("Global/DrawChords") is True
