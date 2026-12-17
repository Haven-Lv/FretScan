"""FastAPI 接口与 CLI 端到端集成测试。"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from tabforge.api.app import create_app
from tests.fixtures_generator import make_chinese_pop_tab_png, make_numeric_tab_png


def test_api_full_lifecycle(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("TABFORGE_DATA_DIR", str(tmp_path / "data"))
    client = TestClient(create_app())

    # 1. 健康检查与前端首页
    health = client.get("/api/health").json()
    assert health["status"] == "ok"
    assert health["alphatab_available"] is True
    home = client.get("/")
    assert home.status_code == 200
    assert "TabForge" in home.text

    # 2. 载入中文示例谱、预览、切片、三格式导出
    demo = client.post("/api/sessions/demo")
    assert demo.status_code == 200
    d = demo.json()
    sid = d["session_id"]
    assert d["summary"]["bar_count"] == 4

    assert client.get(f"/api/sessions/{sid}/preview.gp").status_code == 200
    assert client.get(f"/api/sessions/{sid}/pages/0").status_code == 200
    assert client.get(f"/api/sessions/{sid}/bars/0/slice").status_code == 200

    for fmt in ("gp", "gp5", "musicxml"):
        resp = client.get(f"/api/sessions/{sid}/export/{fmt}")
        assert resp.status_code == 200
        assert len(resp.content) > 200
        assert "filename*=UTF-8''" in resp.headers["content-disposition"]

    # 3. 实时改谱：把第 1 小节第 1 拍和弦从 C 改为 Am，验证 × 拨弦与扫弦同步重算！
    score = d["score"]
    score["tracks"][0]["bars"][0]["beats"][0]["chord"] = "Am"
    saved = client.put(f"/api/sessions/{sid}/score", json=score)
    assert saved.status_code == 200
    updated_bar0 = saved.json()["score"]["tracks"][0]["bars"][0]
    # Am 5 弦为空弦 0 品（原 C 为 3 品）
    assert updated_bar0["beats"][0]["notes"][0]["fret"] == 0
    # 第 5 拍下扫应包含 Am 的 5 弦 0 品，而不是 C 的 5 弦 3 品
    strum_s5 = next(n for n in updated_bar0["beats"][4]["notes"] if n["string"] == 5)
    assert strum_s5["fret"] == 0

    # 4. 多图上传、排序、识别闭环
    up = client.post(
        "/api/sessions",
        files=[
            ("files", ("p1.png", make_numeric_tab_png(), "image/png")),
            ("files", ("p2.png", make_chinese_pop_tab_png(), "image/png")),
        ],
    )
    assert up.status_code == 200
    up_data = up.json()
    s2 = up_data["session_id"]
    fids = [f["file_id"] for f in up_data["files"]]
    assert len(fids) == 2

    # 调换顺序再调回
    reordered = client.put(f"/api/sessions/{s2}/files/order", json={"file_ids": [fids[1], fids[0]]})
    assert [f["file_id"] for f in reordered.json()["files"]] == [fids[1], fids[0]]

    rec = client.post(f"/api/sessions/{s2}/recognize", json={"tab_style": "auto", "engine_mode": "cpu"})
    assert rec.status_code == 200
    assert rec.json()["summary"]["bar_count"] == 4

    # 5. 清空/删除会话
    deleted = client.delete(f"/api/sessions/{s2}")
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True
    assert client.get(f"/api/sessions/{s2}").status_code == 404


def test_cli_convert_command(tmp_path: Path):
    p1 = tmp_path / "num.png"
    p2 = tmp_path / "pop.png"
    out_gp = tmp_path / "out.gp"
    p1.write_bytes(make_numeric_tab_png())
    p2.write_bytes(make_chinese_pop_tab_png())

    proc = subprocess.run(
        [sys.executable, "-m", "tabforge", "convert", str(p1), str(p2), "-o", str(out_gp)],
        capture_output=True,
        text=True,
        check=True,
    )
    assert out_gp.is_file() and out_gp.stat().st_size > 500
    assert "4 小节" in proc.stdout
