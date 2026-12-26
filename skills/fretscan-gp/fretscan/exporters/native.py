"""Non-destructive GPIF annotation. Keep unknown nodes, CDATA and binary resources."""

from collections import Counter
from copy import deepcopy
import re
from xml.dom import minidom as dom
from xml.etree import ElementTree as ET
from zipfile import ZipFile
from .audit import audit, table
from .gp7_writer import _add

SCORE = "Content/score.gpif"
LH = dict(zip("T1234", "PIMAC"))
NAMES = dict(zip("T1234", ("Thumb", "Index", "Middle", "Ring", "Pinky")))


def nodes(el, tag):
    return [n for n in el.childNodes if n.nodeName == tag]


def child(el, tag):
    return next((n for n in el.childNodes if n.nodeName == tag), None)


def value(el, tag):
    c = child(el, tag)
    return "".join(n.data for n in c.childNodes if n.nodeType in (3, 4)) if c else ""


def put(el, tag, text, cdata=False):
    old = child(el, tag)
    if text is not None:
        new = _add(el, tag, text, cd=cdata)
        if old is not None:
            el.insertBefore(new, old)
    if old is not None:
        el.removeChild(old)


def property_node(el, name):
    return next(
        (
            n
            for n in nodes(child(el, "Properties"), "Property")
            if n.getAttribute("name") == name
        ),
        None,
    )


def pitch(n, strings):
    return (
        strings - int(value(property_node(n, "String"), "String")),
        int(value(property_node(n, "Fret"), "Fret")),
    )


def music(raw):
    """Expand reference pools; only explicitly editable annotations are excluded."""
    r = ET.fromstring(raw)
    bars, voices, beats, notes = [table(r, n) for n in ("Bar", "Voice", "Beat", "Note")]

    def signature(el):
        return (
            el.tag,
            tuple(sorted((k, v) for k, v in el.items() if k != "id")),
            (el.text or "").strip(),
            tuple(signature(c) for c in el),
        )

    def event(b):
        beat = deepcopy(b)
        ns = []
        for k in (beat.findtext("Notes") or "").split():
            n = deepcopy(notes[k])
            for ch in list(n):
                if ch.tag in ("LeftFingering", "RightFingering", "LetRing"):
                    n.remove(ch)
            ns.append(signature(n))
        for ch in list(beat):
            if ch.tag in ("FreeText", "Notes", "Chord"):
                beat.remove(ch)
        return signature(beat), tuple(ns)

    chord_names = [
        {
            item.get("id"): item.get("name")
            for item in track.findall(
                "Staves/Staff/Properties/Property[@name='DiagramCollection']/Items/Item"
            )
        }
        for track in r.findall("Tracks/Track")
    ]
    stream = []
    for m in r.findall("MasterBars/MasterBar"):
        for ti, ref in enumerate(m.findtext("Bars").split()):
            for v in bars[ref].findtext("Voices").split():
                stream.append(
                    None
                    if v == "-1"
                    else tuple(
                        (
                            event(beats[k]),
                            chord_names[ti].get(beats[k].findtext("Chord")),
                        )
                        for k in voices[v].findtext("Beats").split()
                    )
                )
    for tag in ("MasterTrack", "Rhythms", "MasterBars", "Tracks"):
        section = r.find(tag)
        if section is None:
            continue
        for el in section.iter():
            for ch in list(el):
                if ch.tag == "Bars" or (
                    ch.tag == "Property"
                    and ch.get("name") in ("DiagramCollection", "DiagramWorkingSet")
                ):
                    el.remove(ch)
        stream.append(signature(section))
    return stream


