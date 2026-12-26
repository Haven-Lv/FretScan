"""三格式导出测试（.gp / .gp5 / .musicxml），含 PyGuitarPro GBK 与 XML 回读验证。"""

from __future__ import annotations

import io
import zipfile
from xml.etree import ElementTree as ET

import guitarpro as gp
import pytest

from fretscan.exporters import export_gp5_bytes, export_gp7_bytes, export_musicxml_bytes
from fretscan.models.score import (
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


def _build_chinese_pop_and_technique_score() -> ScoreDocument:
    """构造同时包含中文元数据、歌词、变调夹、国内弹唱 × 拨弦、扫弦和指弹技巧的乐谱。"""
    return ScoreDocument(
        metadata=ScoreMetadata(
            title="晴天·测试版",
            subtitle="木吉他弹唱与指弹综合测试",
            artist="周杰伦",
            album="叶惠美",
            tabber="FretScan 测试",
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
                                notes=[
                                    TabNote(string=5, fret=0, source_symbol="pluck_x")
                                ],
                                lyric="故",
                            ),
                            Beat(
                                duration=DurationValue(base=8),
                                notes=[
                                    TabNote(string=3, fret=0, source_symbol="pluck_x")
                                ],
                                lyric="事",
                            ),
                            Beat(
                                duration=DurationValue(base=8),
                                notes=[
                                    TabNote(string=2, fret=0, source_symbol="pluck_x")
                                ],
                                lyric="的",
                            ),
                            Beat(
                                duration=DurationValue(base=8),
                                notes=[
                                    TabNote(string=1, fret=0, source_symbol="pluck_x")
                                ],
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


def test_export_gp7_structure():
    data = export_gp7_bytes(_build_chinese_pop_and_technique_score())
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        assert archive.testzip() is None
        root = ET.fromstring(archive.read("Content/score.gpif"))
    assert root.findtext("Score/Title") == "晴天·测试版"
    assert root.findtext("Score/Artist") == "周杰伦"
    assert root.findtext("MasterTrack/Automations/Automation/Value").split()[0] == "76"
    assert root.findtext(".//Staff/Properties/Property[@name='CapoFret']/Fret") == "2"
    assert len(root.findall("MasterBars/MasterBar")) == 2
    beat = root.find("Beats/Beat")
    chord_id = beat.findtext("Chord")
    assert chord_id is not None and chord_id.isdigit()
    items = root.findall(
        ".//Property[@name='DiagramCollection']/Items/Item"
    )
    by_id = {it.attrib["id"]: it for it in items}
    assert all(cid.isdigit() for cid in by_id)
    assert by_id[chord_id].attrib["name"] == "C"
    # 和弦语义元数据应反映真实根音与低音，不再写死为 C 大三和弦
    bm_item = next(it for it in items if it.attrib["name"] == "Bm")
    assert bm_item.find("Chord/KeyNote").attrib == {"step": "B", "accidental": "Natural"}
    assert bm_item.find("Chord/Degree[@interval='Third']").attrib["alteration"] == "Minor"
    gb_item = next(it for it in items if it.attrib["name"] == "G/B")
    assert gb_item.find("Chord/KeyNote").attrib == {"step": "G", "accidental": "Natural"}
    assert gb_item.find("Chord/BassNote").attrib == {"step": "B", "accidental": "Natural"}
    assert beat.findtext("Lyrics/Line") == "故"
    note_id = beat.findtext("Notes").split()[0]
    note = root.find(f"Notes/Note[@id='{note_id}']")
    assert note.findtext("Properties/Property[@name='Fret']/Fret") == "3"
    assert note.findtext("Properties/Property[@name='Midi']/Number") == "50"
    assert root.find("Notes/Note/Properties/Property[@name='Muted']/Enable") is not None
    assert root.find("Beats")[-1].find("Notes") is None


def test_export_gp5_gbk_roundtrip_pyguitarpro():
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

    assert len(parsed_gp.tracks[0].measures) == 2


def test_export_musicxml_structure():
    score = _build_chinese_pop_and_technique_score()
    xml_bytes = export_musicxml_bytes(score)
    root = ET.fromstring(xml_bytes)
    assert root.tag == "score-partwise"
    assert root.findtext("./work/work-title") == "晴天·测试版"
    assert root.findtext(".//capo") == "2"

    assert len(root.findall("part/measure")) == 2
    assert root.findtext(".//technical/fret") == "3"
    assert root.findtext(".//lyric/text") == "故"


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
        track.findtext(
            "./InstrumentSet/Elements/Element/Articulations/Articulation/Noteheads"
        )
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
    assert diagram.find("./Property[@name='ShowDiagram']").attrib.get("value") == "true"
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


def test_export_directions_volta_staccato_lyrics_offset_and_multivoicing():
    doc = ScoreDocument(
        metadata=ScoreMetadata(title="曲式测试", artist="测试", tempo=72),
        chords={
            "G": ChordDiagram(name="G", frets=[3, 2, 0, 0, 3, 3], source="manual"),
        },
        tracks=[
            Track(
                bars=[
                    # 第 1 小节：纯器乐前奏（无歌词），简化 G 指法 + Segno
                    Bar(
                        index=0,
                        directions=["Segno"],
                        beats=[
                            Beat(
                                chord="G",
                                chord_diagram=ChordDiagram(
                                    name="G", frets=[3, 0, 0, 0, 3, 0], source="manual"
                                ),
                                duration=DurationValue(base=1),
                                notes=[
                                    TabNote(
                                        string=6,
                                        fret=3,
                                        technique=NoteTechnique(staccato=True),
                                    )
                                ],
                            )
                        ],
                    ),
                    # 第 2 小节：一房子 + ToCoda + 完整 G 指法 + 歌词从此处开始
                    Bar(
                        index=1,
                        volta=[1],
                        directions=["ToCoda"],
                        repeat_end=2,
                        beats=[
                            Beat(
                                chord="G",
                                duration=DurationValue(base=2),
                                strum="down",
                                lyric="晴",
                            ),
                            Beat(
                                duration=DurationValue(base=2),
                                strum="up",
                                lyric="天",
                            ),
                        ],
                    ),
                    # 第 3 小节：二房子 + Coda + DSAlCoda
                    Bar(
                        index=2,
                        volta=[2],
                        directions=["Coda", "DSAlCoda"],
                        beats=[
                            Beat(
                                duration=DurationValue(base=1),
                                strum="down",
                                lyric="好",
                            )
                        ],
                    ),
                ]
            )
        ],
    )

    # 1. GP7 验证
    gp7_bytes = export_gp7_bytes(doc)
    with zipfile.ZipFile(io.BytesIO(gp7_bytes)) as zf:
        root = ET.fromstring(zf.read("Content/score.gpif"))
    mbs = root.findall("MasterBars/MasterBar")
    assert mbs[0].findtext("Directions/Target") == "Segno"
    assert mbs[1].findtext("AlternateEndings") == "1"
    assert mbs[1].findtext("Directions/Jump") == "DaCoda"
    assert mbs[2].findtext("AlternateEndings") == "2"
    assert mbs[2].findtext("Directions/Target") == "Coda"
    assert mbs[2].findtext("Directions/Jump") == "DaSegnoAlCoda"
    assert root.findtext("Notes/Note/Accent") == "1"
    assert root.findtext("Tracks/Track/Lyrics/Line/Offset") == "1"
    assert root.findtext("Tracks/Track/Lyrics/Line/Text") == "晴 天 好"
    # 多把位同名和弦使用 0-based 整数 ID 区分，显示名保持原和弦名 "G"
    items = root.findall(
        ".//Property[@name='DiagramCollection']/Items/Item"
    )
    assert len(items) == 2
    assert {it.attrib["name"] for it in items} == {"G"}
    assert [it.attrib["id"] for it in items] == ["0", "1"]
    beat_chord_ids = [
        b.findtext("Chord") for b in root.findall("Beats/Beat") if b.find("Chord") is not None
    ]
    assert beat_chord_ids == ["1", "0"]

    # 2. GP5 验证
    gp5_bytes = export_gp5_bytes(doc)
    parsed = gp.parse(io.BytesIO(gp5_bytes), encoding="gbk")
    assert parsed.tracks[0].measures[0].voices[0].beats[0].notes[0].effect.staccato
    assert parsed.measureHeaders[1].repeatAlternative == 1
    assert parsed.measureHeaders[2].repeatAlternative == 2
    assert parsed.measureHeaders[0].direction.name == "Segno"
    assert parsed.measureHeaders[1].fromDirection.name == "Da Coda"
    assert parsed.measureHeaders[2].direction.name == "Coda"
    assert parsed.measureHeaders[2].fromDirection.name == "Da Segno al Coda"

    # 3. MusicXML 验证
    xml_root = ET.fromstring(export_musicxml_bytes(doc))
    measures = xml_root.findall("part/measure")
    assert measures[0].find(".//direction-type/segno") is not None
    assert measures[0].find(".//notations/articulations/staccato") is not None
    assert measures[1].find("barline[@location='left']/ending").attrib["number"] == "1"
    assert measures[2].find(".//direction-type/coda") is not None
    words = [w.text for w in measures[2].findall(".//direction-type/words")]
    assert "D.S. al Coda" in words


def test_gp7_multitrack_part_configuration_and_hopo_boundary():
    import base64
    import struct
    from fretscan.exporters.gp7_writer import _build_part_configuration

    assert _build_part_configuration(1) == base64.b64decode(
        "AAAAAgAAAAABAwAAAAABAwAAAAE="
    )
    doc = ScoreDocument(
        metadata=ScoreMetadata(title="多轨测试", tempo=90),
        tracks=[
            Track(
                name="主音",
                bars=[
                    Bar(
                        index=0,
                        beats=[
                            Beat(
                                chord="Em7",
                                duration=DurationValue(base=4),
                                notes=[
                                    TabNote(
                                        string=4,
                                        fret=2,
                                        technique=NoteTechnique(hammer_on=True),
                                    )
                                ],
                            ),
                            Beat(duration=DurationValue(base=4), is_rest=True),
                            Beat(
                                duration=DurationValue(base=2),
                                notes=[TabNote(string=4, fret=4)],
                            ),
                        ],
                    )
                ],
            ),
            Track(
                name="节奏",
                bars=[
                    Bar(
                        index=0,
                        beats=[
                            Beat(
                                chord="G",
                                duration=DurationValue(base=1),
                                strum="down",
                            )
                        ],
                    )
                ],
            ),
        ],
    )
    gp7_bytes = export_gp7_bytes(doc)
    # 导出不得污染原始对象上的和弦名称
    assert doc.tracks[0].bars[0].beats[0].chord == "Em7"
    with zipfile.ZipFile(io.BytesIO(gp7_bytes)) as zf:
        root = ET.fromstring(zf.read("Content/score.gpif"))
        pc = zf.read("Content/PartConfiguration")
    assert struct.unpack_from(">I", pc, 0)[0] == 3
    assert struct.unpack_from(">I", pc, 5)[0] == 2
    # 中间隔了休止符，击弦不应误连到后续拍位
    assert root.find("./Notes/Note/Properties/Property[@name='HopoOrigin']") is not None
    assert (
        root.find("./Notes/Note/Properties/Property[@name='HopoDestination']") is None
    )
