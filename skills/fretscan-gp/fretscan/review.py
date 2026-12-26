"""Evidence for review of extracted scores. Standard library only (also used by score.py)."""

import hashlib
import json
from collections import defaultdict
from difflib import SequenceMatcher

FORM = ("repeat_start", "repeat_end", "volta", "directions")
FIELDS = (
    "d",
    "n",
    "rest",
    "strum",
    "chord",
    "frets",
    "fingers",
    "barres",
    "base_fret",
    "lyrics",
    "lyric",
    "text",
    "dynamic",
)


def stamp(value):
    blob = json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    ).encode()
    return hashlib.sha256(blob).hexdigest()


def baseline(draft, data):
    """Only the managed workflow has an immutable sibling initial extraction."""
    raw = draft.with_name("raw.tab.json")
    rec = data.get("recognition", {})
    if (
        not rec.get("pages")
        and not rec.get("review_required")
        and not (draft.name == "review.tab.json" and raw.exists())
    ):
        return None
    if not raw.is_file() or raw.is_symlink():
        if rec.get("review_required"):
            raise ValueError("缺少原始 raw.tab.json，恢复工作目录后再复核")
        return None
    initial = json.loads(raw.read_text(encoding="utf-8-sig"))
    pages = initial.get("recognition", {}).get("pages", [])
    if not pages:
        if rec.get("review_required"):
            raise ValueError("底稿缺少分页记录")
        return None
    if len(pages) != len(rec.get("pages", [])):
        raise ValueError("原始页数改变，无法验证覆盖范围")
    if rec.get("baseline") and stamp(initial) != rec["baseline"]:
        raise ValueError("原始底稿已变化，请恢复匹配的 raw.tab.json")
    return initial


def notes(b):
    ns = b.get("n", [])
    if isinstance(ns, dict) or (ns and not isinstance(ns[0], (list, dict))):
        ns = [ns]
    return sorted(
        (str(n.get("string")), str(n.get("fret")))
        if isinstance(n, dict)
        else (str(n[0]), str(n[1]))
        for n in ns
    )


def music(bar):
    return tuple(
        (str(b.get("d", "8")), b.get("strum"), bool(b.get("rest")), tuple(notes(b)))
        for b in bar.get("beats", [])
    )


def similar(bars):
    """Index single-event variants by the other events. Ignore words, require matching harmony."""
    groups = defaultdict(dict)
    for idx, bar in enumerate(bars, 1):
        events = music(bar)
        if not 4 <= len(events) <= 96 or sum(bool(e[3]) for e in events) < 3:
            continue
        anchor = (bar.get("meter"), tuple(b.get("chord") for b in bar["beats"]))
        for j, ev in enumerate(events):
            key = (anchor, j, events[:j], events[j + 1 :])
            groups[key].setdefault(ev, []).append(idx)
    result = defaultdict(list)
    for (_, j, _, _), variants in groups.items():
        if len(variants) < 2:
            continue
        ranked = sorted(variants.values(), key=len, reverse=True)
        for group in ranked:
            other = ranked[1] if group is ranked[0] else ranked[0]
            if len(group) > len(other):
                continue
            for i in group:
                result[i].append(
                    dict(beat=j + 1, compare=other[:4], occurrences=len(other))
                )
    # Also compare the middle of repeated three-bar phrases, including a dropped attack.
    phrases = defaultdict(list)
    patterns = [music(b) for b in bars]
    for i in range(1, len(bars) - 1):
        left, right = patterns[i - 1], patterns[i + 1]
        if len(left) < 3 or len(right) < 3 or left == right or not patterns[i]:
            continue
        phrases[(left, right, bars[i].get("meter"))].append(i)
    for indices in phrases.values():
        if len(indices) < 2:
            continue
        representatives = {}
        for i in indices:
            representatives.setdefault(patterns[i], []).append(i + 1)
        if len(representatives) < 2:
            continue
        ranked = sorted(representatives.items(), key=lambda x: len(x[1]), reverse=True)
        for seq, positions in ranked:
            other, refs = ranked[1] if positions is ranked[0][1] else ranked[0]
            if len(positions) > len(refs) or abs(len(seq) - len(other)) > 1:
                continue
            if (
                max(len(seq), len(other)) > 96
                or SequenceMatcher(None, seq, other, autojunk=False).ratio() < 0.55
            ):
                continue
            for pos in positions:
                if not result[pos]:
                    result[pos].append(
                        dict(scope="phrase", compare=refs[:4], occurrences=len(refs))
                    )
    return result


