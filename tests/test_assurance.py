"""Independent synthetic rehearsal cases, matching and deliberately wrong."""

from copy import deepcopy
from pathlib import Path
from io import BytesIO
import json
import os
import sys
import subprocess
from zipfile import ZipFile
import pytest
import numpy as np
from fretscan import assurance, review
from fretscan.models.ai_format import ai_dict_to_score, review_issues
from fretscan.models.score import Bar, Beat, ChordDiagram
from fretscan.exporters.audit import simulate, audit
from fretscan.exporters.gp7_writer import export_gp7_bytes
from fretscan.recognition import raster_pipeline as raster
from fretscan.recognition.pipeline import _repairable
from tests.test_review import exercise


def test_double_return_after_repeat_and_armed_coda():
    d = exercise(9)
    for i, marks in enumerate(
        [
            {},
            {"directions": ["SegnoSegno"], "repeat_start": True},
            {"directions": ["ToCoda"]},
            {"volta": [1], "directions": ["Segno"]},
            {"volta": [1], "repeat_end": 2, "directions": ["DSS"]},
            {"volta": [2]},
            {"directions": ["DSAlCoda"]},
            {"directions": ["Coda"]},
            {},
        ]
    ):
        d["bars"][i].update(marks)
    score = ai_dict_to_score(d)
    route = [1, 2, 3, 4, 5, 2, 3, 6, 7, 4, 5, 2, 3, 8, 9]
    assert simulate(score.tracks[0].bars) == route
    raw = ZipFile(BytesIO(export_gp7_bytes(score))).read("Content/score.gpif")
    assert audit(raw)["playback"] == route
    assert b"DaSegnoSegno" in raw
    assert assurance.compare_route(route, route)["status"] == "matched"
    bad = route[:11] + [1] + route[11:]
    assert assurance.compare_route(route, bad) == dict(
        status="mismatch", step=12, from_bar=5, visit=2, expected=2, actual=1
    )
    assert assurance.compare_route([], route)["status"] == "unverified"
    assert assurance.compare_route(route, route[:-1])["actual"] is None
    assert assurance.compare_route(route, route + [3])["expected"] is None


def test_short_ending_and_ambiguous_navigation():
    bars = [Bar(index=i) for i in range(4)]
    bars[0].repeat_start = True
    bars[1].volta = [1]
    bars[2].repeat_end = 2
    assert simulate(bars) == [1, 2, 3, 1, 3, 4]
    with pytest.raises(ValueError, match="缺少"):
        simulate([Bar(index=0, directions=["DSS"])])
    with pytest.raises(ValueError, match="不唯一"):
        simulate([Bar(index=i, directions=["Segno"]) for i in range(2)])
    with pytest.raises(ValueError, match="不支持"):
        simulate([Bar(index=0, directions=["unknown"])])


def test_lyric_alignment_and_noise():
    rows = raster._verse_rows(
        None,
        boxes=[
            (10, 0, 40, 10, "歌词"),
            (10, 17, 45, 27, "Hello"),
            (10, 39, 45, 49, "A段"),
            (20, 90, 60, 100, "Page 1"),
        ],
    )
    assert [[w for _, w in row] for row in rows] == [["歌", "词"], ["Hello"]]
    b = Beat()
    raster._append_word(b, 1, "far")
    raster._append_word(b, 1, "away")
    assert b.verses() == ["", "far away"]
    raster._append_word(b, 0, "风")
    assert b.verses() == ["风", "far away"]
    assert not raster._verse_rows(
        None, boxes=[(10, 0, 40, 10, "结束句"), (20, 20, 40, 30, "Am7")]
    )


def test_measure_counts_and_paired_staff():
    d = exercise(5)
    for i, b in enumerate(d["bars"]):
        b.update(page=1, row=1 if i < 3 else 2)
    d["recognition"]["pages"] = [{"expected": 5, "row_counts": [2, 3]}]
    assert "ROW_COUNT" in {x["code"] for x in review_issues(ai_dict_to_score(d))}
    d["bars"][2]["row"] = 2
    assert not review_issues(ai_dict_to_score(d))
    ink = np.zeros((230, 510), np.uint8)
    for y in range(20, 61, 10):
        ink[y, 5:506] = 255
    for x in [5, 180, 340, 505]:
        ink[20:61, x] = 255
    systems = [([120, 130, 140, 150, 160, 170], 5, 505, 10)]
    cuts = [[5, 505]]
    layouts = raster._layout_rows(cuts, systems, ink.shape)
    raster._paired_boundaries(ink, systems, cuts, layouts)
    assert "STAFF_CONFLICT" in layouts[0]["flags"]
    assert cuts == [[5, 505]]
    for x in [180, 340]:
        ink[120:171, x] = 255
    ink[145, 180] = 0
    raster._paired_boundaries(ink, systems, cuts, layouts)
    assert cuts == [[5, 180, 340, 505]]
    assert "RESTORED_RULE" in layouts[0]["flags"]
    layouts = raster._layout_rows([[5, 20, 100, 185, 505]], systems, ink.shape)
    assert "WIDE_BAR" in layouts[0]["flags"] and "NARROW_BAR" not in layouts[0]["flags"]


