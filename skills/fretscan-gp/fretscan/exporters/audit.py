"""Validate native GP playback data using references rather than XML pool sizes."""

from fractions import Fraction
from xml.etree import ElementTree as ET
import re

from .gp7_writer import _VALUES, _DIRECTION_JUMPS, _DIRECTION_TARGETS, _SLIDES
from .validator import clean_xml


def table(root, name):
    rows = root.findall(f"./{name}s/{name}")
    d = {x.attrib["id"]: x for x in rows}
    if len(d) != len(rows):
        raise ValueError("重复 GP 引用 " + name)
    return d


def prop(el, name, child):
    return el.findtext(f"./Properties/Property[@name='{name}']/{child}")


def validate_diagram(node, shape, loc):
    if node is None:
        raise ValueError(loc + " 指法图丢失")
    offset = shape.base_fret - 1
    positions = {
        i: 0 if f == 0 else max(0, f - offset)
        for i, f in enumerate(shape.frets)
        if f is not None and f >= 0
    }
    actual = {int(x.get("string")): int(x.get("fret")) for x in node.findall("Fret")}
    if (
        int(node.get("baseFret", "0")) != offset
        or actual != positions
        or len(actual) != len(node.findall("Fret"))
    ):
        raise ValueError(loc + " 和弦图弦品改变")
    names = {1: "Index", 2: "Middle", 3: "Ring", 4: "Pinky", "T": "Thumb"}
    fingers = {i: names[f] for i, f in enumerate(shape.fingers) if f}
    if not shape.fingers:
        fingers = {
            i: "Index"
            for i, f in enumerate(shape.frets)
            if f and f > 0 and f in shape.barres
        }
    got = {
        int(x.get("string")): x.get("finger")
        for x in node.findall("Fingering/Position")
    }
    if got != fingers:
        raise ValueError(loc + " 和弦图指号改变")


def simulate(bars):
    from .gp7_writer import write_form
    from xml.dom.minidom import Document

    doc = Document()
    masters = []
    for bar in bars:
        master = doc.createElement("MasterBar")
        write_form(master, bar)
        masters.append(ET.fromstring(master.toxml()))
    return playback(masters)


def playback(masters):
    """A written jump is taken once, after any active repeat at that bar."""
    targets = {
        d.text: i for i, m in enumerate(masters) for d in m.findall("Directions/Target")
    }
    if sum(len(m.findall("Directions/Target")) for m in masters) != len(targets):
        raise ValueError("同名跳转目标不唯一，请先核实段落")
    taken = set()
    stack = []
    played = []
    i = 0
    ending = 1
    jump = None
    limit = max(4096, len(masters) * 64)
    steps = 0
    while i < len(masters):
        steps += 1
        if steps > limit:
            raise ValueError("反复展开超出上限，请检查曲式")
        m = masters[i]
        r = m.find("Repeat")
        if (
            r is not None
            and r.get("start") == "true"
            and (not stack or stack[-1][0] != i)
        ):
            stack.append([i, 1])
        volta = (m.findtext("AlternateEndings") or "").split()
        if stack:
            ending = stack[-1][1]
        play = not volta or str(ending) in volta
        if play:
            played.append(i + 1)
        if play and jump and jump.endswith("AlFine") and targets.get("Fine") == i:
            return played
        actions = m.findall("Directions/Jump") if play else []
        if len(actions) > 1:
            raise ValueError(f"第 {i+1} 小节含多个跳转，需核对执行顺序")
        action = actions[0].text if actions else None
        closing = r is not None and r.get("end") == "true"
        # When a D.S. re-enters a section after its repeat start, a subsequent
        # written return at the closing bar takes priority over an implicit repeat.
        if closing and not (action and not stack and jump):
            if not stack:
                stack.append([0, 1])
            if stack[-1][1] < int(r.get("count", "2")):
                stack[-1][1] += 1
                i = stack[-1][0]
                continue
            ending = stack.pop()[1]
        dest = None
        if action in ("DaCoda", "DaDoubleCoda"):
            if jump and jump.endswith("Al" + action[2:]):
                dest = action[2:]
                jump = "done"
        elif action and i not in taken:
            if action not in _DIRECTION_JUMPS.values():
                raise ValueError(f"未知跳转 {action}")
            taken.add(i)
            # A plain second return preserves an armed To Coda / Fine.
            if not jump or "Al" in action:
                jump = action
            dest = (
                "SegnoSegno"
                if action.startswith("DaSegnoSegno")
                else "Segno"
                if action.startswith("DaSegno")
                else "start"
            )
            for label in ("DoubleCoda", "Coda", "Fine"):
                if action.endswith("Al" + label) and label not in targets:
                    raise ValueError("缺少 " + label)
        if dest:
            if dest != "start" and dest not in targets:
                raise ValueError("缺少 " + dest + "，请核对相邻行和整页")
            i = 0 if dest == "start" else targets[dest]
            stack.clear()
            ending = 1
            continue
        i += 1
    if jump and "Al" in jump:
        raise ValueError("跳转未到达 Fine 或 To Coda")
    return played


