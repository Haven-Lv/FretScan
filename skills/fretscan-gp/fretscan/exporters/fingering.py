"""Left-hand planning on fixed string/fret events. No transposition or revoicing."""

from dataclasses import dataclass, field
from itertools import permutations, combinations
from functools import lru_cache

from .gp7_writer import _add
from .native import LH, NAMES, child, nodes, value, put, pitch, property_node


@dataclass
class Event:
    bar: int
    beat: int
    frets: dict
    links: dict = field(default_factory=dict)  # string -> tie, slide, hammer, pull
    fixed: dict = field(default_factory=dict)
    change: bool = False
    rest: bool = False


def feasible(grip):
    for (s, f, i), (t, g, j) in combinations(grip, 2):
        if i == j:
            if f != g:
                return False
        elif (g - f) * (j - i) < 0 or abs(g - f) > abs(i - j) + 1:
            return False
        elif f == g and (t - s) * (j - i) > 0:
            return False
    return True


@lru_cache(maxsize=1024)
def candidates(shape):
    """Prefer independent fingers. Try a single continuous barre only if necessary."""
    pressed = sorted(((s, f) for s, f in shape if f), key=lambda p: (p[1], -p[0]))
    if not pressed:
        return ((),)
    if len(pressed) > 8:
        return ()

    def assign(group):
        others = [p for p in pressed if p not in group]
        for fingers in permutations((1, 2, 3, 4), len(others) + bool(group)):
            grip = tuple(
                sorted(
                    [(s, f, i) for (s, f), i in zip(others, fingers)]
                    + [(s, f, fingers[-1]) for s, f in group]
                )
            )
            if feasible(grip):
                yield grip

    options = list(assign(()))
    if not options:
        for (s, f), (t, g) in combinations(pressed, 2):
            if f != g or any(t < u < s and h < f for u, h in shape):
                continue
            group = [(u, h) for u, h in pressed if t <= u <= s and h == f]
            options.extend(assign(group))
    return tuple(options)


def cost(grip):
    if not grip:
        return 0
    base = max(1, min(f for _, f, _ in grip) - 1)
    stretch = sum(abs((f - base + 1) - i) for _, f, i in grip)
    return (
        stretch * 0.22
        + sum(i == 4 for _, _, i in grip) * 0.18
        + (len(grip) - len({i for _, _, i in grip})) * 3
    )


def transition(old, now, event):
    previous = {s: (f, i) for s, f, i in old}
    current = {s: (f, i) for s, f, i in now}
    for s, kind in event.links.items():
        if (
            kind in ("tie", "slide")
            and s in previous
            and s in current
            and previous[s][1] != current[s][1]
        ):
            return None
        if kind in ("hammer", "pull") and s in previous and s in current:
            delta = current[s][1] - previous[s][1]
            if (kind == "hammer" and delta <= 0) or (kind == "pull" and delta >= 0):
                return None
    # Fingers outside this attack can sustain ringing notes until a conflict, rest or chord change.
    held = []
    if not event.change and not event.rest:
        for s, f, i in old:
            if s in event.frets or any(j == i for _, _, j in now):
                continue
            if sum(j == i for _, _, j in old) > 1:
                continue
            if feasible((*now, *held, (s, f, i))):
                held.append((s, f, i))
    result = tuple(sorted((*now, *held)))
    if any(
        min(u, v) < s < max(u, v) and event.frets[s] < f
        for (u, f, i), (v, _, j) in combinations(result, 2)
        if i == j
        for s in event.frets
    ):
        return None
    moved = set(result) - set(old)
    released = set(old) - set(result)
    penalty = len(moved) + 0.30 * len(released)
    if not event.change and not event.rest:
        # Prefer sustaining fretted bass/inner voices over recycling them for melody notes.
        penalty += 2.6 * sum(s not in event.frets for s, f, i in released)
    for s, f, i in moved:
        penalty += sum(
            0.15 * abs(u - s) + 0.25 * abs(h - f) for u, h, j in old if j == i
        )
        if s in previous and previous[s][0] == f:
            penalty += 2
    if old and result:
        penalty += 0.25 * abs(
            min(f - i for _, f, i in result) - min(f - i for _, f, i in old)
        )
    return result, penalty + cost(now)


