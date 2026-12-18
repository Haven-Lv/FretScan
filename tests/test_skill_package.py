"""Check the distribution boundary and first-run behavior without network access."""

import importlib.util
from pathlib import Path
import subprocess
import tomllib
from zipfile import ZipFile

import pytest

from scripts.package_skill import ROOT, package


@pytest.fixture
def bundled(tmp_path):
    archive = package(tmp_path, "v0.1.0")
    with ZipFile(archive) as z:
        assert z.testzip() is None
        assert all(name.startswith("tabforge-gp/") for name in z.namelist())
        z.extractall(tmp_path)
    return tmp_path / "tabforge-gp"


def test_bundle_files(bundled):
    files = {
        p.relative_to(bundled).as_posix() for p in bundled.rglob("*") if p.is_file()
    }
    core = {name for name in files if name.startswith("tabforge/")}
    assert {
        "tabforge/__main__.py",
        "tabforge/formats.py",
        "tabforge/recognition/pipeline.py",
        "tabforge/exporters/gp7_writer.py",
    } <= core
    assert not any(
        name.startswith(("tabforge/api/", "tabforge/static/")) for name in files
    )
    assert "tabforge/recognition/cancel.py" in files
    assert all(name.endswith(".py") for name in core)
    assert files - core == {
        "SKILL.md",
        "scripts/score.py",
        "agents/openai.yaml",
        "docs/AI_REFINE.md",
        "requirements.txt",
    }
    deps = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf8"))[
        "project"
    ]["dependencies"]
    requirements = (bundled / "requirements.txt").read_text().splitlines()
    assert requirements == [
        d.replace("opencv-python-headless", "opencv-python")
        for d in deps
        if not d.startswith(("fastapi", "uvicorn", "python-multipart"))
    ]
    assert len([d for d in requirements if d.startswith("opencv-")]) == 1


def test_bootstrap_retry_and_reuse(bundled, monkeypatch):
    spec = importlib.util.spec_from_file_location("score", bundled / "scripts/score.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setenv("TABFORGE_HOME", str(ROOT))
    assert mod.project(None) == bundled
    assert mod.project(str(ROOT)) == ROOT
    env = bundled / ".venv"
    marker = env / ".tabforge-ready"
    commands = []

    def fake(cmd, **kwargs):
        commands.append(cmd)
        if "venv" in cmd:
            python = env / (
                "Scripts/python.exe" if mod.os.name == "nt" else "bin/python"
            )
            python.parent.mkdir(parents=True)
            python.touch()
            (env / "pyvenv.cfg").touch()
        elif len(commands) == 2:
            raise subprocess.CalledProcessError(1, cmd)

    monkeypatch.setattr(subprocess, "run", fake)
    with pytest.raises(subprocess.CalledProcessError):
        mod.environment(bundled)
    assert not marker.exists()
    python = mod.environment(bundled)
    assert marker.exists() and Path(python).is_relative_to(env)
    assert len(commands) == 4
    assert mod.environment(bundled) == python
    assert len(commands) == 4
    with (bundled / "requirements.txt").open("a") as file:
        file.write("example\n")
    mod.environment(bundled)
    assert len(commands) == 6
