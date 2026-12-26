import json
import sys

import numpy as np
import pytest


from fretscan.__main__ import main
from fretscan.formats import EXPORTERS
from fretscan.models.ai_format import (
    ai_dict_to_score,
    load_score_from_json,
    review_issues,
    score_to_ai_dict,
    score_to_ai_json,
)
from fretscan.models.score import BarWarning
from fretscan.recognition import raster_pipeline as r
from fretscan.recognition.pdf_vector import parse_metadata_from_lines
from fretscan.recognition.preprocess import load_inputs
from tests.fixtures_generator import make_numeric_tab_png


def test_roundtrip_and_recompute():
    data = {
        "chords": {"C": "x32010", "B": [None, 10, 12, 12, 11, 10]},
        "bars": [
            {
                "section": "前奏",
                "meter": "6/8",
                "beats": [
                    {"d": "8.", "chord": "C", "n": {"string": 5, "fret": "x"}},
                    {"d": 8, "strum": "arpeggio_up"},
                    {
                        "d": "8/3:2",
                        "chord": "C",
                        "frets": "x32013",
                        "n": [[1, "x"], [2, "X"], [3, 3, "h p s ~ pm b1 tie ghost st"]],
                    },
                    {"d": "16../5:4", "rest": True},
                    {
                        "d": "4",
                        "chord": "B",
                        "frets": [None, 10, 12, 12, 11, 10],
                        "base_fret": 10,
                        "barres": [10],
                        "dynamic": "mp",
                        "text": "轻",
                        "lyric": "从",
                    },
                ],
            }
        ],
    }
    score = ai_dict_to_score(data)
    score.warnings = [
        BarWarning(code="GLOBAL", message="全谱"),
        BarWarning(code="SKIP", severity="info", message=""),
    ]
    text = score_to_ai_json(score)
    assert not any(
        f'"{k}"' in text for k in ("id", "confidence", "bbox", "source_slice")
    )
    out = json.loads(text)
    issue_codes = [w["code"] for w in out["review_issues"]]
    assert "SKIP" not in issue_codes
    assert {"BEAT_MISMATCH", "GLOBAL"} <= set(issue_codes)
    beats = out["bars"][0]["beats"]
    assert beats[0]["n"] == [[5, "x"]] and "n" not in beats[1]
    assert beats[2]["d"] == "8/3" and beats[2]["frets"] == "x32013"
    assert out["chords"] == data["chords"]
    assert score_to_ai_dict(load_score_from_json(text))["bars"] == out["bars"]
    beats[0]["chord"] = "Am"
    new = ai_dict_to_score(out).tracks[0].bars[0].beats
    assert new[0].notes[0].fret == 0 and new[1].notes[-1].fret == 0
    assert new[2].notes[0].fret == 3 and new[2].notes[1].technique.dead_note
    assert new[2].notes[2].technique.palm_mute
    assert new[2].notes[2].technique.staccato
    assert new[4].chord_diagram.barres == [10]


def test_ai_format_page_row_volta_and_directions():
    data = {
        "bars": [
            {
                "bar": 1,
                "page": 2,
                "row": 1,
                "meter": "4/4",
                "volta": [1],
                "directions": ["Segno", "ToCoda"],
                "beats": [{"d": "1", "n": [[1, 0, "st"]]}],
            }
        ]
    }
    score = ai_dict_to_score(data)
    bar = score.tracks[0].bars[0]
    assert bar.source_page == 2 and bar.source_row == 1
    assert bar.volta == [1] and bar.directions == ["Segno", "ToCoda"]
    assert bar.beats[0].notes[0].technique.staccato
    dumped = score_to_ai_dict(score)["bars"][0]
    assert dumped["page"] == 2 and dumped["row"] == 1
    assert dumped["volta"] == [1] and dumped["directions"] == ["Segno", "ToCoda"]
    assert dumped["beats"][0]["n"] == [[1, 0, "st"]]
    assert score_to_ai_dict(score)["format"] == "fretscan-ai-v1"


def test_full_score():
    s = ai_dict_to_score(
        {"bars": [{"beats": [{"chord": "C", "strum": "down", "d": 1}]}]}
    )
    restored = load_score_from_json(score_to_ai_json(s))
    for export in EXPORTERS.values():
        assert export(s) == export(restored)
    bar = s.tracks[0].bars[0]
    bar.index = 99
    bar.beats[0].chord = "G"
    copy = load_score_from_json(s.model_dump_json()).tracks[0].bars[0]
    assert copy.index == 0 and len(copy.beats[0].notes) == 6
    assert copy.beats[0].notes[0].fret == 3


