"""CLI 端到端集成测试。"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from tests.fixtures_generator import make_chinese_pop_tab_png, make_numeric_tab_png


def test_cli_convert_command(tmp_path: Path):
    p1 = tmp_path / "num.png"
    p2 = tmp_path / "pop.png"
    out_gp = tmp_path / "out.gp"
    p1.write_bytes(make_numeric_tab_png())
    p2.write_bytes(make_chinese_pop_tab_png())

    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "tabforge",
            "convert",
            str(p1),
            str(p2),
            "-o",
            str(out_gp),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert out_gp.is_file() and out_gp.stat().st_size > 500
    assert "4 小节" in proc.stdout


def test_cli_without_subcommand():
    proc = subprocess.run(
        [sys.executable, "-m", "tabforge"], capture_output=True, timeout=10
    )
    assert proc.returncode == 2
    assert all(name in proc.stderr for name in (b"extract", b"build", b"convert"))
