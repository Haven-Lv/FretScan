"""Original synthetic examples, independent of user files."""

import numpy as np
from fretscan.recognition.raster_pipeline import _choose_systems
from fretscan.recognition.pdf_vector import parse_metadata_from_lines, header_count
from fretscan.models.ai_format import ai_dict_to_score, review_issues, score_to_ai_dict


def test_pagination_is_not_meter():
    assert "time_signature" not in parse_metadata_from_lines(["1 / 2", "Page 2/4"])
    assert parse_metadata_from_lines(["6/8", "1 / 4"])["time_signature"] == (6, 8)
    assert parse_metadata_from_lines(["拍号 1/2"])["time_signature"] == (1, 2)
    assert header_count(["Bars 03–17"]) == 15
    assert header_count(["2024-03-04", "1/4"]) is None


def test_faint_outer_lines_and_short_last_system():
    img = np.full((880, 1200), 255, dtype=np.uint8)
    for i in range(6):
        for y, end in [(100, 1100), (700, 305)]:
            img[y + i * 15 : y + i * 15 + 2, 50:end] = 195 if i in (0, 5) else 10
    _, _, rows, method = _choose_systems(img)
    assert [len(s[0]) for s in rows] == [6, 6]
    assert method.startswith("retry")
    img[100:103, :] = img[175:178, :] = 255
    img[600:] = 255
    assert len(_choose_systems(img)[2][0][0]) == 4


def test_missing_pages_survive_json_round_trip():
    data = {
        "recognition": {"pages": [{"expected": 2}, {}, {}]},
        "bars": [{"page": 1, "beats": [{"d": "1", "n": [[1, 0]]}]}],
    }
    score = ai_dict_to_score(score_to_ai_dict(ai_dict_to_score(data)))
    assert sorted(i["code"] for i in review_issues(score)) == [
        "MISSING_PAGE",
        "MISSING_PAGE",
        "PAGE_COUNT",
    ]
    score.recognition["pages"] = [
        {"expected": 1},
        {"non_music": True},
        {"non_music": True},
    ]
    assert not review_issues(score)