def test_cli(tmp_path, monkeypatch):
    def run(*args):
        monkeypatch.setattr(sys, "argv", ["fretscan", *map(str, args)])
        main()

    monkeypatch.setenv("FRETSCAN_DATA_DIR", str(tmp_path / "data"))
    img = tmp_path / "tab.png"
    img.write_bytes(make_numeric_tab_png())
    path = tmp_path / "test.tab.json"
    run(
        "extract",
        img,
        "-o",
        path,
        "--pages-dir",
        tmp_path,
        "--systems-dir",
        tmp_path / "sys",
    )
    assert (tmp_path / "page_1.png").read_bytes().startswith(b"\x89PNG")
    assert (tmp_path / "sys/p1_r1.png").read_bytes().startswith(b"\x89PNG")
    extracted = json.loads(path.read_bytes())
    assert extracted["format"] == "fretscan-ai-v1"
    assert extracted["bars"][0]["page"] == 1 and extracted["bars"][0]["row"] == 1
    run("build", path, "--check")
    assert not (tmp_path / "test.gp").exists()
    run("build", path, "--all", "-o", tmp_path)
    for ext in ("gp", "gp5", "musicxml"):
        assert (tmp_path / f"test.{ext}").stat().st_size > 200
    run("build", path, "--formats", "gp5,musicxml", "-o", tmp_path / "other.gp")
    assert (tmp_path / "other.gp5").exists() and (tmp_path / "other.musicxml").exists()
    assert not (tmp_path / "other.gp").exists()
    run("build", path, "-o", tmp_path / "single.musicxml")
    assert (tmp_path / "single.musicxml").is_file()
    path.write_text('{"bars":[{"beats":[{"chord":"???"}]}]}')
    with pytest.raises(SystemExit, match="1"):
        run("build", path, "--strict", "--check")


def test_row_number(monkeypatch):
    ink = np.zeros((160, 160), np.uint8)
    ink[33:41, 36:44] = 255
    ink[26:34, 76:84] = 255
    monkeypatch.setattr(r, "_symbol", lambda crop: ("1", 1))
    args = (ink, [30, 50, 70, 90, 110, 130], 0, 160, 20, lambda *a: None)
    assert len(r._events(*args)) == 2
    assert [x for x, _, _ in r._events(*args, first_in_system=True)] == [80]


def test_sections(monkeypatch):
    labels = [
        "前奏",
        "主歌 1",
        "副歌A",
        "预副歌",
        "Verse 2",
        "Pre-Chorus",
        "Solo",
        "Bridge",
        "Interlude",
        "Outro",
    ]
    assert parse_metadata_from_lines(labels + ["海屿你", "马也"]) == dict(
        title="海屿你", artist="马也"
    )
    page = load_inputs([("a.png", make_numeric_tab_png())])[0]
    monkeypatch.setattr(r, "_text", lambda gray: [(55, 5, 95, 30, "导歌")])
    result = r.recognize_raster_page(page)
    assert result.bars[0].section == "导歌"


def test_arpeggio_with_explicit_fingering():
    bar = (
        ai_dict_to_score(
            {
                "bars": [
                    {
                        "beats": [
                            {"strum": "up"},
                            {"chord": "G", "n": [[2, 3], [3, "x"], [4, "x"]]},
                        ]
                    }
                ]
            }
        )
        .tracks[0]
        .bars[0]
    )
    xs = [10, 28]
    r._merge_leading_arpeggio(bar, xs, 20)
    assert xs == [28] and len(bar.beats) == 1
    assert bar.beats[0].strum == "arpeggio_up" and len(bar.beats[0].notes) == 3


