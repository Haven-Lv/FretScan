import json
import os
import time
import sys
import subprocess
from pathlib import Path
import importlib.util

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "skills/fretscan-gp/scripts/score.py"


@pytest.fixture
def score(tmp_path):
    spec = importlib.util.spec_from_file_location("score", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.HOME = tmp_path / ".fretscan"
    return module


def test_job_export(score, tmp_path):
    folder = tmp_path / "图谱"
    folder.mkdir()
    source = folder / "曲谱.png"
    source.touch()
    work = score.new_work([source], None)
    assert work.parent == score.HOME / "temp"
    assert score.retention() == 7
    draft = work / "review.tab.json"
    assert score.default_output(draft, {}) == folder / "FretScan导出/曲谱.gp"
    data = {
        "metadata": {"title": "成都"},
        "bars": [{"meter": "4/4", "beats": [{"d": "1", "n": [[1, 0]]}]}],
    }
    draft.write_text(json.dumps(data))

    def export(*args, success=True):
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys;sys.path.insert(0,sys.argv.pop(1));import score;"
                "score.environment=lambda root: sys.executable;score.main()",
                SCRIPT.parent,
                "export",
                draft,
                *args,
            ],
            cwd=tmp_path,
            env=dict(os.environ, HOME=str(tmp_path), USERPROFILE=str(tmp_path)),
            capture_output=True,
        )
        assert (result.returncode == 0) == success, result.stderr

    export()
    out = folder / "FretScan导出"
    first = out / "成都.gp"
    assert first.read_bytes().startswith(b"PK")
    first.write_bytes(b"original")
    export()
    assert first.read_bytes() == b"original"
    assert {f.name for f in out.iterdir()} == {"成都.gp", "成都 (2).gp"}
    assert set(folder.iterdir()) == {source, out}
    export("--format", "gp5")
    export("--format", "musicxml")
    assert (out / "成都.gp5").is_file() and (out / "成都.musicxml").is_file()
    chosen = tmp_path / "custom.gp"
    export(chosen)
    export(chosen, success=False)
    assert chosen.is_file()
    data["bars"][0]["beats"][0]["d"] = "4"
    draft.write_text(json.dumps(data))
    export(success=False)
    assert draft.exists() and not (out / "成都 (3).gp").exists()


def test_cleanup_scope_and_retention(score, tmp_path):
    old = time.time() - 8 * 86400
    inputs = [tmp_path / "图谱" / "1.png", tmp_path / "图谱" / "2.png"]
    jobs = [score.new_work(inputs, None) for _ in range(5)]
    expired, recent, extra, manual, unmarked = jobs
    assert score.default_output(recent / "review.tab.json", {}).name == "图谱.gp"
    for job in jobs:
        (job / "pages").mkdir()
        (job / "pages/page_1.png").touch()
        (job / "systems").mkdir()
        (job / "systems/p1_r1.png").touch()
        (job / "review.tab.json").touch()
    (extra / "保留.gp").touch()
    (unmarked / score.JOB).unlink()
    (manual / score.JOB).write_text('{"managed": null}')
    for job in jobs:
        for f in [*job.rglob("*"), job]:
            os.utime(f, (old, old))
    (recent / "review.tab.json").touch()
    config = score.HOME / "config.json"
    config.write_text('{"retention_days":0}')
    score.new_work(inputs, None)
    assert expired.exists()
    config.write_text('{"retention_days":7}')
    score.new_work(inputs, None)
    assert not expired.exists()
    assert all(j.exists() for j in jobs[1:])
    assert (extra / "保留.gp").exists()
    assert score.new_work(inputs, tmp_path / "custom") == tmp_path / "custom"


def test_names_and_links(score, tmp_path):
    assert score.safe_name("CON") == "_CON"
    assert score.safe_name("三/四:五?") == "三_四_五_"
    job = score.new_work([tmp_path / "song.pdf"], None)
    actual = tmp_path / "precious"
    actual.mkdir()
    (actual / "page_1.png").touch()
    try:
        (job / "pages").symlink_to(actual, target_is_directory=True)
    except OSError:
        return
    old = time.time() - 9 * 86400
    for f in (job / score.JOB, job, actual / "page_1.png", actual):
        os.utime(f, (old, old))
    score.cleanup(7)
    assert (actual / "page_1.png").is_file()


