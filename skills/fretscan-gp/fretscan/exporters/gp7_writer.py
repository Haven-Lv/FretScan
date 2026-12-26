"""Guitar Pro 7/8 容器及 GPIF。"""

from base64 import b64decode
from io import BytesIO
from pathlib import Path
import re
import struct
from xml.dom.minidom import Document, Element
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from ..models.chords import normalize_chord_name
from ..models.score import Beat, ChordDiagram, ScoreDocument, TabNote, Track
from .validator import clean_xml, key_info, prepare_score


def _build_binary_stylesheet() -> bytes:
    """生成 GP7/GP8 二进制样式表，默认同时在谱首和小节上方显示和弦名与指法图。"""
    entries: list[tuple[str, int, object]] = [
        ("StandardNotation/hideDynamics", 0, False),
        ("System/bracketExtendMode", 1, 1),
        ("Global/useSystemSignSeparator", 0, False),
        ("Global/DisplayTuning", 0, True),
        ("Global/DrawChords", 0, True),
        ("System/drawChordInScore", 0, True),
        ("System/trackNameModeSingle", 1, 0),
        ("System/trackNameModeMulti", 1, 0),
        ("System/shortTrackNameOnFirstSystem", 0, True),
        ("System/shortTrackNameOnOtherSystems", 0, True),
        ("System/horizontalTrackNameOnFirstSystem", 0, False),
        ("System/horizontalTrackNameOnOtherSystems", 0, False),
        ("System/ExtendedBarLines", 0, False),
        ("System/barIndexDrawType", 1, 1),
        ("Global/TuningDisplayMode", 1, 2),
    ]
    buf = bytearray(struct.pack(">I", len(entries)))
    for key, kind, value in entries:
        raw = key.encode("ascii")
        buf.append(len(raw))
        buf.extend(raw)
        buf.append(kind)
        if kind == 0:
            buf.append(1 if value else 0)
        elif kind == 1:
            buf.extend(struct.pack(">i", int(value)))
    return bytes(buf)


def _instrument_meta(t: Track) -> tuple[str, str, int, str]:
    """返回 GP8 (InstrumentSet Name, Type, IconId, Tuning Instrument)。"""
    prog = t.instrument_program
    if 32 <= prog <= 39 or t.string_count == 4:
        return ("Electric Bass", "electricBass", 5, "Bass")
    if prog == 24:
        return ("Nylon Guitar", "nylonGuitar", 1, "Guitar")
    if 26 <= prog <= 31:
        return ("Electric Guitar", "electricGuitar", 4, "Guitar")
    return ("Steel Guitar", "steelGuitar", 1, "Guitar")


def _build_part_configuration(track_count: int) -> bytes:
    """按音轨数生成 GP7/GP8 PartConfiguration（默认每轨同时开启标准谱与六线谱）。"""
    count = max(1, track_count)
    buf = bytearray(struct.pack(">I", count + 1))
    # 视图 0：多轨总谱视图
    buf.append(0)
    buf.extend(struct.pack(">I", count))
    buf.extend([3] * count)
    # 视图 1..N：单轨视图
    for _ in range(count):
        buf.append(0)
        buf.extend(struct.pack(">I", 1))
        buf.append(3)
    # 单轨激活单轨视图（与旧固定字节一致），多轨默认总谱视图
    buf.extend(struct.pack(">I", 1 if count == 1 else 0))
    return bytes(buf)