def test_validator_delta_and_guardrail_warnings():
    # BEAT_MISMATCH 应输出精确差值与当前拍列，同时拦截占位和弦与休止符冲突。
    score = ai_dict_to_score(
        {
            "chords": {"G": "320003", "Chord1": "320003"},
            "bars": [
                {
                    "meter": "4/4",
                    "beats": [
                        {"d": "4", "rest": True, "strum": "down"},
                        {"d": "4", "chord": "G", "strum": "down"},
                        {"d": "4", "strum": "up"},
                    ],
                }
            ],
        }
    )
    issues = review_issues(score)
    codes = {i["code"] for i in issues}
    assert {"BEAT_MISMATCH", "REST_CONFLICT", "ANON_CHORD"} <= codes
    mismatch = next(i for i in issues if i["code"] == "BEAT_MISMATCH")
    assert "少 1 拍" in mismatch["message"] and "当前拍列: [4, 4, 4]" in mismatch["message"]

    # 超过 60% 小节以休止符开头（>= 8 小节）时触发 EXCESSIVE_LEADING_REST，正常偶发休止不触发。
    bad_bars = [
        {
            "meter": "4/4",
            "beats": [
                {"d": "8", "rest": True},
                {"d": "8", "chord": "G", "strum": "down"},
                {"d": "2", "strum": "down"},
                {"d": "4", "strum": "up"},
            ],
        }
        for _ in range(8)
    ]
    bad_codes = {i["code"] for i in review_issues(ai_dict_to_score({"bars": bad_bars}))}
    assert "EXCESSIVE_LEADING_REST" in bad_codes

    ok_bars = [
        {
            "meter": "4/4",
            "beats": [
                {"d": "4", "rest": True} if idx == 0 else {"d": "4", "chord": "G", "strum": "down"},
                {"d": "4", "chord": "G", "strum": "down"},
                {"d": "2", "strum": "up"},
            ],
        }
        for idx in range(8)
    ]
    assert review_issues(ai_dict_to_score({"bars": ok_bars})) == []


def test_validator_anti_false_green_checks_and_bass_mutes():
    # 1. STRUM_NOTE_CONFLICT、ODD_TUPLET、CHORD_SHAPE_MISMATCH（含普通和弦错指法与斜杠和弦错低音）
    score = ai_dict_to_score(
        {
            "chords": {
                "G": "320003",
                "A": "200232",
                "Em7/D": "000033",
            },
            "bars": [
                {
                    "meter": "4/4",
                    "beats": [
                        {"d": "4/4:5", "chord": "G", "strum": "down", "n": [[5, 1]]},
                        {"d": "8", "strum": "up"},
                        {"d": "4", "strum": "down"},
                        {"d": "2", "strum": "down"},
                    ],
                }
            ],
        }
    )
    codes = {i["code"] for i in review_issues(score)}
    assert {
        "STRUM_NOTE_CONFLICT",
        "ODD_TUPLET",
        "CHORD_SHAPE_MISMATCH",
    } <= codes

    # 2. DELAYED_FIRST_CHORD：超过半数含和弦小节首拍无和弦而第 2 拍才挂和弦时触发
    delayed_bars = [
        {
            "meter": "4/4",
            "beats": [
                {"d": "4", "strum": "down"},
                {"d": "4", "chord": "G", "strum": "up"},
                {"d": "2", "strum": "down"},
            ],
        }
        for _ in range(8)
    ]
    delayed_codes = {
        i["code"] for i in review_issues(ai_dict_to_score({"bars": delayed_bars}))
    }
    assert "DELAYED_FIRST_CHORD" in delayed_codes

    # 3. 国内谱和弦图缺顶部 × 时，自动补回标准低音禁弹弦
    assert r._normalize_diagram_bass_mutes("Cadd9", [0, 3, 2, 0, 3, 3]) == [
        None,
        3,
        2,
        0,
        3,
        3,
    ]
    assert r._normalize_diagram_bass_mutes("Dsus4", [0, 0, 0, 2, 3, 3]) == [
        None,
        None,
        0,
        2,
        3,
        3,
    ]
    assert r._normalize_diagram_bass_mutes("Em7/D", [0, 0, 0, 0, 3, 3]) == [
        None,
        None,
        0,
        0,
        3,
        3,
    ]
    assert r._normalize_diagram_bass_mutes("G6", [3, 0, 0, 0, 0, 0]) == [
        3,
        0,
        0,
        0,
        0,
        0,
    ]


