"""Cold-start and reuse a release ZIP without the source checkout on sys.path."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import shutil
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile


def smoke(archive):
    with TemporaryDirectory(prefix="fretscan smoke ") as tmp:
        base = Path(tmp)
        with ZipFile(archive) as bundle:
            if bundle.testzip() is not None:
                raise ValueError("ZIP checksum failed")
            bundle.extractall(base)
        skill = base / "fretscan-gp"
        env = dict(os.environ, PYTHONUTF8="1", HOME=tmp, USERPROFILE=tmp)
        for key in ("FRETSCAN_HOME", "PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV"):
            env.pop(key, None)

        def run(*args):
            subprocess.run(
                [sys.executable, str(skill / "scripts/score.py"), *args],
                cwd=base,
                env=env,
                check=True,
            )

        draft = base / "test.tab.json"
        draft.write_text(
            json.dumps(
                {"bars": [{"meter": "4/4", "beats": [{"d": "1", "n": [[1, 0]]}]}]}
            ),
            encoding="utf-8",
        )
        other = shutil.copytree(skill, base / "other-agent" / "fretscan-gp")

        def cold_start(folder):
            return subprocess.run(
                [sys.executable, str(folder / "scripts/score.py"), "check", str(draft)],
                cwd=base,
                env=env,
                check=True,
                stdout=subprocess.PIPE,
            ).stdout

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(cold_start, [skill, other]))
        if sum("正在初始化".encode() in output for output in results) != 1:
            raise RuntimeError("Expected exactly one initial installation")
        if (other / ".venv").exists():
            raise RuntimeError("Second agent created a private environment")
        python = (
            base
            / ".fretscan/venv"
            / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        )
        subprocess.run(
            [
                python,
                "-c",
                "import importlib.util as u; assert all(u.find_spec(m) is None for m in ('fastapi','uvicorn','fretscan.api'))",
            ],
            env=env,
            cwd=skill,
            check=True,
        )
        assert not (skill / ".venv").exists()
        marker = base / ".fretscan/runtime.json"
        skill = other
        before = marker.stat().st_mtime_ns
        env["PIP_NO_INDEX"] = "1"
        run("setup")
        run("export", str(draft))
        run("export", str(draft))
        if {f.name for f in (base / "FretScan导出").iterdir()} != {
            "test.gp",
            "test (2).gp",
        }:
            raise RuntimeError("Incorrect default export layout")
        source = base / "FretScan导出" / "test.gp"
        original = source.read_bytes()
        run("inspect", str(source))
        run("edit", str(source), str(base / "practice.gp"), "--mode", "practice")
        run("inspect", str(base / "practice.gp"))
        assert original == source.read_bytes()
        if before != marker.stat().st_mtime_ns:
            raise RuntimeError("Unexpected reinstall on second run")


if __name__ == "__main__":
    smoke(sys.argv[1])