def diff_bar(a, b):
    changes = {}
    for k in (*FORM, "meter", "tempo", "is_anacrusis", "section"):
        if a.get(k) != b.get(k):
            changes[k] = [a.get(k), b.get(k)]
    before = a.get("beats", [])
    after = b.get("beats", [])
    edits = []
    for j in range(max(len(before), len(after))):
        x = before[j] if j < len(before) else {}
        y = after[j] if j < len(after) else {}
        fields = {k: [x.get(k), y.get(k)] for k in FIELDS if x.get(k) != y.get(k)}
        if fields:
            edits.append(dict(beat=j + 1, fields=fields))
    if edits:
        changes["beats"] = edits
    return changes


def compare(before, after):
    """Align per page, so an inserted bar does not turn the rest of a piece into edits."""
    diff = []

    def pair(i, j):
        old = before[i] if i is not None else {}
        new = after[j] if j is not None else {}
        changes = diff_bar(old, new)
        if changes or not old or not new:
            diff.append(
                dict(source=old.get("bar"), bar=new.get("bar"), changes=changes)
            )

    if len(before) == len(after):
        for i in range(len(before)):
            pair(i, i)
    else:
        match = SequenceMatcher(
            None, list(map(music, before)), list(map(music, after)), autojunk=False
        )
        for _, i, end, j, last in match.get_opcodes():
            for k in range(max(end - i, last - j)):
                pair(i + k if i + k < end else None, j + k if j + k < last else None)
    return diff


def risk_codes(diff):
    risks = set()
    for item in diff:
        if not item["source"] or not item["bar"]:
            risks.add("BAR_COUNT")
        changes = item["changes"]
        if any(k in changes for k in FORM):
            risks.add("FORM")
        if changes.keys() & {"meter", "tempo", "is_anacrusis"}:
            risks.add("RHYTHM")
        for beat in changes.get("beats", []):
            fields = beat["fields"]
            if "n" in fields:
                risks.add("NOTES")
            if fields.keys() & {"d", "rest", "strum"}:
                risks.add("RHYTHM")
            if fields.keys() & {"chord", "frets", "fingers", "barres", "base_fret"}:
                risks.add("CHORD")
            if fields.keys() & {"lyric", "lyrics"}:
                risks.add("LYRICS")
    return risks


def by_page(data):
    pages = defaultdict(list)
    for idx, b in enumerate(data.get("bars", []), 1):
        pages[b.get("page")].append({**b, "bar": idx})
    return pages


def chord_context(data, bars):
    names = {
        b.get("chord") for bar in bars for b in bar.get("beats", []) if b.get("chord")
    }
    return {name: data.get("chords", {}).get(name) for name in names}


def changes(a, b):
    return {
        k: [a.get(k), b.get(k)]
        for k in sorted(a.keys() | b.keys())
        if a.get(k) != b.get(k)
    }


def visible_shape(value):
    if not value:
        return {}
    fields = ("frets", "fingers", "base_fret", "barres")
    shape = (
        {k: value[k] for k in fields if k in value}
        if isinstance(value, dict)
        else {"frets": value}
    )
    if isinstance(shape.get("frets"), str):
        shape["frets"] = [None if x.lower() == "x" else int(x) for x in shape["frets"]]
    return shape


def positions(data):
    active = {}
    out = {}
    for i, bar in enumerate(data["bars"], 1):
        for j, beat in enumerate(bar.get("beats", []), 1):
            if beat.get("chord"):
                active = visible_shape(
                    beat
                    if "frets" in beat
                    else data.get("chords", {}).get(beat["chord"])
                )
            out[i, j] = active
    return out