def test_validator_stray_pluck_high_fret_and_missing_dot_hint():
    score = ai_dict_to_score(
        {
            "chords": {"G": "320033"},
            "bars": [
                # Bar 1: 少 0.25 拍且含奇数个 16 分音符，同时以扫弦为主却混入孤立 [3, "x"]
                {
                    "meter": "4/4",
                    "beats": [
                        {"d": "4", "chord": "G", "strum": "down"},
                        {"d": "8", "strum": "down"},
                        {"d": "16", "strum": "up"},
                        {"d": "16", "strum": "down"},
                        {"d": "16", "strum": "up"},
                        {"d": "16", "strum": "down"},
                        {"d": "16", "strum": "up"},
                        {"d": "8", "strum": "down"},
                        {"d": "16", "strum": "down"},
                        {"d": "16", "n": [[3, "x"]]},
                    ],
                },
                # Bar 2: 开放把位分解中出现孤立 11 品杂音
                {
                    "meter": "4/4",
                    "beats": [
                        {"d": "8", "chord": "G", "n": [[6, "x"]]},
                        {"d": "8", "n": [[4, "x"]]},
                        {"d": "8", "n": [[4, 11], [2, "x"]]},
                        {"d": "8", "n": [[3, "x"]]},
                        {"d": "2", "n": [[2, "x"]]},
                    ],
                },
                # Bar 3: 合法高把位独奏（无 pluck_x）不应误报 HIGH_FRET_OUTLIER
                {
                    "meter": "4/4",
                    "beats": [
                        {"d": "4", "n": [[1, 12]]},
                        {"d": "4", "n": [[1, 14]]},
                        {"d": "2", "n": [[2, 12]]},
                    ],
                },
            ],
        }
    )
    issues = review_issues(score)
    by_code = {i["code"]: i for i in issues}
    assert {"BEAT_MISMATCH", "STRAY_PLUCK_IN_STRUM_BAR", "HIGH_FRET_OUTLIER"} <= set(by_code)
    assert "漏检附点" in by_code["BEAT_MISMATCH"]["message"]
    assert by_code["STRAY_PLUCK_IN_STRUM_BAR"]["bar"] == 1
    assert by_code["HIGH_FRET_OUTLIER"]["bar"] == 2
    assert all(i["bar"] != 3 for i in issues)


def test_validator_short_strum_hopo_tie_and_schema_example():
    from pathlib import Path
    import re
    import io
    import zipfile
    from xml.etree import ElementTree as ET
    from fretscan.exporters import export_gp7_bytes

    # 1. 相邻两弦 "x" 短扫弦与两弦延音终点不应误报杂音/孤立拨弦
    short_strum = ai_dict_to_score(
        {
            "chords": {"Em": "022000"},
            "bars": [
                {
                    "meter": "4/4",
                    "beats": [
                        {"d": "4", "chord": "Em", "strum": "down", "n": [[6, "x"], [5, "x"]]},
                        {"d": "4", "strum": "down"},
                        {"d": "8", "strum": "up", "n": [[2, "x", "tie_start"], [1, "x", "tie_start"]]},
                        {"d": "8", "n": [[2, "x", "tie"], [1, "x", "tie"]]},
                        {"d": "8", "strum": "down"},
                        {"d": "8", "strum": "up"},
                    ],
                }
            ],
        }
    )
    assert review_issues(short_strum) == []

    # 2. 击勾弦缺少目标音、延音品位不匹配应报警
    bad_tech = ai_dict_to_score(
        {
            "bars": [
                {
                    "meter": "4/4",
                    "beats": [
                        {"d": "4", "n": [[4, 0]]},
                        {"d": "4", "n": [[4, 2, "h"]]},
                        {"d": "4", "n": [[2, 3, "tie_start"]]},
                        {"d": "4", "n": [[2, 5, "tie"]]},
                    ],
                }
            ]
        }
    )
    bad_codes = {i["code"] for i in review_issues(bad_tech)}
    assert {"HOPO_NO_DESTINATION", "TIE_MISMATCH"} <= bad_codes

    # 3. SCHEMA.md 最小示例必须 0 告警通过，且击弦正确从 4弦0品 连向 4弦2品
    schema_path = (
        Path(__file__).resolve().parents[1] / "skills/fretscan-gp/docs/SCHEMA.md"
    )
    match = re.search(
        r"```json\s*(\{.*?\})\s*```", schema_path.read_text(encoding="utf-8"), re.S
    )
    assert match is not None
    ex_score = ai_dict_to_score(json.loads(match.group(1)))
    assert review_issues(ex_score) == []
    with zipfile.ZipFile(io.BytesIO(export_gp7_bytes(ex_score))) as zf:
        root = ET.fromstring(zf.read("Content/score.gpif"))
    origins = [
        n
        for n in root.findall("./Notes/Note")
        if n.find("./Properties/Property[@name='HopoOrigin']") is not None
    ]
    dests = [
        n
        for n in root.findall("./Notes/Note")
        if n.find("./Properties/Property[@name='HopoDestination']") is not None
    ]
    assert len(origins) == 1 and len(dests) == 1
    assert origins[0].findtext("./Properties/Property[@name='Fret']/Fret") == "0"
    assert dests[0].findtext("./Properties/Property[@name='Fret']/Fret") == "2"
