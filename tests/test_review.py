"""Small invented exercises, no external scores or services."""

from pathlib import Path
import json
import os
import sys
import subprocess
from copy import deepcopy
from xml.etree import ElementTree as ET
from zipfile import ZipFile
import pytest
import numpy as np
import cv2
from fretscan.review import (
    assess,
    baseline,
    compare,
    confirm,
    page_info,
    similar,
    stamp,
)
from fretscan.models.ai_format import ai_dict_to_score, review_issues, score_to_ai_dict
from fretscan.exporters.audit import audit
from fretscan.exporters.gp7_writer import export_gp7_bytes
from fretscan.recognition import marks
from fretscan.recognition.raster_pipeline import _merge_leading_arpeggio
from fretscan.models.score import Bar, Beat, TabNote


def exercise(count=3):
    bars = [
        {
            "bar": i,
            "page": i,
            "row": 1,
            "beats": [
                {"d": "4", "n": [[2, 2]]},
                {"d": "4", "n": [[3, 2]]},
                {"d": "4", "n": [[1, 0]]},
                {"d": "4", "n": [[3, 2]]},
            ],
        }
        for i in range(1, count + 1)
    ]
    return {
        "recognition": {"pages": [{"expected": 1} for _ in bars], "sources": {}},
        "bars": bars,
    }


def test_duplicate_string_and_gp_readback():
    d = exercise(1)
    d["bars"][0]["beats"][0]["n"].append([2, 4])
    assert "STRING_COLLISION" in {i["code"] for i in review_issues(ai_dict_to_score(d))}
    d["bars"][0]["beats"][0]["n"][-1][0] = 1
    score = ai_dict_to_score(d)
    assert not review_issues(score)
    from io import BytesIO

    raw = ZipFile(BytesIO(export_gp7_bytes(score))).read("Content/score.gpif")
    doc = ET.fromstring(raw)
    notes = doc.findall("Notes/Note")
    notes[1].find(".//String").text = notes[0].findtext(".//String")
    with pytest.raises(ValueError, match="STRING_COLLISION"):
        audit(ET.tostring(doc))


def test_diff_variants_and_insertion():
    old = exercise()
    d = deepcopy(old)
    d["bars"][1]["beats"][1]["n"] = [[2, 4]]
    d["bars"][1]["volta"] = [2]
    assert list(similar(d["bars"])) == [2]
    info = assess(d, old)["pages"][1]
    assert info["risks"] == ["FORM", "NOTES", "VARIANT"]
    assert info["changes"][0]["changes"]["beats"][0]["beat"] == 2
    d["bars"][1]["beats"][0]["chord"] = "D"
    assert not similar(d["bars"])
    assert len(compare(old["bars"], [d["bars"][1], *old["bars"]])) == 1


def test_phrase_missing_attack_and_unmatched_repeat():
    data = exercise(6)
    bars = data["bars"]
    for k in (2, 5):
        bars[k]["beats"][1]["n"] = [[3, 4]]
    bars[4]["beats"].pop()
    assert any(v.get("scope") == "phrase" for v in similar(bars)[5])
    bars[2]["repeat_start"] = True
    assert "INVALID_REPEAT" in {
        i["code"] for i in review_issues(ai_dict_to_score(data))
    }
    bars[-1]["repeat_end"] = 2
    assert "INVALID_REPEAT" not in {
        i["code"] for i in review_issues(ai_dict_to_score(data))
    }


def test_receipt_scope(tmp_path):
    initial = exercise()
    raw = tmp_path / "raw.tab.json"
    raw.write_text(json.dumps(initial))
    d = deepcopy(initial)
    d["recognition"].update(baseline=stamp(initial), review_required=True)
    draft = tmp_path / "review.tab.json"
    for p in (1, 2, 3):
        receipt = page_info(draft, d, p)["review_page"]["receipt"]
        req = dict(page=p, receipt=receipt, note="核实弦品、拍号及边界", accept=[])
        confirm(draft, d, req)
    assert not assess(d, initial)["pending"]
    d["bars"][2]["beats"][0]["rest"] = True
    assert 3 in assess(d, initial)["pending"]
    with pytest.raises(ValueError, match="过期"):
        confirm(draft, d, req)
    new = page_info(draft, d, 3)["review_page"]
    with pytest.raises(ValueError, match="风险"):
        confirm(draft, d, dict(req, receipt=new["receipt"]))
    raw.write_text(json.dumps(exercise(1)))
    with pytest.raises(ValueError):
        baseline(draft, d)
    raw.unlink()
    with pytest.raises(ValueError):
        baseline(draft, d)


def test_repeat_and_volta_geometry():
    g = 16
    ink = np.zeros((320, 420), np.uint8)
    ys = list(range(180, 261, g))
    for y in ys:
        cv2.line(ink, (20, y), (400, y), 255, 1)
    for x in (20, 195, 400):
        cv2.line(ink, (x, 180), (x, 260), 255, 3)
    for x in (35, 384):
        for y in (204, 236):
            cv2.circle(ink, (x, y), 3, 255, -1)
    assert marks.repeat_marks(ink, ys, 20, 195, g) == ["repeat_start"]
    assert marks.repeat_marks(ink, ys, 195, 400, g) == ["repeat_end"]
    cv2.line(ink, (200, 30), (383, 30), 255, 1)
    cv2.line(ink, (200, 30), (200, 49), 255, 2)
    cv2.putText(ink, "2.", (210, 48), cv2.FONT_HERSHEY_SIMPLEX, 0.6, 255, 2)
    assert (
        marks.voltas(ink, 180, 0, [20, 195, 400], g, lambda c: ("2", 0.9))[195][0] == 2
    )
    assert not marks.voltas(ink, 180, 0, [20, 195, 400], g, lambda c: ("B", 0.99))
    assert not marks.dot_pair([(36, 205)], 20, 220, g, 1)