def page_findings(data, previous, bars, related, layouts, shapes, old_shapes):
    """Concrete review targets; never infer correctness from the majority."""
    from .assurance import text_marks

    result = []

    def add(kind, bar, beat=None, **detail):
        point = dict(
            code=kind, bar=bar.get("bar"), row=bar.get("row"), beat=beat, **detail
        )
        result.append(dict(id=kind + "-" + stamp(point)[:10], **point))

    for layout in layouts:
        row = layout["row"]
        current = [b["bar"] for b in bars if b.get("row") == row]
        if layout["flags"] or layout["count"] != len(current):
            add(
                "BOUNDARY",
                {"row": row},
                source_count=layout["count"],
                current=current,
                flags=layout["flags"],
            )
    old_by_no = {b["bar"]: original for b, original in zip(bars, previous)}
    for bar in bars:
        i = bar["bar"]
        beats = bar.get("beats", [])
        events = music(bar)
        numeric = sum(f.isdigit() for e in events for _, f in e[3])
        crosses = sum(f == "x" for e in events for _, f in e[3])
        densities = [len(ev[3]) for ev in events]
        for j, beat in enumerate(beats, 1):
            if (
                beat.get("strum", "none") == "none"
                and len(beats) >= 4
                and densities[j - 1] >= 3
                and max(densities[: j - 1] + densities[j:], default=0) <= 2
                and numeric > crosses
            ):
                add("DENSE_ATTACK", bar, j, strings=notes(beat))
            pairs = notes(beat)
            current = shapes[i, j]
            frets = current.get("frets", [])
            if beat.get("strum", "none") == "none" and (
                numeric > crosses
                or (
                    data.get("metadata", {}).get("tab_style") == "numeric"
                    and crosses <= 2
                )
            ):
                for st, fret in pairs:
                    if fret == "x":
                        string = int(st)
                        add(
                            "PLUCK_X",
                            bar,
                            j,
                            string=string,
                            resolved=frets[-string]
                            if 1 <= string <= len(frets)
                            else None,
                        )
            if beat.get("chord") and len(previous) == len(bars):
                old = old_by_no.get(i, {}).get("beats", [])
                if j <= len(old) and old[j - 1].get("chord"):
                    before = old_shapes.get((old_by_no[i]["bar"], j), {})
                    if (
                        before
                        and (
                            old[j - 1].get("chord") != beat["chord"]
                            or "frets" in old[j - 1]
                            or "frets" in beat
                        )
                        and any(current.get(k) != v for k, v in before.items())
                    ):
                        add("DIAGRAM", bar, j, before=before, after=current)
            for kind in text_marks(beat.get("text", "")):
                if kind == "jump" and not bar.get("directions"):
                    add("TEXT_JUMP", bar, j)
                if kind == "let_ring" and "let_ring" not in str(beat.get("n", [])):
                    add("TEXT_RING", bar, j)
        for match in related.get(i, []):
            ref = match["compare"][0]
            other = music(data["bars"][ref - 1])
            for tag, a, b, c, d in SequenceMatcher(
                None, events, other, autojunk=False
            ).get_opcodes():
                if tag == "equal":
                    continue
                for delta in range(max(b - a, d - c)):
                    x = events[a + delta] if a + delta < b else None
                    y = other[c + delta] if c + delta < d else None
                    add(
                        "VARIANT",
                        bar,
                        a + delta + 1,
                        compare=ref,
                        compare_beat=c + delta + 1,
                        here=x,
                        there=y,
                    )
    return result


