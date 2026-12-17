import json
import sys

import numpy as np
import pytest
from fastapi.testclient import TestClient

from tabforge.__main__ import main
from tabforge.api.app import EXPORTERS, create_app
from tabforge.models.ai_format import (
    ai_dict_to_score,
    load_score_from_json,
    score_to_ai_dict,
    score_to_ai_json,
)
from tabforge.models.score import BarWarning
from tabforge.recognition import raster_pipeline as r
from tabforge.recognition.pdf_vector import parse_metadata_from_lines
from tabforge.recognition.preprocess import load_inputs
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
                        "n": [[1, "x"], [2, "X"], [3, 3, "h p s ~ pm b1 tie ghost"]],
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
    assert [w["code"] for w in out["review_issues"]] == ["BEAT_MISMATCH", "GLOBAL"]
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
    assert new[4].chord_diagram.barres == [10]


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
        monkeypatch.setattr(sys, "argv", ["tabforge", *map(str, args)])
        main()

    monkeypatch.setenv("TABFORGE_DATA_DIR", str(tmp_path / "data"))
    img = tmp_path / "tab.png"
    img.write_bytes(make_numeric_tab_png())
    path = tmp_path / "test.tab.json"
    run("extract", img, "-o", path, "--pages-dir", tmp_path)
    assert (tmp_path / "page_1.png").read_bytes().startswith(b"\x89PNG")
    assert json.loads(path.read_bytes())["format"] == "tabforge-ai-v1"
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


def test_import_export(tmp_path, monkeypatch):
    monkeypatch.setenv("TABFORGE_DATA_DIR", str(tmp_path))
    client = TestClient(create_app())
    demo = client.post("/api/sessions/demo").json()
    url = "/api/sessions/" + demo["session_id"]
    res = client.get(url + "/export/ai-json")
    assert "filename*=UTF-8''" in res.headers["content-disposition"]
    data = res.json()
    data["metadata"]["title"] = "精修"
    files = {"file": ("a.tab.json", json.dumps(data))}
    created = client.post("/api/sessions/import-json", files=files).json()
    assert created["pages"] == created["files"] == []
    assert created["session_id"] != demo["session_id"]
    updated = client.post(url + "/import-json", files=files).json()["score"]
    assert updated["metadata"]["title"] == "精修"
    original = demo["score"]["tracks"][0]["bars"][0]
    assert (
        updated["tracks"][0]["bars"][0]["source_slice"]
        == original["source_slice"]
        is not None
    )
    assert client.get(url + "/bars/0/slice").status_code == 200
    assert (
        client.post(
            url + "/import-json", files={"file": ("bad.json", b"bad")}
        ).status_code
        == 400
    )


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
