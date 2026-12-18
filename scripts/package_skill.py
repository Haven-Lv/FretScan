"""Build the standalone Codex skill using tracked engine files only."""

import argparse
from pathlib import Path
import re
import subprocess
import tomllib
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
SKILL = "tabforge-gp"


def package(output: Path, version: str) -> Path:
    if not re.fullmatch(r"v[0-9][A-Za-z0-9._-]*", version):
        raise ValueError("Invalid version tag")
    metadata = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    # RapidOCR requires opencv-python. Installing both variants overwrites cv2.
    requirements = "".join(
        dep.replace("opencv-python-headless", "opencv-python") + "\n"
        for dep in metadata["project"]["dependencies"]
        if not dep.startswith(("fastapi", "uvicorn", "python-multipart"))
    )
    engine = (
        subprocess.check_output(
            ["git", "ls-files", "-z", "--", "tabforge/*.py"], cwd=ROOT
        )
        .decode()
        .strip("\0")
        .split("\0")
    )
    engine = [name for name in engine if not name.startswith("tabforge/api/")]
    if not {
        "tabforge/__main__.py",
        "tabforge/recognition/pipeline.py",
        "tabforge/exporters/gp7_writer.py",
    } <= set(engine):
        raise ValueError("Incomplete engine")
    output.mkdir(parents=True, exist_ok=True)
    dest = output / f"{SKILL}-{version}.zip"
    with ZipFile(dest, "w", compression=ZIP_DEFLATED) as z:
        for name in ("SKILL.md", "agents/openai.yaml", "scripts/score.py"):
            z.write(ROOT / "skills" / SKILL / name, f"{SKILL}/{name}")
        for name in [*engine, "docs/AI_REFINE.md"]:
            z.write(ROOT / name, f"{SKILL}/{name}")
        z.writestr(f"{SKILL}/requirements.txt", requirements)
    return dest


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("version")
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    print(package(args.output, args.version))