def plan(events):
    """Bounded dynamic programming, retaining alternate grips for future attacks."""
    scores = {(): 0.0}
    path = []
    warnings = []
    for ev in events:
        choices = [
            g
            for g in candidates(tuple(sorted(ev.frets.items())))
            if all(ev.fixed.get(s, i) == i for s, f, i in g)
        ]
        options = {}
        for old, weight in scores.items():
            for grip in choices:
                pair = transition(old, grip, ev)
                if pair is None:
                    continue
                state, delta = pair
                if state not in options or options[state][0] > weight + delta:
                    options[state] = (weight + delta, old)
        if not options:
            warnings.append(f"第 {ev.bar} 小节拍位 {ev.beat} 无可靠按法，请人工确认")
            best = min(scores, key=scores.get)
            options = {(): (scores[best], best)}
        ranked = sorted(options, key=lambda k: options[k][0])[:24]
        scores = {k: options[k][0] for k in ranked}
        path.append({k: options[k][1] for k in ranked})
    state = min(scores, key=scores.get)
    result = []
    for step in reversed(path):
        result.append(state)
        state = step[state]
    return result[::-1], warnings


def describe(previous, grip, event):
    if event.rest:
        return "松开" if previous else ""
    if any(event.frets.values()) and not grip:
        return "请核指法"
    old = {(s, f, i) for s, f, i in previous}
    current = set(grip)

    def digits(group):
        return "、".join(map(str, sorted({i for _, _, i in group})))

    kept = old & current
    verbs = []
    if kept and event.change:
        verbs.append("留" + digits(kept))
    removed = old - current
    added = current - old
    moving = {i for _, _, i in removed} & {i for _, _, i in added}
    if removed and not current:
        verbs.append("全松")
    elif removed and not kept and event.change and not event.links:
        verbs.append("换图" if current else "松开")
    else:
        release = [p for p in removed if p[2] not in moving]
        if release:
            verbs.append("松" + digits(release))
        if moving:
            verbs.append("移" + "、".join(map(str, sorted(moving))))
        press = [p for p in added if p[2] not in moving]
        if press:
            verbs.append(("加" if previous else "按") + digits(press))
    if len({i for _, _, i in grip}) < len(grip):
        verbs.append("横按")
    for s, kind in event.links.items():
        if kind == "hammer":
            verbs.append("击弦")
        if kind == "pull":
            verbs.append("勾弦")
        if kind == "slide":
            verbs.append("滑入")
    return " ".join(dict.fromkeys(verbs))


def diagram(item, shape, grip, n):
    old = child(item, "Diagram")
    dg = _add(
        item,
        "Diagram",
        stringCount=n,
        fretCount=5,
        baseFret=0,
        barsStates=" ".join(["1"] * 5),
    )
    if old:
        item.insertBefore(dg, old)
        item.removeChild(old)
    elif child(item, "Chord"):
        item.insertBefore(dg, child(item, "Chord"))
    base = (
        max(0, min((f for s, f, i in grip), default=1) - 1)
        if max(shape.values(), default=0) > 5
        else 0
    )
    dg.setAttribute("baseFret", str(base))
    for s, f in sorted(shape.items(), reverse=True):
        _add(dg, "Fret", string=n - s, fret=max(0, f - base))
    fg = _add(dg, "Fingering")
    for s, f, i in sorted(grip, reverse=True):
        _add(fg, "Position", finger=NAMES[str(i)], fret=f - base, string=n - s)
    for prop in ("ShowName", "ShowDiagram", "ShowFingering"):
        _add(dg, "Property", name=prop, type="bool").setAttribute("value", "true")


def chord_grips(sheet):
    issues = []
    for kind in ("DiagramCollection", "DiagramWorkingSet"):
        prop = property_node(sheet.staff, kind)
        if not prop:
            continue
        for item in nodes(child(prop, "Items"), "Item"):
            dg = child(item, "Diagram")
            if not dg:
                continue
            shape = {}
            for pos in nodes(dg, "Fret"):
                f = int(pos.getAttribute("fret"))
                if f > 0:
                    f += int(dg.getAttribute("baseFret") or "0")
                if f >= 0:
                    shape[sheet.strings - int(pos.getAttribute("string"))] = f
            grips = candidates(tuple(sorted(shape.items())))
            if not grips:
                issues.append(item.getAttribute("name") + " 无可靠指法")
                continue
            grip = min(grips, key=cost)
            if len(grip) > len({i for _, _, i in grip}):
                issues.append(item.getAttribute("name") + " 需横按")
            diagram(item, shape, grip, sheet.strings)
    return sorted(set(issues))


