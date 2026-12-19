"""Build the standalone Codex skill using tracked engine files only."""

import argparse
from pathlib import Path
import re
import subprocess
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
SKILL = "fretscan-gp"


def package(output: Path, version: str) -> Path:
    if not re.fullmatch(r"v[0-9][A-Za-z0-9._-]*", version):
        raise ValueError("Invalid version tag")
    source = ROOT / "skills" / SKILL
    files = (
        subprocess.check_output(["git", "ls-files", "-z", "--", "."], cwd=source)
        .decode()
        .strip("\0")
        .split("\0")
    )
    if not {
        "SKILL.md",
        "scripts/score.py",
        "requirements.txt",
        "docs/AI_REFINE.md",
        "docs/SCHEMA.md",
        "fretscan/__main__.py",
        "fretscan/recognition/pipeline.py",
        "fretscan/exporters/gp7_writer.py",
    } <= set(files):
        raise ValueError("Incomplete skill")
    output.mkdir(parents=True, exist_ok=True)
    dest = output / f"{SKILL}-{version}.zip"
    with ZipFile(dest, "w", compression=ZIP_DEFLATED) as z:
        for name in files:
            z.write(source / name, f"{SKILL}/{name}")
    return dest


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("version")
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    print(package(args.output, args.version))