_CONFIG = {
    "LayoutConfiguration": "AAAABAAA//8=",
}
_CHORD_META_RE = re.compile(r"^([A-G][#b]?)([^/]*)(?:/([A-G][#b]?))?$")
_ACCIDENTAL_MAP = {"": "Natural", "#": "Sharp", "b": "Flat"}
_CHORD_DEGREES: dict[str, tuple[tuple[str, str], ...]] = {
    "": (("Third", "Major"), ("Fifth", "Perfect")),
    "m": (("Third", "Minor"), ("Fifth", "Perfect")),
    "7": (("Third", "Major"), ("Fifth", "Perfect"), ("Seventh", "Minor")),
    "maj7": (("Third", "Major"), ("Fifth", "Perfect"), ("Seventh", "Major")),
    "m7": (("Third", "Minor"), ("Fifth", "Perfect"), ("Seventh", "Minor")),
    "sus2": (("Second", "Major"), ("Fifth", "Perfect")),
    "sus4": (("Fourth", "Perfect"), ("Fifth", "Perfect")),
    "add9": (("Third", "Major"), ("Fifth", "Perfect"), ("Ninth", "Major")),
    "dim": (("Third", "Minor"), ("Fifth", "Diminished")),
    "aug": (("Third", "Major"), ("Fifth", "Augmented")),
    "5": (("Fifth", "Perfect"),),
    "6": (("Third", "Major"), ("Fifth", "Perfect"), ("Sixth", "Major")),
    "m6": (("Third", "Minor"), ("Fifth", "Perfect"), ("Sixth", "Major")),
    "9": (
        ("Third", "Major"),
        ("Fifth", "Perfect"),
        ("Seventh", "Minor"),
        ("Ninth", "Major"),
    ),
    "m9": (
        ("Third", "Minor"),
        ("Fifth", "Perfect"),
        ("Seventh", "Minor"),
        ("Ninth", "Major"),
    ),
    "dim7": (("Third", "Minor"), ("Fifth", "Diminished"), ("Seventh", "Diminished")),
    "m7b5": (("Third", "Minor"), ("Fifth", "Diminished"), ("Seventh", "Minor")),
    "7sus4": (("Fourth", "Perfect"), ("Fifth", "Perfect"), ("Seventh", "Minor")),
}
_VALUES = {
    1: "Whole",
    2: "Half",
    4: "Quarter",
    8: "Eighth",
    16: "16th",
    32: "32nd",
    64: "64th",
}
_SLIDES = {
    "shift": 1,
    "legato": 2,
    "out_down": 4,
    "out_up": 8,
    "in_below": 16,
    "in_above": 32,
}
_DIRECTION_TARGETS = {
    "Coda": "Coda",
    "DoubleCoda": "DoubleCoda",
    "Segno": "Segno",
    "SegnoSegno": "SegnoSegno",
    "DoubleSegno": "SegnoSegno",
    "Fine": "Fine",
}
_DIRECTION_JUMPS = {
    "ToCoda": "DaCoda",
    "DaCoda": "DaCoda",
    "DaDoubleCoda": "DaDoubleCoda",
    "DC": "DaCapo",
    "DaCapo": "DaCapo",
    "DCAlCoda": "DaCapoAlCoda",
    "DaCapoAlCoda": "DaCapoAlCoda",
    "DaCapoAlDoubleCoda": "DaCapoAlDoubleCoda",
    "DCAlFine": "DaCapoAlFine",
    "DaCapoAlFine": "DaCapoAlFine",
    "DSS": "DaSegnoSegno",
    "DalSegnoSegno": "DaSegnoSegno",
    **{
        "DaSegnoSegno" + ending: "DaSegnoSegno" + ending
        for ending in ("", "AlCoda", "AlDoubleCoda", "AlFine")
    },
    "DS": "DaSegno",
    "DalSegno": "DaSegno",
    "DaSegno": "DaSegno",
    "DSAlCoda": "DaSegnoAlCoda",
    "DalSegnoAlCoda": "DaSegnoAlCoda",
    "DaSegnoAlCoda": "DaSegnoAlCoda",
    "DaSegnoAlDoubleCoda": "DaSegnoAlDoubleCoda",
    "DSAlFine": "DaSegnoAlFine",
    "DalSegnoAlFine": "DaSegnoAlFine",
    "DaSegnoAlFine": "DaSegnoAlFine",
}


def _add(
    parent: Element,
    tag: str,
    value: object = None,
    *,
    cd: bool = False,
    **attrs: object,
) -> Element:
    doc = parent.ownerDocument
    node = doc.createElement(tag)
    parent.appendChild(node)
    for k, v in attrs.items():
        node.setAttribute(k, clean_xml(v))
    if value is not None:
        text = clean_xml(value)
        if cd:
            chunks = text.split("]]>")
            for i, chunk in enumerate(chunks):
                node.appendChild(
                    doc.createCDATASection(
                        (">" if i else "")
                        + chunk
                        + ("]]" if i < len(chunks) - 1 else "")
                    )
                )
        else:
            node.appendChild(doc.createTextNode(text))
    return node


