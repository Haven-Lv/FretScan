"""合成短符杆及连杠，不依赖 OCR。"""

import numpy as np
import pytest

from tabforge.models.score import Bar, Beat
from tabforge.recognition.pipeline import _initial_meter, _inherit_meter
from tabforge.recognition.raster_pipeline import _RasterResult, _rhythm


def read_band(groups, gap=20, double=False):
    xs = [gap * (2 * i + 1) for i in range(sum(groups))]
    ink = np.zeros((gap * 3, xs[-1] + gap), dtype=np.uint8)
    start = 0
    for size in groups:
        end = start + size
        left, right = xs[start], xs[end - 1]
        for x in xs[start:end]:
            ink[gap // 2 : gap, x : x + 2] = 255
        ink[gap : gap + gap // 4, left : right + 1] = 255
        if double and start == 0:
            ink[gap // 2 : gap // 2 + gap // 4, left : right + 1] = 255
        start = end
    ink[2 * gap : 2 * gap + gap // 4, :] = 255  # 歌词横画
    bar = Bar(index=0, beats=[Beat() for _ in xs])
    votes = []
    rhythm = _rhythm(bar, xs, ink.shape[1], ink, 0, gap, votes)
    return bar, votes, rhythm


@pytest.mark.parametrize(
    "groups,meter",
    [
        ([3, 3], (6, 8)),
        ([2, 2, 2], (3, 4)),
        ([2, 2], (2, 4)),
        ([4, 4], (4, 4)),
        ([3, 3, 3], (9, 8)),
        ([3, 3, 3, 3], (12, 8)),
    ],
)
@pytest.mark.parametrize("gap", [12, 24])
def test_beam_grouping(groups, meter, gap):
    bar, votes, rhythm = read_band(groups, gap)
    assert votes == [meter]
    pages = [_RasterResult(bars=[bar], meter_votes=votes) for _ in range(3)]
    assert _initial_meter(pages) == meter
    _inherit_meter(bar, meter, rhythm)
    assert all(b.duration.base == 8 and b.duration.dots == 0 for b in bar.beats)
    assert bar.actual_quarter_beats() == bar.expected_quarter_beats()


def test_double_beam_and_irregular_groups():
    bar, votes, _ = read_band([2, 3], double=True)
    assert [b.duration.base for b in bar.beats] == [16, 16, 8, 8, 8]
    assert not votes
    assert not read_band([3, 2, 3])[1]


def test_meter_priority_and_weak_evidence():
    page = _RasterResult(meter_votes=[(6, 8)] * 2)
    assert _initial_meter([page]) == (4, 4)
    page.meter_votes.append((6, 8))
    assert _initial_meter([page, _RasterResult(time_signature=(3, 4))]) == (3, 4)
    assert _initial_meter([page, _RasterResult(meter_votes=[(3, 4)] * 3)]) == (4, 4)
    page.bars = [Bar(index=i) for i in range(12)]
    assert _initial_meter([page]) == (4, 4)


def test_quarter_and_flagged_eighth():
    ink = np.zeros((60, 120), dtype=np.uint8)
    ink[10:46, 20:23] = 255
    ink[10:46, 70:73] = 255
    ink[18:33, 79:82] = 255
    ink[32:34, 72:81] = 255
    bar = Bar(index=0, beats=[Beat(), Beat()])
    _rhythm(bar, [21, 71], 110, ink, 0, 20)
    assert [b.duration.base for b in bar.beats] == [4, 8]