def assess(data, initial):
    """Each receipt covers the actual page, its evidence and relevant global settings."""
    bars = data.get("bars", [])
    near = similar(bars)
    out = []
    meta = (
        changes((initial or {}).get("metadata", {}), data.get("metadata", {}))
        if initial
        else {}
    )
    chords = (
        changes(initial.get("chords", {}), data.get("chords", {})) if initial else {}
    )
    if initial:
        original, current = by_page(initial), by_page(data)
        active, prior = positions(data), positions(initial)
        rec = data["recognition"]
        base = stamp(initial)
        for p, row in enumerate(rec["pages"], 1):
            old, now = original[p], current[p]
            diff = compare(old, now)
            risks = risk_codes(diff)
            related = {b["bar"]: near[b["bar"]] for b in now if b["bar"] in near}
            if related:
                risks.add("VARIANT")
            shapes = chord_context(data, now)
            # Include inherited voicings across page boundaries where they
            # determine actual plucked pitches, even without a new chord label.
            inherited = [
                active[b["bar"], j]
                for b in now
                for j, v in enumerate(b.get("beats", []), 1)
                if v.get("strum") or any(f == "x" for _, f in notes(v))
            ]
            if any(k in chords for k in shapes):
                risks.add("CHORD")
            if meta:
                risks.add("METADATA")
            evidence = initial["recognition"]["pages"][p - 1].get("evidence", [])
            if evidence:
                risks.add("MARKS")
            source_bars = {b["bar"] for b in old}
            uncertain = sorted(
                {
                    i["bar"]
                    for i in initial.get("review_issues", [])
                    if i.get("code") == "LOW_CONFIDENCE" and i.get("bar") in source_bars
                }
            )
            if uncertain:
                risks.add("LOW_CONFIDENCE")
            if row.get("non_music"):
                risks.add("NON_MUSIC")
            if not now and not row.get("non_music"):
                risks.add("MISSING_PAGE")
            layout = initial["recognition"]["pages"][p - 1].get("layout", [])
            findings = page_findings(data, old, now, related, layout, active, prior)
            if any(
                r.get("kind") == "let_ring_throughout" for r in evidence
            ) and not any(
                "let_ring" in str(beat.get("n", []))
                for bar in now
                for beat in bar.get("beats", [])
            ):
                findings.append(dict(id=f"RING-{p}", code="RING_MISSING"))
            for chord in sorted(shapes.keys() & chords.keys()):
                before, after = chords[chord]
                if before and visible_shape(before) != visible_shape(after):
                    findings.append(
                        dict(
                            id="SHAPE-" + stamp([p, chord, before, after])[:10],
                            code="SHAPE",
                            chord=chord,
                            before=before,
                            after=after,
                        )
                    )
            for mark in evidence:
                if mark.get("kind") == "volta_candidate":
                    findings.append(
                        dict(id="VOLTA-" + stamp(mark)[:10], code="VOLTA", **mark)
                    )
            for item in findings:
                risks.add(item["code"])
            # Occurrence totals are display metadata. The referenced bar and
            # compared musical events remain signed, including external changes.
            effective = {
                n: [{k: v for k, v in x.items() if k != "occurrences"} for x in group]
                for n, group in related.items()
            }
            receipt = stamp(
                [
                    base,
                    p,
                    now,
                    row,
                    data.get("metadata", {}),
                    shapes,
                    effective,
                    findings,
                    inherited,
                    rec.get("meter_reviewed"),
                ]
            )[:20]
            saved = data.get("page_reviews", {}).get(str(p), {})
            confirmed = bool(
                saved.get("receipt") == receipt
                and valid_decisions(findings, saved.get("decisions", {}))
                and saved.get("accept") == sorted(risks)
                and str(saved.get("note", "")).strip()
            )
            out.append(
                dict(
                    page=p,
                    receipt=receipt,
                    confirmed=confirmed,
                    note=saved.get("note", "") if confirmed else "",
                    bars=len(now),
                    risks=sorted(risks),
                    changes=diff,
                    variants=related,
                    findings=findings,
                    decisions=saved.get("decisions", {}) if confirmed else {},
                    layout=layout,
                    evidence=evidence,
                    uncertain_source_bars=uncertain,
                )
            )
    return dict(
        managed=initial is not None,
        metadata_changes=meta,
        chord_changes=chords,
        pages=out,
        pending=[v["page"] for v in out if not v["confirmed"]],
        variants=dict(near),
    )


def page_info(draft, data, page):
    if page is None:
        return {}
    initial = baseline(draft, data)
    if not initial:
        return {}
    info = assess(data, initial)
    if not 1 <= page <= len(info["pages"]):
        raise ValueError("页号越界")
    row = info["pages"][page - 1]
    return {
        "review_page": row,
        "metadata_changes": info["metadata_changes"],
        "chord_changes": info["chord_changes"],
    }


def valid_decisions(findings, decisions):
    return (
        isinstance(decisions, dict)
        and set(decisions) == {item["id"] for item in findings}
        and all(isinstance(v, str) and v.strip() for v in decisions.values())
    )


def confirm(draft, data, request):
    if not isinstance(request, dict) or set(request) - {"decisions"} != {
        "page",
        "receipt",
        "accept",
        "note",
    }:
        raise ValueError("confirm 需要 page、receipt、accept、note")
    p = request["page"]
    if type(p) is not int:
        raise ValueError("page 必须是页号")
    row = page_info(draft, data, p).get("review_page")
    if not row or row["receipt"] != request["receipt"]:
        raise ValueError(f"第 {p} 页复核码缺失或已过期，请重新 slice --page")
    if "MISSING_PAGE" in row["risks"]:
        raise ValueError("请先补录缺页或核实非谱页")
    accept = request["accept"]
    if (
        not isinstance(accept, list)
        or not all(isinstance(x, str) for x in accept)
        or sorted(accept) != row["risks"]
    ):
        raise ValueError(f"第 {p} 页须逐项核对并列出风险 {row['risks']}")
    if not isinstance(request["note"], str) or not request["note"].strip():
        raise ValueError("须记录对图依据或存疑位置")
    if not valid_decisions(row["findings"], request.get("decisions", {})):
        raise ValueError(
            "请为当前页每条 findings.id 分别提供 decisions 对图说明，存疑项请注明位置"
        )
    data.setdefault("page_reviews", {})[str(p)] = dict(request, accept=sorted(accept))


def required(report):
    if report["pending"]:
        return (
            "以下页尚未确认或内容已变化，请 slice --page 查看差异，再用 patch 的 confirm 记录复核 "
            + ", ".join(map(str, report["pending"]))
        )
    return ""