def _prop(
    parent: Element, name: str, kind: str = "Enable", value: object = None
) -> Element:
    return _add(_add(parent, "Property", name=name), kind, value)


def _bool(v: bool) -> str:
    return str(v).lower()


def _automation(parent: Element, kind: str, index: int, value: str) -> None:
    a = _add(parent, "Automation")
    for k, v in (
        ("Type", kind),
        ("Linear", "false"),
        ("Bar", index),
        ("Position", 0),
        ("Visible", "true"),
        ("Value", value),
    ):
        _add(a, k, v, cd=k == "Value" and kind == "Sound")


def _chord_harmonic_meta(
    name: str,
) -> tuple[tuple[str, str], tuple[str, str], tuple[tuple[str, str], ...]] | None:
    key = normalize_chord_name(name)
    if not key:
        return None
    match = _CHORD_META_RE.fullmatch(key)
    if not match:
        return None
    root, quality, bass = match.groups()
    degrees = _CHORD_DEGREES.get(quality)
    if degrees is None:
        return None
    key_note = (root[0], _ACCIDENTAL_MAP[root[1:]])
    bass_raw = bass or root
    bass_note = (bass_raw[0], _ACCIDENTAL_MAP[bass_raw[1:]])
    return key_note, bass_note, degrees


def _diagram_signature(display_name: str, d: ChordDiagram | None) -> tuple:
    if d is None:
        return (display_name, None)
    return (
        display_name,
        tuple(-1 if f is None else f for f in d.frets),
        d.base_fret,
        tuple(d.barres),
        tuple(d.fingers),
    )


def _build_track_diagrams(
    score: ScoreDocument, t: Track
) -> tuple[list[tuple[str, str, ChordDiagram | None]], dict[int, str]]:
    """为单条音轨建立 0-based 整数和弦 ID 表及 Beat->ID 映射，不修改原 Beat.chord。"""
    entries: list[tuple[str, str, ChordDiagram | None]] = []
    sig_to_id: dict[tuple, str] = {}
    name_to_diagram: dict[str, ChordDiagram] = {}

    def register(display_name: str, d: ChordDiagram | None) -> str:
        sig = _diagram_signature(display_name, d)
        if sig in sig_to_id:
            return sig_to_id[sig]
        cid = str(len(entries))
        sig_to_id[sig] = cid
        entries.append((cid, display_name, d))
        return cid

    for name, d in score.chords.items():
        if len(d.frets) != t.string_count:
            continue
        display_name = d.name or name
        register(display_name, d)
        name_to_diagram.setdefault(name, d)
        name_to_diagram.setdefault(display_name, d)
        norm = normalize_chord_name(name)
        if norm:
            name_to_diagram.setdefault(norm, d)

    beat_chord_ids: dict[int, str] = {}
    for measure in t.bars:
        for beat in measure.beats:
            if not beat.chord and not beat.chord_diagram:
                continue
            display_name = beat.chord or beat.chord_diagram.name
            d = beat.chord_diagram
            if d is not None and len(d.frets) != t.string_count:
                d = None
            if d is None:
                d = name_to_diagram.get(display_name)
                if d is None:
                    norm = normalize_chord_name(display_name)
                    if norm:
                        d = name_to_diagram.get(norm)
            beat_chord_ids[id(beat)] = register(display_name, d)

    return entries, beat_chord_ids


