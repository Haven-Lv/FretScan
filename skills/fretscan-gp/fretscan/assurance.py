"""Source expectations, progress and independent readback checks (standard library)."""

from collections import Counter
from dataclasses import dataclass, field
from time import monotonic
from itertools import zip_longest
import re


def text_marks(text):
    if re.search(r"\blet\s*ring\b|全曲延音", text, re.I):
        yield "let_ring"
    if re.search(r"\b(?:d[. ]*[sc]\b|da[l]?\s*(?:segno|capo)|to\s*coda)", text, re.I):
        yield "jump"


def validate(plan, count):
    if not isinstance(plan, dict) or set(plan) - {
        "playback",
        "source",
        "effects",
        "approximations",
        "lyric_lines",
        "let_ring",
    }:
        raise ValueError(
            "expect 仅支持 playback/source/effects/approximations/lyric_lines/let_ring"
        )
    if "playback" in plan:
        route = plan["playback"]
        if (
            not isinstance(route, list)
            or not route
            or any(type(i) is not int or not 1 <= i <= count for i in route)
        ):
            raise ValueError("playback 须按演奏顺序逐节列出有效小节号")
        if not isinstance(plan.get("source"), str) or not plan["source"].strip():
            raise ValueError("请记录独立的原图路线依据 source")
    if "lyric_lines" in plan and (
        type(plan["lyric_lines"]) is not int or not 0 <= plan["lyric_lines"] <= 5
    ):
        raise ValueError("lyric_lines 须为 0–5")
    if "let_ring" in plan and type(plan["let_ring"]) is not bool:
        raise ValueError("let_ring 须为布尔值")
    for key in ("effects", "approximations"):
        if not isinstance(plan.get(key, []), list):
            raise ValueError(key + " 须为列表")
        for item in plan.get(key, []):
            if (
                not isinstance(item, dict)
                or type(item.get("bar")) is not int
                or not 1 <= item["bar"] <= count
            ):
                raise ValueError(key + " 需要有效 bar")
            if key == "approximations":
                if not isinstance(item.get("note"), str) or not item["note"].strip():
                    raise ValueError("近似处理请注明 note")
            elif (
                item.get("kind")
                not in ("let_ring", "tie", "brush", "hopo", "arpeggio", "grace")
                or type(item.get("beat")) is not int
                or item["beat"] < 1
            ):
                raise ValueError("effects 需要 kind、bar、beat")


def compare_route(expected, actual):
    """Compare by visit, including prematurely ended or extra passages."""
    if not expected:
        return {"status": "unverified"}
    visits = Counter()
    previous = None
    for step, (x, y) in enumerate(zip_longest(expected, actual), 1):
        if x != y:
            return dict(
                status="mismatch",
                step=step,
                from_bar=previous,
                visit=visits[previous] or 1,
                expected=x,
                actual=y,
            )
        previous = x
        visits[x] += 1
    return {"status": "matched", "steps": len(actual)}


def inspect_delivery(plan, gp):
    route = compare_route(plan.get("playback"), gp["playback"])
    warnings = list(gp.get("text_only", []))
    for item in plan.get("effects", []):
        if [1, item["bar"], item["beat"]] not in gp.get("effects", {}).get(
            item["kind"], []
        ):
            warnings.append(dict(item, reason="missing_effect"))
    if "let_ring" in plan:
        if (
            plan["let_ring"] and (not gp["notes"] or gp["let_ring"] != gp["notes"])
        ) or (not plan["let_ring"] and gp["let_ring"]):
            warnings.append(
                dict(kind="let_ring", actual=gp["let_ring"], notes=gp["notes"])
            )
    if "lyric_lines" in plan:
        lines = {int(k.split(".")[1]) for k in gp["lyric_bars"] if k.startswith("1.")}
        if lines != set(range(1, plan["lyric_lines"] + 1)):
            warnings.append(dict(kind="lyric_lines", actual=sorted(lines)))
    return dict(
        route=route,
        deviations=warnings,
        approximations=plan.get("approximations", []),
        status="needs_review"
        if route["status"] != "matched" or warnings or plan.get("approximations")
        else "matched",
    )


def progress(data, report, previous=None):
    """For hosts: remember token across tool calls, including calls outside the CLI."""
    from .review import stamp

    token = stamp(data)[:20]
    pending = report["pending"]
    if pending:
        step = f"slice --page {pending[0]} --summary，对图并提交局部修改或复核依据"
    elif report.get("issues"):
        step = "修正 check 列出的阻塞项"
    else:
        step = "检查本轮交付凭据，尚未导出时执行 check 和 export"
    if token == previous:
        step = "未检测到新修订或确认。请提交局部进展或说明阻塞，避免重复读图。" + step
    return dict(token=token, unchanged=token == previous, pending=pending, next=step)


def summary(report):
    return {
        **{
            k: report[k]
            for k in (
                "pending",
                "structural_check",
                "route",
                "approximations",
                "progress",
                "delivery",
                "audition",
            )
            if k in report
        },
        "issue_count": len(report.get("issues", [])),
        "issues": report.get("issues", [])[:8],
        "pages": [
            {
                k: v
                for k, v in page_summary(row).items()
                if k not in ("findings", "more")
            }
            for row in report["pages"]
        ],
    }


def page_summary(row):
    findings = row.get("findings", [])
    return {
        **{
            k: row[k]
            for k in ("page", "bars", "confirmed", "risks", "receipt")
            if k in row
        },
        "changed": [x["bar"] or -x["source"] for x in row["changes"]],
        "finding_count": len(findings),
        "findings": findings[:6],
        "more": len(findings) > 6,
    }


@dataclass
class ProgressGuard:
    """Host-side watchdog. Feed tool observations and independent timer ticks."""

    idle_seconds: float = 300
    max_reads: int = 6
    max_tokens: int | None = None
    last_change: float = field(default_factory=monotonic)
    token: str | None = None
    reads: int = 0

    def observe(self, progress, *, read=False, output_tokens=0, now=None):
        now = monotonic() if now is None else now
        if progress["token"] != self.token:
            self.last_change = now
            self.reads = 0
            self.token = progress["token"]
        self.reads += int(read)
        if self.max_tokens is not None and output_tokens >= self.max_tokens:
            reason = "output_limit"
        elif now - self.last_change >= self.idle_seconds:
            reason = "idle"
        elif self.reads >= self.max_reads:
            reason = "repeated_reads"
        else:
            return None
        return dict(reason=reason, next=progress["next"], pending=progress["pending"])
