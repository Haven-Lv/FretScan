import hashlib
from zipfile import ZipFile
from xml.etree import ElementTree as ET
import pytest

from fretscan.exporters.gp7_writer import export_gp7_bytes
from fretscan.exporters.native import rewrite, read_gp, music, SCORE
from fretscan.exporters.audit import audit
from fretscan.models.ai_format import ai_dict_to_score, score_to_ai_dict


def example():
    beat = {
        "d": "1",
        "n": [[4, 2, "lh:2 rh:p let_ring"]],
        "lyrics": ["甲", "乙"],
        "chord": "Am",
    }
    return {
        "metadata": {"capo": 3, "tempo": 84},
        "chords": {"Am": {"frets": "x02210", "fingers": [0, 0, 2, 3, 1, 0]}},
        "bars": [{"beats": [beat]}, {"beats": [beat]}],
        "extra_tracks": [{"bars": [{"beats": [beat]}, {"beats": [beat]}]}],
    }


def test_native_roundtrip(tmp_path):
    score = ai_dict_to_score(score_to_ai_dict(ai_dict_to_score(example())))
    source = tmp_path / "input.gp"
    source.write_bytes(export_gp7_bytes(score))
    with ZipFile(source, "a") as z:
        z.writestr("Content/opaque.bin", b"preserve")
    sha = hashlib.sha256(source.read_bytes()).digest()
    xml = read_gp(source)
    r = ET.fromstring(xml)
    assert r.findtext("Notes/Note/LeftFingering") == "M"
    assert r.findtext("Notes/Note/RightFingering") == "P"
    assert r.find("Notes/Note/LetRing") is not None
    assert r.find(".//Position[@finger='Ring']") is not None
    assert [n.text for n in r.findall("Beats/Beat[@id='0']/Lyrics/Line")] == [
        "甲",
        "乙",
    ]
    assert len(r.findall("Tracks/Track/Lyrics/Line")) == 4
    target = tmp_path / "new.gp"
    info = rewrite(
        source,
        target,
        track=2,
        edits=[
            {
                "bar": 2,
                "beat": 1,
                "string": 4,
                "left": 1,
                "right": "a",
                "text": "换指",
                "let_ring": False,
            }
        ],
    )
    assert info["notes"] == 4
    assert hashlib.sha256(source.read_bytes()).digest() == sha
    with ZipFile(target) as z:
        assert z.read("Content/opaque.bin") == b"preserve"
    assert music(xml) == music(read_gp(target))
    r = ET.fromstring(read_gp(target))
    assert [n.text for n in r.findall("Notes/Note/LeftFingering")] == [
        "M",
        "M",
        "M",
        "I",
    ]
    assert r.findtext("Beats/Beat/FreeText") == "换指"
    with pytest.raises(FileExistsError):
        rewrite(source, source, edits=[{"bar": 1, "beat": 1, "text": "行"}])
    for a, b in [
        (b"<Fret>2</Fret>", b"<Fret>4</Fret>"),
        (b">Whole<", b">Half<"),
        (b"<![CDATA[0]]></Chord>", b"0</Chord>"),
    ]:
        with pytest.raises(ValueError):
            audit(xml.replace(a, b), score)


def test_interned_beat(tmp_path):
    source = tmp_path / "saved.gp"
    data = example()
    del data["extra_tracks"]
    src = tmp_path / "initial.gp"
    src.write_bytes(export_gp7_bytes(ai_dict_to_score(data)))
    with ZipFile(source, "w") as z:
        raw = read_gp(src).replace(b"<Beats>1</Beats>", b"<Beats>0</Beats>")
        assert raw.count(b"<Beats>0</Beats>") == 2
        z.writestr(SCORE, raw)
    dest = tmp_path / "copy.gp"
    rewrite(source, dest, edits=[{"bar": 2, "beat": 1, "string": 4, "left": 3}])
    new = read_gp(dest)
    assert music(new) == music(raw)
    assert new.count(b"<LeftFingering>A") == 1


def test_repeat_order(tmp_path):
    b = {"beats": [{"d": "1", "n": [[2, 0]]}]}
    data = {
        "bars": [
            dict(b, repeat_start=True),
            b,
            dict(b, repeat_end=2, volta=[1]),
            dict(b, volta=[2]),
            b,
        ]
    }
    p = tmp_path / "a.gp"
    p.write_bytes(export_gp7_bytes(ai_dict_to_score(data)))
    assert audit(read_gp(p))["playback"] == [1, 2, 3, 1, 2, 4, 5]
    data["bars"] = [
        b,
        dict(b, directions=["Segno"]),
        dict(b, directions=["ToCoda"]),
        dict(b, directions=["DSAlCoda"]),
        dict(b, directions=["Coda"]),
    ]
    p.write_bytes(export_gp7_bytes(ai_dict_to_score(data)))
    assert audit(read_gp(p))["playback"] == [1, 2, 3, 4, 2, 3, 5]