def _diagram(
    items: Element, cid: str, display_name: str, d: ChordDiagram | None
) -> None:
    item = _add(items, "Item", id=cid, name=display_name)
    if d is not None:
        offset = d.base_fret - 1
        diagram = _add(
            item,
            "Diagram",
            stringCount=len(d.frets),
            fretCount=5,
            baseFret=offset,
            barsStates=" ".join(["1"] * 5),
        )
        for i, f in enumerate(d.frets):
            if f is not None and f >= 0:
                rel_fret = 0 if f == 0 else max(0, f - offset)
                _add(diagram, "Fret", string=i, fret=rel_fret)
        fingers = _add(diagram, "Fingering")
        for i, f in enumerate(d.frets):
            finger = (
                d.fingers[i] if d.fingers else (1 if f in d.barres and f > 0 else None)
            )
            if finger:
                _add(
                    fingers,
                    "Position",
                    finger={
                        1: "Index",
                        2: "Middle",
                        3: "Ring",
                        4: "Pinky",
                        "T": "Thumb",
                    }[finger],
                    string=i,
                    fret=max(1, f - offset),
                )
        for prop_name in ("ShowName", "ShowDiagram", "ShowFingering"):
            prop_el = _add(diagram, "Property", name=prop_name, type="bool")
            prop_el.setAttribute("value", "true")
    meta = _chord_harmonic_meta(display_name)
    if meta is not None:
        key_note, bass_note, degrees = meta
        chord_meta = _add(item, "Chord")
        _add(chord_meta, "KeyNote", step=key_note[0], accidental=key_note[1])
        _add(chord_meta, "BassNote", step=bass_note[0], accidental=bass_note[1])
        for interval, alteration in degrees:
            _add(
                chord_meta,
                "Degree",
                interval=interval,
                alteration=alteration,
                omitted="false",
            )