class Sheet:
    def __init__(self, raw, track):
        self.doc = dom.parseString(raw)
        self.root = self.doc.documentElement
        tracks = nodes(child(self.root, "Tracks"), "Track")
        if not 1 <= track <= len(tracks):
            raise ValueError("音轨号超出范围")
        self.track = tracks[track - 1]
        staves = nodes(child(self.track, "Staves"), "Staff")
        if len(staves) != 1:
            raise ValueError("仅支持每轨一个谱表")
        self.staff = staves[0]
        tuning = property_node(self.staff, "Tuning")
        if not tuning:
            raise ValueError("请选择有调弦的音轨")
        self.strings = len(value(tuning, "Pitches").split())
        if not 4 <= self.strings <= 8:
            raise ValueError("仅支持 4–8 弦")
        self.pools = {}
        self.refs = {}
        self.next = {}
        for kind, parent in [
            ("Bar", "MasterBar"),
            ("Voice", "Bar"),
            ("Beat", "Voice"),
            ("Note", "Beat"),
        ]:
            group = child(self.root, kind + "s")
            self.pools[kind] = {n.getAttribute("id"): n for n in nodes(group, kind)}
            self.next[kind] = 1 + max((int(k) for k in self.pools[kind]), default=-1)
            self.refs[kind] = Counter(
                k
                for el in nodes(child(self.root, parent + "s"), parent)
                for k in value(el, kind + "s").split()
                if k != "-1"
            )
        self.bars = []
        for mb in nodes(child(self.root, "MasterBars"), "MasterBar"):
            bar = self.isolate(mb, "Bar", track - 1)
            active = [
                i for i, k in enumerate(value(bar, "Voices").split()) if k != "-1"
            ]
            if len(active) > 1:
                raise ValueError("目标轨含复声部，无法安全合并左手动作")
            group = []
            if active:
                voice = self.isolate(bar, "Voice", active[0])
                for j in range(len(value(voice, "Beats").split())):
                    beat = self.isolate(voice, "Beat", j)
                    ns = [
                        self.isolate(beat, "Note", i)
                        for i in range(len(value(beat, "Notes").split()))
                    ]
                    group.append((beat, ns))
            self.bars.append(group)

    def isolate(self, parent, kind, idx):
        """GP8 interns identical beats and notes. Detach shared paths before local edits."""
        field = kind + "s"
        keys = value(parent, field).split()
        k = keys[idx]
        node = self.pools[kind][k]
        if self.refs[kind][k] > 1:
            self.refs[kind][k] -= 1
            node = node.cloneNode(True)
            new = str(self.next[kind])
            self.next[kind] += 1
            node.setAttribute("id", new)
            child(self.root, field).appendChild(node)
            self.pools[kind][new] = node
            self.refs[kind][new] = 1
            keys[idx] = new
            put(parent, field, " ".join(keys))
            sub = {"Bar": "Voice", "Voice": "Beat", "Beat": "Note"}.get(kind)
            if sub:
                self.refs[sub].update(value(node, sub + "s").split())
        return node

    def annotate(self, edits):
        if not isinstance(edits, list) or not edits:
            raise ValueError("需要非空标注列表")
        changed = set()
        for edit in edits:
            i, j = edit["bar"], edit["beat"]
            if not (1 <= i <= len(self.bars) and 1 <= j <= len(self.bars[i - 1])):
                raise ValueError("标注拍位越界")
            b, ns = self.bars[i - 1][j - 1]
            if set(edit) - {
                "bar",
                "beat",
                "string",
                "left",
                "right",
                "let_ring",
                "text",
            }:
                raise ValueError("未知编辑字段")
            if not set(edit) & {"text", "left", "right", "let_ring"}:
                raise ValueError("没有可应用的标注")
            if "left" in edit:
                changed.add((i, j))
            if "text" in edit:
                put(b, "FreeText", edit["text"], True)
            if set(edit) & {"left", "right", "let_ring"}:
                targets = [n for n in ns if pitch(n, self.strings)[0] == edit["string"]]
                if len(targets) != 1:
                    raise ValueError(f"第 {i} 小节拍位 {j} 未找到唯一目标弦")
                n = targets[0]
                for key, tag, allowed in (
                    ("left", "LeftFingering", LH),
                    ("right", "RightFingering", dict(zip("pimac", "PIMAC"))),
                ):
                    if key in edit:
                        val = edit[key]
                        if (
                            key == "left"
                            and val is not None
                            and not pitch(n, self.strings)[1]
                        ):
                            raise ValueError("空弦不能标左手按指")
                        put(n, tag, None if val is None else allowed[str(val)])
                if "let_ring" in edit:
                    if not isinstance(edit["let_ring"], bool):
                        raise ValueError("let_ring 须为布尔值")
                    put(n, "LetRing", "" if edit["let_ring"] else None)

        for i, j in changed:
            fingers = {}
            for n in self.bars[i - 1][j - 1][1]:
                finger = value(n, "LeftFingering")
                if finger:
                    fret = pitch(n, self.strings)[1]
                    if fingers.setdefault(finger, fret) != fret:
                        raise ValueError(f"第 {i} 小节拍位 {j} 同指不能同时按不同品位")


def read_gp(path):
    with ZipFile(path) as z:
        if (
            len(set(z.namelist())) != len(z.namelist())
            or z.getinfo(SCORE).file_size > 64 * 1024**2
        ):
            raise ValueError("GP 内容重复或谱面过大")
        data = z.read(SCORE)
        if b"\0" in data or re.search(rb"<!DOCTYPE|<!ENTITY", data, re.I):
            raise ValueError("仅支持无 DTD 的 UTF-8 谱面")
        return data


def rewrite(source, dest, track=1, mode="original", edits=None):
    raw = read_gp(source)
    sheet = Sheet(raw, track)
    messages = []
    if mode == "practice" and edits and any("left" in e for e in edits):
        raise ValueError("自动练习版会规划左手，请在副本上单独调整左手和相应提示")
    if mode != "original":
        from .fingering import teach

        messages = teach(sheet, mode)
    if edits is not None:
        sheet.annotate(edits)
    if edits is None and mode == "original":
        raise ValueError("请选择教学模式或提供标注")
    for b in sheet.doc.getElementsByTagName("Beat"):
        if child(b, "Chord") is not None:
            put(b, "Chord", value(b, "Chord").strip(), True)
    changed = sheet.doc.toxml(encoding="utf-8")
    stats = audit(changed)
    if music(raw) != music(changed):
        raise ValueError("原谱演奏数据不一致，已取消")
    with ZipFile(source) as src, ZipFile(dest, "x") as out:
        out.comment = src.comment
        for item in src.infolist():
            out.writestr(item, changed if item.filename == SCORE else src.read(item))
    if read_gp(dest) != changed:
        raise ValueError("GP 写入失败")
    return {**stats, "review": messages}