def test_local_voicing_not_replaced_by_frequency():
    ref = ChordDiagram(name="A", frets=[None, 0, 2, 2, 2, 0], source="diagram")
    for frets in [[0, 0, 2, 2, 2, 0], [None, 0, 2, 2, 2, 5]]:
        assert not _repairable(ref.model_copy(update={"frets": frets}), ref)
    assert not _repairable(ref.model_copy(update={"barres": [2]}), ref)
    assert not _repairable(ref.model_copy(update={"source": "manual"}), ref)


def test_readback_catches_diagram_and_text_only():
    d = exercise(1)
    d["chords"] = {"Am": "x02210"}
    d["bars"][0]["beats"][0].update(chord="Am", text="let ring throughout")
    score = ai_dict_to_score(d)
    raw = ZipFile(BytesIO(export_gp7_bytes(score))).read("Content/score.gpif")
    result = audit(raw, score)
    assert result["text_only"][0]["kind"] == "let_ring"
    plan = {
        "playback": [1],
        "source": "straight",
        "effects": [{"bar": 1, "beat": 1, "kind": "grace"}],
        "lyric_lines": 2,
    }
    assert len(assurance.inspect_delivery(plan, result)["deviations"]) == 3
    assert (
        assurance.inspect_delivery(
            {"playback": [1], "approximations": [{"bar": 1, "note": "ornament"}]},
            dict(result, text_only=[]),
        )["status"]
        == "needs_review"
    )
    modified = raw.replace(b'<Fret string="2" fret="2"', b'<Fret string="2" fret="3"')
    with pytest.raises(ValueError, match="弦品"):
        audit(modified, score)


def test_numeric_x_and_decision_gate(tmp_path):
    d = exercise(1)
    d["chords"] = {"Em": "022000"}
    beats = d["bars"][0]["beats"]
    beats[0].update(chord="Em", n=[[4, "x"]])
    row = review.assess(d, d)["pages"][0]
    point = row["findings"][0]
    assert (point["string"], point["beat"], point["resolved"]) == (4, 1, 2)
    draft = tmp_path / "review.tab.json"
    (tmp_path / "raw.tab.json").write_text(json.dumps(d))
    req = dict(page=1, receipt=row["receipt"], accept=row["risks"], note="read")
    with pytest.raises(ValueError, match="decisions"):
        review.confirm(draft, d, req)
    review.confirm(draft, d, dict(req, decisions={point["id"]: "source pluck"}))
    assert (
        review.page_info(draft, d, 1)["review_page"]["decisions"][point["id"]]
        == "source pluck"
    )
    assert not review.assess(d, review.baseline(draft, d))["pending"]
    beats[0]["n"] = [[4, "X"]]
    assert not review.assess(d, d)["pages"][0]["findings"]
    for b in beats:
        b["n"] = [[2, "x"]]
    assert not review.assess(d, d)["pages"][0]["findings"]


def test_receipt_excludes_display_count_not_the_evidence():
    initial = exercise(7)
    initial["bars"][0]["beats"][0]["n"] = [[2, 4]]
    initial["bars"][-1]["beats"][0]["n"] = [[3, 5]]

    def first(data):
        return review.assess(data, initial)["pages"][0]

    a = first(initial)
    d = deepcopy(initial)
    d["bars"][-1]["beats"][0]["n"] = [[2, 2]]
    b = first(d)
    assert a["variants"] != b["variants"] and a["receipt"] == b["receipt"]
    d["bars"][1]["beats"][0]["n"] = [[3, 4]]
    assert first(d)["receipt"] != b["receipt"]


SCRIPT = Path(__file__).resolve().parents[1] / "skills/fretscan-gp/scripts"


def call(tmp, *args, patch=None, ok=True):
    r = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys;sys.path.insert(0,sys.argv.pop(1));import score;score.environment=lambda root:sys.executable;score.main()",
            str(SCRIPT),
            *args,
        ],
        cwd=tmp,
        input=json.dumps(patch) if patch else None,
        capture_output=True,
        encoding="utf8",
        env=dict(os.environ, HOME=str(tmp), USERPROFILE=str(tmp), PYTHONUTF8="1"),
    )
    assert (r.returncode == 0) == ok, r.stdout + r.stderr
    return r.stdout