def _track(
    parent: Element,
    t: Track,
    index: int,
    diagrams: list[tuple[str, str, ChordDiagram | None]],
) -> None:
    inst_name, inst_type, icon_id, tuning_inst = _instrument_meta(t)
    track = _add(parent, "Track", id=index)
    _add(track, "Name", t.name, cd=True)
    _add(track, "ShortName", t.name[:8], cd=True)
    _add(track, "Color", "50 110 170")
    _add(track, "SystemsDefautLayout", 4)
    _add(track, "SystemsLayout")
    _add(track, "AutoBrush")
    _add(track, "PalmMute", 0)
    _add(track, "PlayingStyle", "StringedPick")
    _add(track, "UseOneChannelPerString")
    _add(track, "IconId", icon_id)
    inst_set = _add(track, "InstrumentSet")
    _add(inst_set, "Name", inst_name)
    _add(inst_set, "Type", inst_type)
    _add(inst_set, "LineCount", 5)
    elem = _add(_add(inst_set, "Elements"), "Element")
    _add(elem, "Name", "Pitched")
    _add(elem, "Type", "pitched")
    _add(elem, "SoundbankName")
    art = _add(_add(elem, "Articulations"), "Articulation")
    _add(art, "Name")
    _add(art, "StaffLine", 0)
    _add(art, "Noteheads", "noteheadBlack noteheadHalf noteheadWhole")
    _add(art, "TechniquePlacement", "outside")
    _add(art, "TechniqueSymbol")
    _add(art, "InputMidiNumbers")
    _add(art, "OutputRSESound")
    _add(art, "OutputMidiNumber", 0)
    trans = _add(track, "Transpose")
    _add(trans, "Chromatic", 0)
    _add(trans, "Octave", -1)
    strip = _add(_add(track, "RSE"), "ChannelStrip", version="E56")
    _add(
        strip,
        "Parameters",
        "0.5 0.5 0.5 0.5 0.5 0.5 0.5 0.5 0.5 1 0.5 0.5 0.8125 0.5 0.5 0.5",
    )
    _add(track, "ForcedSound", -1)
    connection = _add(track, "MidiConnection")
    _add(connection, "Port", index // 8)
    _add(connection, "PrimaryChannel", index % 8 * 2)
    _add(connection, "SecondaryChannel", index % 8 * 2 + 1)
    _add(connection, "ForeOneChannelPerString", "false")
    _add(track, "PlaybackState", "Default")
    _add(track, "AudioEngineState", "MIDI")
    count = max((len(b.verses()) for bar in t.bars for b in bar.beats), default=0)
    if count:
        lines = _add(track, "Lyrics", dispatched="true")
        for idx in range(count):

            def token(b):
                v = b.verses()
                return v[idx].replace(" ", "+") if idx < len(v) else ""

            start = next(
                (i for i, bar in enumerate(t.bars) if any(token(b) for b in bar.beats)),
                0,
            )
            tokens = [
                token(b)
                for bar in t.bars[start:]
                for b in bar.beats
                if not b.is_rest
                and not (b.notes and all(n.technique.tie_destination for n in b.notes))
            ]
            line = _add(lines, "Line")
            _add(line, "Text", " ".join(tokens).rstrip(), cd=True)
            _add(line, "Offset", start)
    p = _add(_add(_add(track, "Staves"), "Staff"), "Properties")
    _prop(p, "CapoFret", "Fret", t.capo)
    _prop(p, "FretCount", "Fret", 24)
    tuning = _add(p, "Property", name="Tuning")
    _add(tuning, "Pitches", " ".join(map(str, reversed(t.tuning))))
    _add(
        tuning,
        "Label",
        "Guitar Standard Tuning" if t.tuning == [64, 59, 55, 50, 45, 40] else "Custom",
        cd=True,
    )
    _add(tuning, "LabelVisible", "true")
    _add(tuning, "Flat")
    _add(tuning, "Instrument", tuning_inst)
    _prop(p, "PartialCapoFret", "Fret", 0)
    _prop(p, "PartialCapoStringFlags", "Bitset", "0" * t.string_count)
    _prop(p, "TuningFlat")
    for kind in ("DiagramCollection", "DiagramWorkingSet"):
        items = _prop(p, kind, "Items")
        for cid, display_name, d in diagrams:
            _diagram(items, cid, display_name, d)
    sound = _add(_add(track, "Sounds"), "Sound")
    name, path = f"Track_{index}_Initial", f"Midi/{t.instrument_program}"
    for k, v in (("Name", name), ("Label", name), ("Path", path), ("Role", "Factory")):
        _add(sound, k, v, cd=True)
    midi = _add(sound, "MIDI")
    _add(midi, "LSB", 0)
    _add(midi, "MSB", 0)
    _add(midi, "Program", t.instrument_program)
    _automation(_add(track, "Automations"), "Sound", 0, f"{path};{name};Factory")


def _note(parent: Element, t: Track, n: TabNote, hopo_dest: bool) -> None:
    note = _add(parent, "Note", id=len(parent.childNodes))
    if n.technique.left:
        _add(note, "LeftFingering", dict(zip("T1234", "PIMAC"))[n.technique.left])
    if n.technique.right:
        _add(note, "RightFingering", n.technique.right.upper())
    if n.technique.let_ring:
        _add(note, "LetRing")
    p = _add(note, "Properties")
    midi = t.sounding_midi(n.string, n.fret)
    for kind, number in (("ConcertPitch", midi), ("TransposedPitch", midi + 12)):
        pitch = _prop(p, kind, "Pitch")
        name = "C C# D D# E F F# G G# A A# B".split()[number % 12]
        _add(pitch, "Step", name[0])
        _add(pitch, "Accidental", name[1:])
        _add(pitch, "Octave", number // 12)
    _prop(p, "String", "String", t.string_count - n.string)
    _prop(p, "Fret", "Fret", n.fret)
    _prop(p, "Midi", "Number", midi)
    fx = n.technique
    for name, enabled in (
        ("Muted", fx.dead_note),
        ("PalmMuted", fx.palm_mute),
        ("HopoOrigin", fx.hammer_on or fx.pull_off),
        ("HopoDestination", hopo_dest),
    ):
        if enabled:
            _prop(p, name)
    if fx.slide != "none":
        _prop(p, "Slide", "Flags", _SLIDES[fx.slide])
    if fx.harmonic != "none":
        _prop(p, "HarmonicType", "HType", fx.harmonic.capitalize())
        _prop(p, "HarmonicFret", "HFret", n.fret if fx.harmonic == "natural" else 12)
    if fx.bend_semitones > 0:
        _prop(p, "Bended")
        for key, val in (
            ("OriginOffset", 0),
            ("MiddleOffset1", 50),
            ("MiddleOffset2", 50),
            ("DestinationOffset", 100),
            ("OriginValue", 0),
            ("MiddleValue", 25 * fx.bend_semitones),
            ("DestinationValue", 50 * fx.bend_semitones),
        ):
            _prop(p, "Bend" + key, "Float", val)
    if fx.tie_origin or fx.tie_destination:
        _add(
            note,
            "Tie",
            origin=_bool(fx.tie_origin),
            destination=_bool(fx.tie_destination),
        )
    if fx.staccato:
        _add(note, "Accent", 1)
    if fx.vibrato:
        _add(note, "Vibrato", "Slight")
    if fx.ghost:
        _add(note, "AntiAccent", "normal")
    _add(note, "InstrumentArticulation", 0)


def _beat(
    parent: Element,
    notes: Element,
    rhythms: Element,
    refs: dict[tuple[int, ...], int],
    t: Track,
    b: Beat,
    pending: set[int],
    beat_chord_ids: dict[int, str],
) -> None:
    beat = _add(parent, "Beat", id=len(parent.childNodes))
    _add(beat, "Dynamic", b.dynamic.upper())
    chord_id = beat_chord_ids.get(id(b))
    if chord_id is not None:
        _add(beat, "Chord", chord_id, cd=True)
    if b.strum.startswith("arpeggio"):
        _add(beat, "Arpeggio", b.strum.split("_")[-1].capitalize())
    d = b.duration
    key = (d.base, d.dots, d.tuplet_num, d.tuplet_den)
    if key not in refs:
        refs[key] = len(refs)
        rhythm = _add(rhythms, "Rhythm", id=refs[key])
        _add(rhythm, "NoteValue", _VALUES[d.base])
        if d.dots:
            _add(rhythm, "AugmentationDot", count=d.dots)
        if d.tuplet_num != d.tuplet_den:
            _add(rhythm, "PrimaryTuplet", num=d.tuplet_num, den=d.tuplet_den)
    _add(beat, "Rhythm", ref=refs[key])
    _add(beat, "ConcertPitchStemOrientation", "Undefined")
    if b.text:
        _add(beat, "FreeText", b.text, cd=True)
    ids = []
    # 击勾弦落点仅作用于紧邻下一拍的同弦音符，避免跨越休止或无关拍位错误连接。
    next_pending: set[int] = set()
    for n in b.notes:
        ids.append(str(len(notes.childNodes)))
        _note(notes, t, n, n.string in pending)
        if n.technique.hammer_on or n.technique.pull_off:
            next_pending.add(n.string)
    pending.clear()
    pending.update(next_pending)
    if ids:
        _add(beat, "Notes", " ".join(ids))
    p = _add(beat, "Properties")
    if b.strum in ("down", "up"):
        _prop(p, "Brush", "Direction", b.strum.capitalize())
    xp = _add(beat, "XProperties")
    if b.strum in ("down", "up"):
        _add(_add(xp, "XProperty", id="687935489"), "Int", 60)
    elif b.strum.startswith("arpeggio"):
        _add(_add(xp, "XProperty", id="687935489"), "Int", 120)
    if b.verses():
        lines = _add(beat, "Lyrics")
        for verse in b.verses():
            _add(lines, "Line", verse, cd=True)


def _gpif(score: ScoreDocument) -> bytes:
    doc = Document()
    root = doc.createElement("GPIF")
    doc.appendChild(root)
    _add(root, "GPVersion", "8.1.3")
    _add(root, "GPRevision", 13007, required=12024, recommended=13000)
    _add(_add(root, "Encoding"), "EncodingDescription", "GP8")
    m = score.metadata
    info = _add(root, "Score")
    for tag, value in (
        ("Title", m.title),
        ("SubTitle", m.subtitle),
        ("Artist", m.artist),
        ("Album", m.album),
        ("Words", ""),
        ("Music", ""),
        ("WordsAndMusic", ""),
        ("Copyright", ""),
        ("Tabber", m.tabber),
        ("Instructions", ""),
        ("Notices", m.notices),
        ("FirstPageHeader", ""),
        ("FirstPageFooter", ""),
        ("PageHeader", ""),
        ("PageFooter", ""),
    ):
        _add(info, tag, value, cd=True)
    _add(info, "ScoreSystemsDefaultLayout", 4)
    _add(info, "ScoreSystemsLayout")
    _add(info, "ScoreZoomPolicy", "Value")
    _add(info, "ScoreZoom", 1)
    _add(info, "MultiVoice", "1")
    master = _add(root, "MasterTrack")
    count = len(score.tracks)
    _add(master, "Tracks", " ".join(map(str, range(count))))
    autos = _add(master, "Automations")
    if score.tracks[0].bars[0].is_anacrusis:
        _add(master, "Anacrusis")
    _add(root, "AudioTracks")
    tracks, masters, bars, voices, beats, notes, rhythms = (
        _add(root, k)
        for k in ("Tracks", "MasterBars", "Bars", "Voices", "Beats", "Notes", "Rhythms")
    )
    track_chord_maps: list[dict[int, str]] = []
    for i, t in enumerate(score.tracks):
        diagrams, beat_chord_ids = _build_track_diagrams(score, t)
        track_chord_maps.append(beat_chord_ids)
        _track(tracks, t, i, diagrams)
    refs = {}
    pending = [set() for _ in score.tracks]
    fifths, minor = key_info(m.key_signature)
    for i, bar in enumerate(score.tracks[0].bars):
        if i == 0 or bar.tempo:
            _automation(autos, "Tempo", i, f"{bar.tempo or m.tempo} 2")
        mb = _add(masters, "MasterBar")
        key = _add(mb, "Key")
        _add(key, "AccidentalCount", fifths)
        _add(key, "Mode", "Minor" if minor else "Major")
        _add(key, "Sharps", "Sharps")
        _add(mb, "Time", f"{bar.time_numerator}/{bar.time_denominator}")
        write_form(mb, bar)
        if bar.section:
            section = _add(mb, "Section")
            _add(section, "Letter")
            _add(section, "Text", bar.section, cd=True)
        _add(mb, "Bars", " ".join(str(i * count + j) for j in range(count)))
        for j, t in enumerate(score.tracks):
            idx = i * count + j
            node = _add(bars, "Bar", id=idx)
            _add(node, "Voices", f"{idx} -1 -1 -1")
            _add(node, "Clef", "G2")
            voice = _add(voices, "Voice", id=idx)
            start = len(beats.childNodes)
            for b in t.bars[i].beats:
                _beat(
                    beats, notes, rhythms, refs, t, b, pending[j], track_chord_maps[j]
                )
            _add(
                voice, "Beats", " ".join(map(str, range(start, len(beats.childNodes))))
            )
    return doc.toxml(encoding="utf-8")


def write_form(mb, bar):
    """Shared by the preflight simulator and GPIF writer."""
    if bar.repeat_start or bar.repeat_end:
        _add(
            mb,
            "Repeat",
            start=_bool(bar.repeat_start),
            end=_bool(bar.repeat_end > 0),
            count=bar.repeat_end,
        )
    if bar.volta:
        _add(mb, "AlternateEndings", " ".join(str(v) for v in bar.volta))
    if bar.directions:
        dirs_el = _add(mb, "Directions")
        for mark in bar.directions:
            if mark in _DIRECTION_TARGETS:
                _add(dirs_el, "Target", _DIRECTION_TARGETS[mark])
            elif mark in _DIRECTION_JUMPS:
                _add(dirs_el, "Jump", _DIRECTION_JUMPS[mark])
            else:
                raise ValueError(f"不支持的跳转标记 {mark}")


def export_gp7_bytes(score: ScoreDocument) -> bytes:
    prepared = prepare_score(score)
    stream = BytesIO()
    with ZipFile(stream, "w") as z:

        def write(name, data):
            # ZipInfo 默认采用固定日期，重复编译不会随系统时钟变化。
            z.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED)

        write("VERSION", b"7.0")
        write("Content/", b"")
        write("Content/BinaryStylesheet", _build_binary_stylesheet())
        write(
            "Content/PartConfiguration",
            _build_part_configuration(len(prepared.tracks)),
        )
        for key, value in _CONFIG.items():
            write("Content/" + key, b64decode(value))
        from .audit import audit

        raw = _gpif(prepared)
        audit(raw, prepared)
        write("Content/score.gpif", raw)
    return stream.getvalue()


def write_gp7(score: ScoreDocument, path: Path | str) -> Path:
    path = Path(path)
    path.write_bytes(export_gp7_bytes(score))
    return path