def test_parentheses_and_arpeggio():
    clean = np.zeros((40, 70), np.uint8)
    for cx, angle in [(22, 180), (41, 0)]:
        cv2.ellipse(clean, (cx, 20), (7, 12), angle, -90, 90, 255, 2)
    cv2.ellipse(clean, (31, 20), (5, 9), 0, 0, 360, 255, 2)
    rects = sorted((x, y, x + w, y + h) for x, y, w, h, _ in marks.parts(clean))
    kept, wrapped = marks.brackets(rects, clean, 20)
    assert len(kept) == len(wrapped) == 1
    assert marks.brackets(rects[:2], clean, 20)[1] == set()
    wavy = np.zeros((110, 60), np.uint8)
    for y in range(85):
        x = 18 + round(4 * np.sin(y * 0.4))
        wavy[y, x : x + 4] = 255
    wavy[:90, 48:51] = 255
    assert len(marks.wavy_columns(wavy, 20)) == 1
    stem = np.zeros_like(wavy)
    cv2.line(stem, (20, 16), (20, 88), 255, 3)
    for cy in (16, 88):
        cv2.circle(stem, (20, cy), 7, 255, 2)
    assert not marks.wavy_columns(stem, 20)
    bar = Bar(
        index=0,
        beats=[
            Beat(),
            Beat(strum="arpeggio_up"),
            Beat(notes=[TabNote(string=n, fret=2) for n in (1, 2, 3)]),
        ],
    )
    xs = [10, 62, 79]
    _merge_leading_arpeggio(bar, xs, 20)
    assert xs == [10, 79] and bar.beats[1].strum == "arpeggio_up"
    assert len(bar.beats[1].notes) == 3


def test_cross_page_tie_ghost_and_ring():
    score = ai_dict_to_score(exercise(2))
    score.recognition["pages"][0]["let_ring_from"] = 1
    a, b = score.tracks[0].bars
    b.beats[0].notes[0].string = 3
    b.beats[0].notes[0].parenthesized = True
    b.beats[2].notes[0].parenthesized = True
    a.volta = [1]
    b.repeat_end = 2
    marks.resolve_marks(score)
    assert (
        a.beats[-1].notes[0].technique.tie_origin
        and b.beats[0].notes[0].technique.tie_destination
    )
    assert b.beats[2].notes[0].technique.ghost
    assert b.beats[-1].notes[0].technique.let_ring
    assert b.volta == [1]
    assert "tie" in score_to_ai_dict(score)["bars"][1]["beats"][0]["n"][0][2]


def test_enforced_review_workflow(tmp_path):
    script = Path(__file__).resolve().parents[1] / "skills/fretscan-gp/scripts/score.py"

    def invoke(*args, patch=None, ok=True):
        p = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys;sys.path.insert(0,sys.argv.pop(1));import score;score.environment=lambda root:sys.executable;score.main()",
                str(script.parent),
                *args,
            ],
            cwd=tmp_path,
            input=json.dumps(patch) if patch else None,
            capture_output=True,
            encoding="utf8",
            env=dict(
                os.environ,
                HOME=str(tmp_path),
                USERPROFILE=str(tmp_path),
                PYTHONUTF8="1",
            ),
        )
        assert (p.returncode == 0) == ok, p.stderr + p.stdout
        return p.stdout

    draft = tmp_path / "review.tab.json"
    data = exercise()
    data["bars"][0]["beats"][0]["lyrics"] = ["甲", "乙"]
    data["bars"][0]["beats"][0]["n"] = [[2, 2, "let_ring"]]
    data["bars"][0]["repeat_start"] = True
    data["bars"][1]["repeat_end"] = 2
    raw = tmp_path / "raw.tab.json"
    raw.write_text(json.dumps(data))
    data["recognition"].update(review_required=True, baseline=stamp(data))
    draft.write_text(json.dumps(data))
    target = tmp_path / "exercise.gp"
    assert "PAGE_REVIEW" in invoke("export", draft, target, ok=False)
    assert not target.exists()
    assert "receipt" not in invoke("report", draft)
    assert "receipt" not in invoke("slice", draft, "--bars", "1-3")
    for i in [1, 2, 3]:
        page = json.loads(invoke("slice", draft, "--page", str(i)))["review_page"]
        payload = dict(
            page=i,
            receipt=page["receipt"],
            accept=page["risks"],
            note="核对音符、反复与歌词",
        )
        invoke("patch", draft, "-", patch={"confirm": payload})
    invoke("check", draft)
    invoke("export", draft, target)
    report = json.loads((tmp_path / "acceptance.json").read_text(encoding="utf8"))
    assert report["pending"] == [] and report["gp"]["notes"] == 12
    assert report["gp"]["let_ring"] == 1 and report["gp"]["lyric_bars"]["1.2"] == [1]
    assert report["gp"]["playback"] == [1, 2, 1, 2, 3]
    assert report["audition"] == "not_performed"
    invoke("patch", draft, "-", patch={"update_bars": [{"bar": 3, "section": "尾声"}]})
    assert json.loads(invoke("report", draft))["pending"] == [3]
    invoke("patch", draft, "-", patch={"confirm": payload}, ok=False)
    invoke("patch", raw, "-", patch={"metadata": {"tempo": 92}}, ok=False)
    assert len(json.loads(draft.read_text(encoding="utf8"))["bars"][2]["beats"]) == 4
    invoke("export", draft, tmp_path / "again.gp", ok=False)
    assert not (tmp_path / "again.gp").exists()