def test_patch_preview_route_and_delivery(tmp_path):
    d = exercise(1)
    d["bars"][0].update(meter="3/4", section="a", beats=[{"n": [[1, 0]], "d": "2."}])
    draft = tmp_path / "review.tab.json"
    for name in ("raw", "review"):
        (tmp_path / (name + ".tab.json")).write_text(json.dumps(d))
    (tmp_path / ".fretscan-job.json").write_text(json.dumps({"run_id": "test"}))
    target = tmp_path / "new.gp"

    def patch(payload, *options, ok=True):
        return call(tmp_path, "patch", draft, "-", *options, patch=payload, ok=ok)

    call(tmp_path, "delivery", draft, target, ok=False)
    beat = {"bar": 1, "beats": [{"n": [[2, 1]], "d": "2."}]}
    old = draft.read_bytes()
    full = {"update_bars": [beat]}
    assert "meter" in json.loads(patch(full, "--preview"))["would_remove"][0]["removed"]
    patch(full, ok=False)
    assert draft.read_bytes() == old
    patch({"update_beats": [beat], "expect": {"playback": [1, 1], "source": "repeat"}})
    assert json.loads(draft.read_text("utf8"))["bars"][0]["section"] == "a"
    res = json.loads(call(tmp_path, "report", draft, "--summary"))
    assert res["route"]["status"] == "mismatch"
    token = res["progress"]["token"]
    assert json.loads(call(tmp_path, "report", draft, "--previous", token))["progress"][
        "unchanged"
    ]
    page = json.loads(call(tmp_path, "slice", draft, "--page", "1", "--summary"))[
        "review_page"
    ]
    patch(
        {
            "confirm": dict(
                page=1, note="source", receipt=page["receipt"], accept=page["risks"]
            )
        }
    )
    call(tmp_path, "export", draft, target, ok=False)
    assert not target.exists()
    patch({"expect": {"playback": [1], "source": "single measure"}})
    call(tmp_path, "export", draft, target)
    assert (
        json.loads(call(tmp_path, "delivery", draft, target, "--run-id", "test"))[
            "verification"
        ]["status"]
        == "matched"
    )
    call(tmp_path, "check", draft)
    assert (
        json.loads(call(tmp_path, "report", draft, "--summary"))["delivery"]
        == "recorded_check_with_delivery"
    )
    call(tmp_path, "delivery", draft, target, "--run-id", "previous", ok=False)
    copy = tmp_path / "old.gp"
    copy.write_bytes(target.read_bytes())
    call(tmp_path, "delivery", draft, copy, ok=False)
    target.write_bytes(b"bad")
    call(tmp_path, "delivery", draft, target, ok=False)


def test_progress_guard_idle_and_budget():
    report = {"pending": [2]}
    step = assurance.progress({"bars": []}, report)
    watch = assurance.ProgressGuard(max_reads=2, idle_seconds=5, max_tokens=100)
    assert watch.observe(step, read=True, now=0) is None
    assert watch.observe(step, read=True, now=1)["reason"] == "repeated_reads"
    step = assurance.progress({"bars": [{}]}, report)
    assert watch.observe(step, read=True, now=2) is None
    assert watch.observe(step, now=7)["reason"] == "idle"
    assert watch.observe(step, output_tokens=100, now=8)["reason"] == "output_limit"


def test_inherited_diagram_changes_and_local_frets():
    d = exercise(2)
    d["chords"] = {"C": "x32010"}
    d["bars"][0]["beats"][0]["chord"] = "C"
    d["bars"][1]["beats"][0]["n"] = [[4, "x"]]
    original = deepcopy(d)

    def pages():
        return review.assess(d, original)["pages"]

    before = pages()
    d["chords"]["C"] = "x30010"
    assert all(a["receipt"] != b["receipt"] for a, b in zip(before, pages()))
    assert "SHAPE" in pages()[0]["risks"]
    d["bars"][1]["beats"][0].update(chord="C", frets="x32010")
    assert (
        next(x for x in pages()[1]["findings"] if x["code"] == "PLUCK_X")["resolved"]
        == 2
    )


def test_missing_boundary_and_real_empty_bar():
    d = exercise(1)
    d["recognition"]["pages"][0]["layout"] = [dict(row=1, flags=[], count=1)]
    d["bars"][0]["beats"] = [dict(d="1", rest=True)]
    assert not review.assess(d, d)["pages"][0]["findings"]
    changed = deepcopy(d)
    changed["bars"].append(deepcopy(changed["bars"][0]))
    assert review.assess(changed, d)["pages"][0]["findings"][0]["code"] == "BOUNDARY"


def test_expect_rejects_invalid_values():
    for payload in [
        {"playback": [1]},
        {"playback": [2], "source": "invalid"},
        {"effects": [dict(bar=1, beat=0, kind="tie")]},
        {"lyric_lines": -1},
        {"approximations": [dict(bar=1)]},
    ]:
        with pytest.raises(ValueError):
            assurance.validate(payload, 1)


def test_left_pickup_survives_without_tall_tab(monkeypatch):
    gray = np.zeros((100, 200), np.uint8)
    ys = [20, 30, 40, 50, 60, 70]
    for word, height in [("3", 38), ("TAB", 10), ("TA", 40)]:
        monkeypatch.setattr(raster, "_text", lambda roi: [(3, 0, 16, height, word)])
        assert not raster._tab_label(gray, ys, 10, 10)
    monkeypatch.setattr(raster, "_text", lambda roi: [(3, 0, 16, 42, "T A B")])
    assert raster._tab_label(gray, ys, 10, 10) == (13, 26)