def audit(raw, expected=None):
    root = ET.fromstring(raw)
    notes, beats, voices, bars, rhythms = (
        table(root, k) for k in ("Note", "Beat", "Voice", "Bar", "Rhythm")
    )
    masters = root.findall("MasterBars/MasterBar")
    tracks = root.findall("Tracks/Track")
    if not masters or not tracks:
        raise ValueError("缺少音轨或小节")
    if len(re.findall(rb"<Chord>\s*<!\[CDATA\[[^\]]+\]\]>\s*</Chord>", raw)) != len(
        root.findall("Beats/Beat/Chord")
    ):
        raise ValueError("GP8 和弦引用缺少 CDATA")
    if expected is not None:
        if len(expected.tracks) != len(tracks) or len(expected.tracks[0].bars) != len(
            masters
        ):
            raise ValueError("轨道或小节数变动")
        for mi, (m, bar) in enumerate(zip(masters, expected.tracks[0].bars)):
            repeat = m.find("Repeat")
            direction = [
                (_DIRECTION_JUMPS | _DIRECTION_TARGETS)[v] for v in bar.directions
            ]
            if (
                m.findtext("Time") != f"{bar.time_numerator}/{bar.time_denominator}"
                or (repeat is not None and repeat.get("start") == "true")
                != bar.repeat_start
                or (
                    int(repeat.get("count", "0"))
                    if repeat is not None and repeat.get("end") == "true"
                    else 0
                )
                != bar.repeat_end
                or list(map(int, (m.findtext("AlternateEndings") or "").split()))
                != bar.volta
                or [d.text for d in m.findall("Directions/*")] != direction
            ):
                raise ValueError(f"第 {mi+1} 小节曲式或拍号改变")
        tempo = [
            (int(a.findtext("Bar")), int(a.findtext("Value").split()[0]))
            for a in root.findall("MasterTrack/Automations/Automation")
            if a.findtext("Type") == "Tempo"
        ]
        if tempo != [
            (k, b.tempo or expected.metadata.tempo)
            for k, b in enumerate(expected.tracks[0].bars)
            if not k or b.tempo
        ]:
            raise ValueError("速度变动")
    played = playback(masters)
    count = 0
    refs = 0
    ties = rings = arpeggios = fingerings = 0
    used = set()
    effects = {}
    text_only = []
    diagram_refs = []
    from ..assurance import text_marks

    verses = {}
    structure = []
    for mi, master in enumerate(masters, 1):
        repeat = master.find("Repeat")
        volta = master.findtext("AlternateEndings")
        directions = [d.text for d in master.findall("Directions/*")]
        if repeat is not None or volta or directions:
            structure.append(
                dict(
                    bar=mi,
                    repeat=repeat.attrib if repeat is not None else {},
                    volta=volta,
                    directions=directions,
                )
            )
    for ti, tr in enumerate(tracks):
        staff = tr.find("Staves/Staff")
        if staff is None:
            raise ValueError("缺少谱表")
        shapes = {
            it.get("id"): it
            for it in staff.findall(
                "Properties/Property[@name='DiagramCollection']/Items/Item"
            )
        }
        t = expected.tracks[ti] if expected else None
        if t and (
            prop(staff, "Tuning", "Pitches") != " ".join(map(str, reversed(t.tuning)))
            or int(prop(staff, "CapoFret", "Fret")) != t.capo
        ):
            raise ValueError("调弦或变调夹不匹配")
        for mi, m in enumerate(masters):
            ids = m.findtext("Bars").split()
            if len(ids) != len(tracks):
                raise ValueError("多谱表音轨请先另存为单谱表")
            actual = [
                beats[k]
                for v in bars[ids[ti]].findtext("Voices").split()
                if v != "-1"
                for k in voices[v].findtext("Beats").split()
            ]
            if t and len(actual) != len(t.bars[mi].beats):
                raise ValueError("拍位数量不一致")
            for bi, b in enumerate(actual):
                loc = f"第 {ti+1} 轨第 {mi+1} 小节拍位 {bi+1}"
                r = rhythms[b.find("Rhythm").get("ref")]
                ns = [notes[k] for k in (b.findtext("Notes") or "").split()]
                count += len(ns)
                strings = [prop(n, "String", "String") for n in ns]
                indexed = [int(s) for s in strings if s is not None and int(s) >= 0]
                if len(indexed) != len(set(indexed)) and prop(
                    staff, "Tuning", "Pitches"
                ):
                    raise ValueError(loc + " STRING_COLLISION 同弦出现多个音符")
                ties += sum(n.find("Tie[@destination='true']") is not None for n in ns)
                rings += sum(n.find("LetRing") is not None for n in ns)
                arpeggios += int(b.find("Arpeggio") is not None)
                fingerings += sum(n.find("LeftFingering") is not None for n in ns)
                for kind, present in {
                    "let_ring": any(n.find("LetRing") is not None for n in ns),
                    "tie": any(
                        n.find("Tie[@destination='true']") is not None for n in ns
                    ),
                    "arpeggio": b.find("Arpeggio") is not None,
                    "brush": prop(b, "Brush", "Direction") is not None,
                    "grace": b.find("GraceNotes") is not None,
                    "hopo": any(
                        n.find("Properties/Property[@name='HopoOrigin']") is not None
                        for n in ns
                    ),
                }.items():
                    if present:
                        effects.setdefault(kind, []).append([ti + 1, mi + 1, bi + 1])
                for kind in text_marks(b.findtext("FreeText") or ""):
                    if kind == "jump" and m.find("Directions/Jump") is None:
                        text_only.append(
                            dict(kind=kind, track=ti + 1, bar=mi + 1, beat=bi + 1)
                        )
                    if kind == "let_ring" and not any(
                        n.find("LetRing") is not None for n in ns
                    ):
                        text_only.append(
                            dict(kind=kind, track=ti + 1, bar=mi + 1, beat=bi + 1)
                        )
                for li, line in enumerate(b.findall("Lyrics/Line"), 1):
                    if (line.text or "").strip():
                        verses.setdefault(f"{ti+1}.{li}", set()).add(mi + 1)
                cid = b.findtext("Chord")
                if cid is not None:
                    refs += 1
                    if cid not in shapes:
                        raise ValueError(loc + " 和弦引用丢失")
                    used.add(shapes[cid].get("name") or cid)
                    if shapes[cid].find("Diagram") is not None:
                        diagram_refs.append((ti + 1, mi + 1, bi + 1))
                if not t:
                    continue
                src = t.bars[mi].beats[bi]
                d = src.duration
                tuplet = r.find("PrimaryTuplet")
                ratio = (
                    Fraction(int(tuplet.get("num")), int(tuplet.get("den")))
                    if tuplet is not None
                    else 1
                )
                dots = r.find("AugmentationDot")
                if (
                    r.findtext("NoteValue") != _VALUES[d.base]
                    or (int(dots.get("count")) if dots is not None else 0) != d.dots
                    or ratio != Fraction(d.tuplet_num, d.tuplet_den)
                ):
                    raise ValueError(loc + " 时值改变")
                arpeggio = (
                    src.strum.split("_")[-1].capitalize()
                    if src.strum.startswith("arpeggio_")
                    else None
                )
                if b.findtext("Arpeggio") != arpeggio:
                    raise ValueError(loc + " 琶音方向或位置改变")
                if bool(src.chord or src.chord_diagram) != (cid is not None):
                    raise ValueError(loc + " 和弦位置改变")
                if prop(b, "Brush", "Direction") != (
                    src.strum.capitalize() if src.strum in ("up", "down") else None
                ):
                    raise ValueError(loc + " 扫弦位置或方向改变")
                if cid is not None:
                    shape = src.chord_diagram or expected.chords.get(src.chord)
                    if shapes[cid].get("name") != clean_xml(
                        src.chord or src.chord_diagram.name
                    ):
                        raise ValueError(loc + " 和弦名称改变")
                    if shape and len(shape.frets) == t.string_count:
                        validate_diagram(shapes[cid].find("Diagram"), shape, loc)
                if [v.text or "" for v in b.findall("Lyrics/Line")] != [
                    clean_xml(x) for x in src.verses()
                ]:
                    raise ValueError(loc + " 歌词改变")
                if len(ns) != len(src.notes):
                    raise ValueError(loc + " 音符数不匹配")
                for n, s in zip(ns, src.notes):
                    fx = s.technique
                    tie = n.find("Tie")
                    if (
                        int(prop(n, "String", "String")) != t.string_count - s.string
                        or int(prop(n, "Fret", "Fret")) != s.fret
                        or int(prop(n, "Midi", "Number"))
                        != t.sounding_midi(s.string, s.fret)
                        or n.findtext("LeftFingering")
                        != dict(zip("T1234", "PIMAC")).get(fx.left)
                        or n.findtext("RightFingering")
                        != (fx.right.upper() if fx.right else None)
                        or (n.find("AntiAccent") is not None) != fx.ghost
                        or (n.find("LetRing") is not None) != fx.let_ring
                        or (
                            n.find("Properties/Property[@name='HopoOrigin']")
                            is not None
                        )
                        != (fx.hammer_on or fx.pull_off)
                        or (tie is not None and tie.get("origin") == "true")
                        != fx.tie_origin
                        or (tie is not None and tie.get("destination") == "true")
                        != fx.tie_destination
                        or int(prop(n, "Slide", "Flags") or 0)
                        != _SLIDES.get(fx.slide, 0)
                    ):
                        raise ValueError(loc + " 弦品、音高或技巧不匹配")
    return dict(
        effects=effects,
        text_only=text_only,
        diagram_count=len(diagram_refs),
        tracks=len(tracks),
        bars=len(masters),
        notes=count,
        chords=refs,
        playback=played,
        used_chords=sorted(used),
        structure=structure,
        ties=ties,
        let_ring=rings,
        arpeggios=arpeggios,
        left_fingers=fingerings,
        lyric_bars={k: sorted(v) for k, v in verses.items()},
    )