def test_slice_and_patch(score, tmp_path):
    draft = tmp_path / "review.tab.json"
    initial = {
        "format": "fretscan-ai-v1",
        "metadata": {"title": "测试", "tempo": 100},
        "chords": {"G": "320003", "Chord1": "300x30"},
        "bars": [
            {
                "bar": 1,
                "page": 1,
                "row": 1,
                "meter": "4/4",
                "beats": [{"d": "1", "chord": "G", "strum": "down"}],
            },
            {
                "bar": 2,
                "page": 1,
                "row": 1,
                "meter": "4/4",
                "beats": [{"d": "2", "chord": "Chord1", "strum": "down"}],
            },
            {
                "bar": 3,
                "page": 2,
                "row": 1,
                "meter": "4/4",
                "beats": [{"d": "1", "chord": "G", "strum": "down"}],
            },
        ],
    }
    draft.write_text(json.dumps(initial, ensure_ascii=False), encoding="utf-8")

    def run_score(*args, stdin_text=None):
        return subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys;sys.path.insert(0,sys.argv.pop(1));import score;"
                "score.environment=lambda root: sys.executable;score.main()",
                str(SCRIPT.parent),
                *args,
            ],
            input=stdin_text,
            cwd=tmp_path,
            env=dict(
                os.environ,
                PYTHONUTF8="1",
                HOME=str(tmp_path),
                USERPROFILE=str(tmp_path),
            ),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )

    slc = run_score("slice", str(draft), "--page", "1")
    assert slc.returncode == 0, slc.stderr
    sliced = json.loads(slc.stdout)
    assert sliced["selected_range"] == "1-2" and len(sliced["bars"]) == 2

    # 插入漏识页，并在原页序内保存复核结论。
    sparse = tmp_path / "sparse.tab.json"
    bar = {"beats": [{"d": "1", "n": [[1, 0]]}]}
    sparse.write_text(
        json.dumps(
            {
                "bars": [dict(bar, page=1), dict(bar, page=3)],
                "recognition": {
                    "pages": [{}, {"expected": 2}, {}],
                    "meter_conflict": True,
                },
            }
        ),
        encoding="utf-8",
    )
    missing = run_score("slice", str(sparse), "--page", "2")
    assert json.loads(missing.stdout)["bars"] == []
    correction = {
        "replace_bars": {"page": 2, "bars": [bar]},
        "review": {"pages": {"2": {"expected": 1}}, "meter_reviewed": True},
    }
    patched = run_score("patch", str(sparse), "-", stdin_text=json.dumps(correction))
    assert patched.returncode == 0, patched.stderr
    repaired = json.loads(sparse.read_text(encoding="utf-8"))
    assert [b["page"] for b in repaired["bars"]] == [1, 2, 3]
    assert repaired["recognition"]["meter_reviewed"]
    assert repaired["recognition"]["pages"][1]["expected"] == 1

    # 非法补丁失败时必须回滚，不得损坏原稿。
    before = draft.read_text(encoding="utf-8")
    bad = run_score(
        "patch",
        str(draft),
        "-",
        stdin_text=json.dumps(
            {"update_bars": [{"bar": 2, "beats": [{"d": "bad", "strum": "down"}]}]}
        ),
    )
    assert bad.returncode != 0
    assert draft.read_text(encoding="utf-8") == before

    # 按页替换支持增删小节自动重排编号，并清理占位和弦。
    ok = run_score(
        "patch",
        str(draft),
        "-",
        stdin_text=json.dumps(
            {
                "metadata": {"tempo": 72},
                "chords": {"Chord1": None},
                "replace_bars": {
                    "page": 1,
                    "bars": [
                        {
                            "row": 1,
                            "meter": "4/4",
                            "beats": [{"d": "1", "chord": "G", "strum": "down"}],
                        }
                    ],
                },
            },
            ensure_ascii=False,
        ),
    )
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert "全谱剩余告警 0 条" in ok.stdout
    after = json.loads(draft.read_text(encoding="utf-8"))
    assert len(after["bars"]) == 2 and [b["bar"] for b in after["bars"]] == [1, 2]
    assert after["metadata"]["tempo"] == 72 and "Chord1" not in after["chords"]

    # 支持多段 replace_bars 列表，且在未改变总小节数时可与 update_bars 同次合并提交。
    combo = run_score(
        "patch",
        str(draft),
        "-",
        stdin_text=json.dumps(
            {
                "replace_bars": [
                    {
                        "from": 1,
                        "to": 1,
                        "bars": [
                            {
                                "page": 1,
                                "row": 1,
                                "meter": "4/4",
                                "beats": [{"d": "1", "chord": "G", "strum": "up"}],
                            }
                        ],
                    }
                ],
                "update_bars": [
                    {
                        "bar": 2,
                        "meter": "4/4",
                        "beats": [{"d": "1", "chord": "G", "strum": "up"}],
                    }
                ],
            },
            ensure_ascii=False,
        ),
    )
    assert combo.returncode == 0, combo.stdout + combo.stderr
    after2 = json.loads(draft.read_text(encoding="utf-8"))
    assert [b["beats"][0]["strum"] for b in after2["bars"]] == ["up", "up"]

    # 若 replace_bars 与 update_bars 冲突于同一小节，则报错并回滚。
    conflict = run_score(
        "patch",
        str(draft),
        "-",
        stdin_text=json.dumps(
            {
                "replace_bars": {
                    "from": 1,
                    "to": 1,
                    "bars": [{"meter": "4/4", "beats": [{"d": "1", "strum": "down"}]}],
                },
                "update_bars": [
                    {"bar": 1, "meter": "4/4", "beats": [{"d": "1", "strum": "up"}]}
                ],
            },
            ensure_ascii=False,
        ),
    )
    assert conflict.returncode != 0


