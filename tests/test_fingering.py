from fretscan.exporters.fingering import Event, plan, describe, candidates
from fretscan.exporters.native import read_gp, music, rewrite
from fretscan.exporters.gp7_writer import export_gp7_bytes
from fretscan.models.ai_format import ai_dict_to_score
from xml.etree import ElementTree as ET
import pytest


def test_hammer_slide_tie_rest():
    events = [
        Event(1, 1, {5: 2, 2: 0}),
        Event(1, 2, {2: 2}, {2: "hammer"}),
        Event(1, 3, {2: 4}, {2: "slide"}),
        Event(2, 1, {2: 4}, {2: "tie"}, change=True),
        Event(2, 2, {}, rest=True),
    ]
    grips, warnings = plan(events)
    assert not warnings
    assert set(grips[0]) <= set(grips[1])
    assert "击弦" in describe(grips[0], grips[1], events[1])
    assert len({i for g in grips[1:4] for s, f, i in g if s == 2}) == 1
    assert grips[-1] == ()
    assert "松" in describe(grips[3], (), events[4])


def test_no_thumb_and_barre_fallback():
    shapes = candidates(((6, 2), (5, 0), (4, 0), (3, 2), (2, 3), (1, 2)))
    assert shapes and all(len({i for s, f, i in g}) == 4 for g in shapes)
    assert not any(i < 1 or i > 4 for g in shapes for s, f, i in g)
    assert candidates(((1, 1), (2, 1), (3, 2), (4, 3), (5, 3), (6, 1)))
    assert plan([Event(1, 1, {1: 1, 2: 12})])[1]


def test_practice_preserves_open_notes_and_lyrics(tmp_path):
    data = {
        "chords": {"C": "x32010"},
        "bars": [
            {
                "beats": [
                    {"d": "4", "chord": "C", "n": [[5, 3], [2, 1]], "lyric": "甲"},
                    {"d": "4", "n": [[2, 0, "h"]]},
                    {"d": "4", "n": [[2, 1]]},
                    {"d": "4", "n": [[5, 3]]},
                ]
            }
        ],
    }
    p = tmp_path / "a.gp"
    p.write_bytes(export_gp7_bytes(ai_dict_to_score(data)))
    for mode in ("practice", "chord"):
        out = tmp_path / (mode + ".gp")
        assert not rewrite(p, out, mode=mode)["review"]
        raw = read_gp(out)
        assert music(read_gp(p)) == music(raw)
        assert b"<Chord><![CDATA[" in raw and b"Thumb" not in raw
        r = ET.fromstring(raw)
        assert r.findtext(".//Beat/Lyrics/Line") == "甲"
        assert r.find(".//Fingering/Position") is not None
        if mode == "practice":
            assert "松" in r.findtext("Beats/Beat[@id='1']/FreeText")
            assert "击" in r.findtext("Beats/Beat[@id='2']/FreeText")
            assert r.find("Notes/Note[@id='2']/LeftFingering") is None
        else:
            assert not r.findall("Beats/Beat/FreeText")
    with pytest.raises(ValueError):
        rewrite(
            p,
            tmp_path / "invalid.gp",
            edits=[{"bar": 1, "beat": 2, "string": 2, "left": 1}],
        )


def test_repeat_practice_and_conflicting_edits(tmp_path):
    beat = {"d": "1", "chord": "C", "n": [[5, 3], [2, 1]], "text": "慢练"}
    src, a, b = [tmp_path / f"{name}.gp" for name in "sab"]
    src.write_bytes(
        export_gp7_bytes(
            ai_dict_to_score({"chords": {"C": "x32010"}, "bars": [{"beats": [beat]}]})
        )
    )
    rewrite(src, a, mode="practice")
    rewrite(a, b, mode="practice")

    def cue(path):
        return ET.fromstring(read_gp(path)).findtext("Beats/Beat/FreeText")

    assert cue(a) == cue(b) and cue(b).startswith("慢练")
    edits = [dict(bar=1, beat=1, string=s, left=3) for s in (5, 2)]
    with pytest.raises(ValueError, match="自动练习版"):
        rewrite(src, tmp_path / "invalid.gp", mode="practice", edits=edits)
    with pytest.raises(ValueError, match="不同品位"):
        rewrite(src, tmp_path / "invalid.gp", edits=edits)
    assert not (tmp_path / "invalid.gp").exists()


def test_variants_same_chord(tmp_path):
    src, dest = tmp_path / "a.gp", tmp_path / "b.gp"
    bars = [
        {"beats": [{"d": "1", "chord": "C", "n": [[s, f]]}]}
        for s, f in [(5, 3), (2, 1), (5, 3)]
    ]
    src.write_bytes(
        export_gp7_bytes(ai_dict_to_score({"chords": {"C": "x32010"}, "bars": bars}))
    )
    rewrite(src, dest, mode="practice")
    r = ET.fromstring(read_gp(dest))
    ids = [b.text for b in r.findall("Beats/Beat/Chord")]
    assert ids[0] == ids[2] != ids[1]
    for prop in ("DiagramCollection", "DiagramWorkingSet"):
        diagrams = r.findall(f".//Property[@name='{prop}']/Items/Item/Diagram")
        assert len(diagrams) == 2
        assert all(
            d.find("Property[@name='ShowFingering']").get("value") == "true"
            for d in diagrams
        )


def test_pull_off_and_retention():
    events = [
        Event(1, 1, {5: 3, 1: 3}),
        Event(1, 2, {1: 1}, {1: "pull"}),
        Event(1, 3, {1: 0}),
    ]
    grips, w = plan(events)
    assert not w
    assert set.intersection(*map(set, grips))
    a, b = [next(i for s, f, i in g if s == 1) for g in grips[:2]]
    assert a > b
