"""通用 OpenAI 兼容视觉模型接口测试（离线 MockTransport，支持 Ollama 与云端兼容 API）。"""

from __future__ import annotations

import json

import httpx

from tabforge.config import VlmSettings
from tabforge.recognition import recognize_documents, test_vlm_connection
from tests.fixtures_generator import make_chinese_pop_tab_png, make_numeric_tab_png


def test_vlm_connection_models_and_errors():
    settings = VlmSettings(
        enabled=True,
        base_url="http://127.0.0.1:11434/v1",
        api_key="",
        model="qwen2.5vl:7b",
    )
    ok_transport = httpx.MockTransport(
        lambda req: httpx.Response(200, json={"data": [{"id": "qwen2.5vl:7b"}, {"id": "llama3.2-vision"}]})
    )
    res = test_vlm_connection(settings, transport=ok_transport)
    assert res["ok"] is True
    assert "qwen2.5vl:7b" in res["models"]

    auth_fail = httpx.MockTransport(lambda req: httpx.Response(401, json={"error": "bad key"}))
    res_401 = test_vlm_connection(settings, transport=auth_fail)
    assert res_401["ok"] is False
    assert "API Key" in res_401["message"]


def test_vlm_full_page_recognition_and_fallback():
    png = make_chinese_pop_tab_png()
    payload = {
        "metadata": {
            "title": "视觉模型识别曲",
            "artist": "测试歌手",
            "tempo": 80,
            "capo": 2,
            "time_signature": "4/4",
            "tab_style": "pop_strum",
        },
        "bars": [
            {
                "source_slice": {"x": 0.05, "y": 0.3, "w": 0.9, "h": 0.4},
                "beats": [
                    {"duration": {"base": 4}, "chord": "C", "notes": [{"string": 5, "fret": "x"}], "lyric": "春", "confidence": 0.95},
                    {"duration": {"base": 4}, "notes": [{"string": 3, "fret": "x"}], "lyric": "风", "confidence": 0.95},
                    {"duration": {"base": 4}, "notes": [{"string": 2, "fret": "x"}], "lyric": "十", "confidence": 0.95},
                    {"duration": {"base": 4}, "strum": "down", "lyric": "里", "confidence": 0.95},
                ],
            }
        ],
    }

    def handler(req: httpx.Request) -> httpx.Response:
        body = {"choices": [{"message": {"content": "```json\n" + json.dumps(payload, ensure_ascii=False) + "\n```"}}]}
        return httpx.Response(200, json=body)

    settings = VlmSettings(enabled=True, mode="full", model="qwen2.5vl:7b")
    out = recognize_documents(
        [("vlm.png", png)],
        vlm_settings=settings,
        vlm_transport=httpx.MockTransport(handler),
    )
    assert out.summary["recognition_engine"] == "vlm_full"
    assert out.score.metadata.title == "视觉模型识别曲"
    assert out.score.tracks[0].capo == 2
    assert out.score.tracks[0].bars[0].beats[0].notes[0].fret == 3  # C 和弦 5 弦 3 品
    assert len(out.score.tracks[0].bars[0].beats[3].notes) == 5  # C 和弦下扫 5 根弦

    # 故障时自动降级到本地 CPU，绝不崩溃
    out_fb = recognize_documents(
        [("fallback.png", make_numeric_tab_png())],
        vlm_settings=settings,
        vlm_transport=httpx.MockTransport(lambda req: httpx.Response(503)),
    )
    assert out_fb.summary["bar_count"] == 2
    assert any(w.code == "VLM_FALLBACK" for w in out_fb.score.warnings)