def events_for(sheet):
    result = []
    pending = {}
    for mi, bar in enumerate(sheet.bars, 1):
        for bi, (beat, ns) in enumerate(bar, 1):
            event = Event(
                mi, bi, {}, change=bi == 1 or bool(value(beat, "Chord")), rest=not ns
            )
            upcoming = {}
            for note in ns:
                s, f = pitch(note, sheet.strings)
                if property_node(note, "Muted") or property_node(note, "HarmonicType"):
                    continue
                event.frets[s] = f
                tie = child(note, "Tie")
                if tie and tie.getAttribute("destination") == "true":
                    event.links[s] = "tie"
                elif s in pending:
                    origin, slide = pending[s]
                    event.links[s] = (
                        "slide" if slide else "hammer" if f > origin else "pull"
                    )
                slide = property_node(note, "Slide")
                if slide and int(value(slide, "Flags") or 0) & 3:
                    upcoming[s] = (f, True)
                elif property_node(note, "HopoOrigin"):
                    upcoming[s] = (f, False)
            pending = upcoming
            result.append(event)
    return result


def practice(sheet):
    events = events_for(sheet)
    plan_rows, issues = plan(events)
    beats = [b for bar in sheet.bars for b in bar]
    collection = property_node(sheet.staff, "DiagramCollection")
    work = property_node(sheet.staff, "DiagramWorkingSet")
    originals = {}
    working_ids = bool(
        work and any(i.hasAttribute("id") for i in nodes(child(work, "Items"), "Item"))
    )
    variants = {}
    if collection and any(value(beat, "Chord") for beat, _ in beats):
        pool = child(collection, "Items")
        originals = {item.getAttribute("id"): item for item in nodes(pool, "Item")}
        for item in originals.values():
            pool.removeChild(item)
        if work:
            for item in nodes(child(work, "Items"), "Item"):
                child(work, "Items").removeChild(item)
    if not any(value(beat, "Chord") for beat, _ in beats):
        issues.append("本轨没有和弦标记，仅标注逐音指法和动作")
    prev = ()
    for idx, ((beat, ns), ev, grip) in enumerate(zip(beats, events, plan_rows)):
        by_string = {s: i for s, f, i in grip}
        for note in ns:
            s, f = pitch(note, sheet.strings)
            if f and s in ev.frets and s in by_string:
                put(note, "LeftFingering", LH[str(by_string[s])])
        cid = value(beat, "Chord")
        if cid:
            if cid not in originals:
                raise ValueError(f"第 {ev.bar} 小节和弦引用丢失")
            template = originals[cid]
            shape = {s: f for s, f, i in grip}
            seen = set(shape)
            for nxt in range(idx, len(events)):
                if nxt > idx and events[nxt].change:
                    break
                for s, fret in events[nxt].frets.items():
                    if s not in seen and fret == 0:
                        shape[s] = 0
                    seen.add(s)
            key = (cid, tuple(sorted(shape.items())), grip)
            if key not in variants:
                item = template.cloneNode(True)
                variants[key] = str(len(variants))
                item.setAttribute("id", variants[key])
                if shape and (grip or not any(ev.frets.values())):
                    diagram(item, shape, grip, sheet.strings)
                pool.appendChild(item)
                if work:
                    twin = item.cloneNode(True)
                    if not working_ids:
                        twin.removeAttribute("id")
                    child(work, "Items").appendChild(twin)
            put(beat, "Chord", variants[key], True)
        label = describe(prev, grip, ev)
        if not cid and label == "换图":
            label = "松旧指 按" + "、".join(map(str, sorted(by_string.values())))
        if idx + 1 < len(events):
            for s, kind in events[idx + 1].links.items():
                if kind == "pull" and events[idx + 1].frets.get(s):
                    target = next(
                        (i for st, _, i in plan_rows[idx + 1] if st == s), None
                    )
                    if target and target not in by_string.values():
                        label += f" 预按{target}指{events[idx+1].frets[s]}品"
                    else:
                        issues.append(f"第 {ev.bar} 小节拍位 {ev.beat} 请核对勾弦预按")
        if label:
            text = value(beat, "FreeText")
            label = label.strip()
            if text != label and not text.endswith("  " + label):
                put(beat, "FreeText", (text + "  " if text else "") + label, True)
        if len(set(by_string.values())) < len(grip):
            issues.append(f"第 {ev.bar} 小节拍位 {ev.beat} 需横按")
        prev = grip
    return issues


def teach(sheet, mode):
    if mode not in ("chord", "practice"):
        raise ValueError("未知教学模式")
    info = child(sheet.root, "Score")
    label = "1 食指　2 中指　3 无名指　4 小指"
    if mode == "practice":
        label = "按本拍图起手　" + label + "　移＝同指换位"
    if not value(info, "SubTitle"):
        put(info, "SubTitle", label, True)
    if mode == "chord":
        prop = property_node(sheet.staff, "DiagramCollection")
        if not prop or not prop.getElementsByTagName("Diagram"):
            raise ValueError("目标音轨没有和弦图")
        return chord_grips(sheet)
    return practice(sheet)