def test_verify_rejects_non_integer_chord_ids_and_mismatch(score, tmp_path):
    import zipfile
    from fretscan.exporters import export_gp7_bytes
    from fretscan.models.ai_format import ai_dict_to_score

    data = {
        "chords": {"G": "320003", "D/F#": "200232"},
        "bars": [
            {
                "meter": "4/4",
                "beats": [
                    {"d": "2", "chord": "G", "strum": "down"},
                    {"d": "2", "chord": "D/#F", "strum": "up"},
                ],
            }
        ],
    }
    good = tmp_path / "good.gp"
    good.write_bytes(export_gp7_bytes(ai_dict_to_score(data)))
    score.verify(good, data)

    # 篡改为字符串和弦 ID 时，verify 必须报错拦截
    bad_str = tmp_path / "bad_str.gp"
    with zipfile.ZipFile(good) as src, zipfile.ZipFile(bad_str, "w") as dst:
        for info in src.infolist():
            raw = src.read(info.filename)
            if info.filename == "Content/score.gpif":
                raw = raw.replace(b'id="0"', b'id="G"').replace(
                    b"<![CDATA[0]]>", b"<![CDATA[G]]>"
                )
            dst.writestr(info, raw)
    with pytest.raises(ValueError, match="非整数"):
        score.verify(bad_str, data)

    # 篡改 Beat 引用让所有和弦塌缩为 ID 0 时，verify 必须报错拦截
    bad_collapse = tmp_path / "bad_collapse.gp"
    with zipfile.ZipFile(good) as src, zipfile.ZipFile(bad_collapse, "w") as dst:
        for info in src.infolist():
            raw = src.read(info.filename)
            if info.filename == "Content/score.gpif":
                raw = raw.replace(b"<![CDATA[1]]>", b"<![CDATA[0]]>")
            dst.writestr(info, raw)
    with pytest.raises(ValueError, match="不匹配"):
        score.verify(bad_collapse, data)
