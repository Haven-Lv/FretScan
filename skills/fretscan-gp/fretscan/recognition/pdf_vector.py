"""按 PDF 点坐标识别六线谱，输出时映射到渲染页坐标。"""

from dataclasses import dataclass, field
import re
from statistics import median
import unicodedata

import pymupdf as fitz

from ..models.chords import normalize_chord_name
from ..models.score import (
    Bar,
    BarWarning,
    Beat,
    ChordDiagram,
    DurationValue,
    NoteTechnique,
    SourceBox,
    TabNote,
)
from .preprocess import PageInput, drawing_segments, merge_horizontal_lines


@dataclass
class PageRecognitionResult:
    let_ring_from: int | None = None
    expected_bars: int | None = None
    detection: str = "standard"
    string_count: int = 6
    metadata_patch: dict = field(default_factory=dict)
    capo: int | None = None
    time_signature: tuple[int, int] | None = None
    bars: list[Bar] = field(default_factory=list)
    chords: dict[str, ChordDiagram] = field(default_factory=dict)
    detected_style: str = "auto"
    warnings: list[BarWarning] = field(default_factory=list)


def is_section_label(text: str) -> bool:
    label = unicodedata.normalize("NFKC", text).strip(" []【】():")
    return bool(
        re.fullmatch(
            r"(?:前奏|主歌|导歌|副歌|预副歌|间奏|尾奏|桥段|结尾|尾声|Intro|Verse|Pre[- ]?Chorus|Chorus|Bridge|Interlude|Outro|Solo)(?:[A-Z]|[0-9]+)?",
            "".join(label.split()),
            re.I,
        )
    )


def header_count(lines):
    # Explicit labels or an isolated range. Reject dates, page fractions and unbounded spans.
    for line in lines:
        m = re.fullmatch(
            r"\s*(?:第|[Bb]ars?|小节)?\s*(\d{1,4})\s*[-–—~至]\s*(\d{1,4})\s*(?:小节)?\s*",
            line,
        )
        if m and 0 < int(m[1]) < int(m[2]) and int(m[2]) - int(m[1]) < 100:
            return int(m[2]) - int(m[1]) + 1
    return None


def parse_metadata_from_lines(lines: list[str]) -> dict:
    """返回扁平字段，capo、time_signature 由调用者分送音轨和小节。"""
    result = {}
    names = []
    for raw in lines:
        line = unicodedata.normalize("NFKC", raw).strip()
        if (
            not line
            or re.fullmatch(r"[\x00-\x7f]|[xXoO0\s]+", line)
            or normalize_chord_name(line)
        ):
            continue
        found = False
        for key, pattern in {
            "tempo": r"(?:bpm|速度|♩|♪|(?<!\d)=)\s*[:=]?\s*(\d{2,3})(?!\d)",
            "time_signature": r"(?<!\d)(\d{1,2})\s*/\s*(16|8|4|2)(?!\d)",
            "capo": r"(?:capo(?:\s+fret)?|变调夹\s*夹?|夹)\s*[:=]?\s*([一二三四五六七八九十]|\d{1,2})",
            "key_signature": r"(?:选调|调性|key|1\s*=)\s*[:=]?\s*([A-G][#b♯♭]?m?)",
            "original_key": r"原调\s*[:=]?\s*([A-G][#b♯♭]?m?)",
            "artist": r"^(?:演唱|歌手|原唱|作者|词曲|作曲|artist\b|by\b)\s*:?\s*(.+)",
            "title": r"^(?:歌名|曲名|标题|title)\s*:\s*(.+)",
        }.items():
            if not (m := re.search(pattern, line, re.I)):
                continue
            found = True
            value = m[1].strip()
            if key == "time_signature":
                # A naked 1/N in a page header is ambiguous. Accept an explicit meter label.
                if re.search(r"页|\bpage\b", line, re.I) or (
                    int(value) == 1
                    and not re.search(r"拍|meter|time signature", line, re.I)
                ):
                    continue
                if int(value) and key not in result:
                    result[key] = (int(value), int(m[2]))
            elif key in {"tempo", "capo"}:
                result[key] = (
                    int(value)
                    if value.isdigit()
                    else "零一二三四五六七八九十".index(value)
                )
            else:
                result.setdefault(key, value)
        if (
            not found
            and not is_section_label(line)
            and re.search(r"[a-zA-Z一-鿿]", line)
            and line.upper() not in {"TAB", "X", "P.M."}
            and not all(normalize_chord_name(t) for t in line.split())
        ):
            names.append(line)
    for key in ("title", "artist"):
        if names and key not in result:
            result[key] = names.pop(0)
    return result


def detect_style(bars, requested):
    if requested != "auto":
        return requested
    symbols = [
        n.source_symbol for bar in bars for beat in bar.beats for n in beat.notes
    ]
    pop = symbols.count("pluck_x") + sum(
        b.strum != "none" for bar in bars for b in bar.beats
    )
    ratio = pop / max(1, pop + symbols.count("number"))
    return "pop_strum" if ratio >= 0.9 else "mixed" if ratio > 0.1 else "numeric"


def apply_technique(t: NoteTechnique, symbol: str):
    key = symbol.lower().replace(".", "")
    if key in ("s", "/", "\\"):
        t.slide = "shift"
    elif key == "b":
        t.bend_semitones = 1
    elif key in ("h", "p", "~", "pm"):
        setattr(
            t,
            {"h": "hammer_on", "p": "pull_off", "~": "vibrato", "pm": "palm_mute"}[key],
            True,
        )


@dataclass
class Token:
    text: str
    rect: fitz.Rect
    size: float

    @property
    def x(self):
        return (self.rect.x0 + self.rect.x1) / 2

    @property
    def y(self):
        return (self.rect.y0 + self.rect.y1) / 2


def _tokens(page):
    # rawdict 同时提供 span 和逐字边界，避免把同一 span 中的歌词均分。
    spans, tokens = [], []
    for block in page.get_text(
        "rawdict", flags=fitz.TEXTFLAGS_RAWDICT & ~fitz.TEXT_PRESERVE_IMAGES
    )["blocks"]:
        for line in block.get("lines", []):
            for span in line["spans"]:
                chars = span["chars"]
                text = "".join(c["c"] for c in chars)
                spans.append(Token(text, fitz.Rect(span["bbox"]), span["size"]))
                for match in re.finditer(r"[一-鿿]|[^\s一-鿿]+", text):
                    word = match[0]
                    pattern = (
                        r"\d{1,2}|P\.?M\.?|."
                        if re.fullmatch(r"[\d×xX↑↓hps/\\b~]+", word)
                        else r".+"
                    )
                    for part in re.finditer(pattern, word):
                        rect = fitz.Rect()
                        for c in chars[
                            match.start() + part.start() : match.start() + part.end()
                        ]:
                            rect |= fitz.Rect(c["bbox"])
                        tokens.append(Token(part[0], rect, span["size"]))
    return spans, sorted(tokens, key=lambda t: t.x)


def _systems(horizontal, width):
    rows = merge_horizontal_lines(horizontal, width)
    for n in (6, 4):
        systems = []
        i = 0
        while i + n <= len(rows):
            group = rows[i : i + n]
            ys, starts, ends = zip(*group)
            gap = (ys[-1] - ys[0]) / (n - 1)
            i += 1
            if max(starts) >= min(ends) or any(
                abs(b - a - gap) > gap * 0.18 for a, b in zip(ys, ys[1:])
            ):
                continue
            # 四弦回退必须是独立线组，不能截取五线谱的前四线或后四线。
            if n == 4 and (
                (i > 1 and ys[0] - rows[i - 2][0] < 1.5 * gap)
                or (i + 3 < len(rows) and rows[i + 3][0] - ys[-1] < 1.5 * gap)
            ):
                continue
            systems.append((ys, median(starts), median(ends), gap))
            i += n - 1
        if systems:
            return systems
    return []


def _diagram(token, top, gap, vertical, horizontal, dots, tokens):
    near = [
        (x, a, b)
        for x, a, b in vertical
        if abs(x - token.x) < 4 * gap
        and token.y < a < b < top
        and gap < b - a < 7 * gap
    ]
    for _, a, b in near:
        xs = sorted({x for x, u, v in near if abs(a - u) + abs(b - v) < 0.35 * gap})
        if len(xs) not in (5, 6):
            continue
        ys = sorted(
            {
                y
                for y, x_start, r in horizontal
                if a - 0.2 * gap <= y <= b + 0.2 * gap
                and abs(x_start - xs[0]) + abs(r - xs[-1]) < 0.6 * gap
            }
        )
        if len(ys) not in (4, 5):
            continue
        dx = (xs[-1] - xs[0]) / (len(xs) - 1)
        if len(xs) == 5:
            xs.append(xs[-1] + dx)
        frets = [0] * 6
        for j, x in enumerate(xs):
            if any(
                t.text in ("x", "X", "×")
                and abs(t.x - x) < dx * 0.45
                and a - dx * 1.5 < t.y < a
                for t in tokens
            ):
                frets[j] = None
            for cx, cy in dots:
                if abs(cx - x) < dx * 0.45 and a < cy < b:
                    frets[j] = sum(y < cy for y in ys)
        if any(frets):
            return ChordDiagram(name=token.text, frets=frets, source="diagram")
    return None


_SMUFL_FLAGS = {
    "\ue240": 8,
    "\ue241": 8,
    "\ue242": 16,
    "\ue243": 16,
    "\ue244": 32,
    "\ue245": 32,
}
_SMUFL_DOT = "\ue1e7"


def _quantize(
    bar,
    xs,
    right,
    vertical,
    horizontal,
    bottom,
    gap,
    flags=(),
    aug_dots=(),
):
    stems = [
        (x, b) for x, a, b in vertical if a <= bottom + gap and b >= bottom + 1.4 * gap
    ]
    known = {}
    for i, x in enumerate(xs):
        end = next(((sx, b) for sx, b in stems if abs(sx - x) < 0.65 * gap), None)
        if end:
            sx, b = end
            beams = {
                round((b - y) / gap * 4)
                for y, x_start, r in horizontal
                if bottom + 0.5 * gap < y
                and abs(y - b) < 1.6 * gap
                and x_start - 0.3 * gap <= sx <= r + 0.3 * gap
            }
            base = 4 << min(2, len(beams))
            if not beams and flags:
                matched_flags = [
                    fbase
                    for fx, fy, fbase in flags
                    if -0.25 * gap <= fx - sx <= 1.25 * gap and abs(fy - b) <= 1.8 * gap
                ]
                if matched_flags:
                    base = max(matched_flags)
            dot_count = sum(
                1
                for dx, dy in aug_dots
                if 0.05 * gap <= dx - sx <= 1.35 * gap
                and bottom + 0.3 * gap <= dy <= b + 0.9 * gap
            )
            known[i] = DurationValue(base=base, dots=min(2, dot_count))
    missing = [i for i in range(len(xs)) if i not in known]
    remaining = bar.expected_quarter_beats() - sum(
        d.to_fraction() for d in known.values()
    )
    if missing and remaining > 0:
        widths = [b - a for a, b in zip(xs, xs[1:] + [right])]
        if len(xs) > 1:
            typical = median(widths[:-1])
            if not 0.55 * typical <= widths[-1] <= 1.6 * typical:
                widths[-1] = typical
        total = sum(widths[i] for i in missing)
        # 在 1/64 全音符网格上最小化间距误差，最后严格对齐拍号。
        options = [
            (DurationValue(base=b, dots=d))
            for b in (1, 2, 4, 8, 16, 32, 64)
            for d in range(3)
        ]
        values = {
            int(v.to_fraction() * 16): v
            for v in options
            if (v.to_fraction() * 16).denominator == 1
        }
        target = int(remaining * 16)
        states = {0: (0.0, [])}
        for i in missing:
            ideal = target * widths[i] / total
            nxt = {}
            for used, (cost, path) in states.items():
                for ticks, v in values.items():
                    new = used + ticks
                    error = cost + (ticks - ideal) ** 2 + v.dots * 0.1
                    if new <= target and (new not in nxt or error < nxt[new][0]):
                        nxt[new] = error, path + [v]
            states = nxt
        if target in states:
            known.update(zip(missing, states[target][1]))
        else:
            length = remaining / len(missing)
            if (length.denominator, length.numerator) in {
                (3, 2),
                (5, 4),
                (6, 4),
                (7, 4),
            }:
                for i in missing:
                    known[i] = DurationValue(
                        base=4,
                        tuplet_num=length.denominator,
                        tuplet_den=length.numerator,
                    )
            else:
                # 无法用常规时值或标准连音配平时，按最接近的常规时值落位并交由校验器暴露拍数不符，避免生成 4/4:5 等怪胎连音。
                for i in missing:
                    ideal = target * widths[i] / total
                    nearest_ticks = min(values, key=lambda t: abs(t - ideal))
                    known[i] = values[nearest_ticks]
    for i, beat in enumerate(bar.beats):
        beat.duration = known.get(i, DurationValue())
    if bar.actual_quarter_beats() != bar.expected_quarter_beats():
        bar.warnings.append(
            BarWarning(code="BEAT_MISMATCH", message="符杆时值与拍号不符")
        )


def _extract_system(
    result, system, index, tokens, horizontal, vertical, slopes, dots, box, above, below
):
    ys, left, right, g = system
    top, bottom = ys[0], ys[-1]
    from .marks import dot_pair, ring_text

    if result.let_ring_from is None and ring_text(
        [t.text for t in tokens if above <= t.y < top]
    ):
        result.let_ring_from = index + 1
    cuts = [left]
    arrows = []
    for x, a, b in sorted(vertical):
        if not left <= x <= right:
            continue
        overlap = min(bottom, b) - max(top, a)
        if overlap < 2 * g - 0.05 * g:
            continue
        head = next(
            (
                direction
                for y, direction in ((a, "down"), (b, "up"))
                if any(
                    abs(x - u) + abs(y - v) < 0.3 * g
                    and 0.2 * g < abs(u - r) < g
                    and 0.2 * g < abs(v - s) < 1.5 * g
                    for u, v, r, s in slopes
                )
            ),
            None,
        )
        if head:
            arrows.append((x, head))
        elif (
            overlap >= 0.75 * (bottom - top)
            and a <= top + 0.45 * g
            and bottom - 0.45 * g <= b <= bottom + 0.45 * g
            and x - cuts[-1] > 0.55 * g
            and right - x > 0.55 * g
        ):
            cuts.append(x)
    cuts.append(right)
    events = []
    modifiers = []
    chords = []
    lyrics = []
    flags = []
    aug_dots = []
    for t in tokens:
        if not left - g <= t.x <= right + g:
            continue
        if t.text in _SMUFL_FLAGS and bottom <= t.y <= below:
            flags.append((t.x, t.y, _SMUFL_FLAGS[t.text]))
            continue
        if t.text == _SMUFL_DOT and bottom <= t.y <= below:
            aug_dots.append((t.x, t.y))
            continue
        if above <= t.y < top - 0.45 * g:
            if key := normalize_chord_name(t.text):
                chords.append((t.x, key))
                if diagram := _diagram(t, top, g, vertical, horizontal, dots, tokens):
                    diagram.name = key
                    result.chords[key] = diagram
        elif bottom + 0.45 * g < t.y <= below:
            if re.fullmatch("[一-鿿]", t.text):
                lyrics.append(t)
        elif top - 0.45 * g <= t.y <= bottom + 0.45 * g and left <= t.x < right:
            string = min(range(len(ys)), key=lambda i: abs(t.y - ys[i])) + 1
            if t.text in ("↑", "↓"):
                arrows.append((t.x, "down" if t.text == "↑" else "up"))
            elif (harm := re.fullmatch(r"<(\d{1,2})>", t.text)) and int(harm[1]) <= 24:
                note = TabNote(
                    string=string,
                    fret=int(harm[1]),
                    source_symbol="number",
                    technique=NoteTechnique(harmonic="natural"),
                    bbox=box(t.rect),
                )
                events.append((t.x, note, None))
            elif (paren := re.fullmatch(r"[(（](\d{1,2})[)）]", t.text)) and int(
                paren[1]
            ) <= 24:
                events.append(
                    (
                        t.x,
                        TabNote(
                            string=string,
                            fret=int(paren[1]),
                            parenthesized=True,
                            bbox=box(t.rect),
                        ),
                        None,
                    )
                )
            elif t.text in ("×", "x", "X") or (
                t.text.isdecimal() and int(t.text) <= 24
            ):
                numeric = t.text.isdecimal()
                note = TabNote(
                    string=string,
                    fret=int(t.text) if numeric else 0,
                    source_symbol="number" if numeric else "pluck_x",
                    bbox=box(t.rect),
                )
                events.append((t.x, note, None))
            elif t.text.lower() in ("h", "p", "s", "/", "\\", "b", "~", "p.m.", "pm"):
                modifiers.append((t, string))
    events.extend((x, None, d) for x, d in arrows)
    for start, end in zip(cuts, cuts[1:]):
        local = sorted((e for e in events if start <= e[0] < end), key=lambda e: e[0])
        if end == right and start != left and not local and end - start < 2.2 * g:
            continue
        if start == left and end != right and not local:
            if end - start < 5 * g or any(
                start <= t.x < end
                and top - g < t.y < bottom + g
                and t.text.upper() == "TAB"
                for t in tokens
            ):
                continue
        num, den = result.time_signature or (4, 4)
        bar = Bar(
            index=len(result.bars),
            system_index=index,
            time_numerator=num,
            time_denominator=den,
            source_slice=box(fitz.Rect(start, above, end, below)),
        )
        bar.repeat_start = dot_pair(dots, start, (top + bottom) / 2, g, 1)
        bar.repeat_end = 2 if dot_pair(dots, end, (top + bottom) / 2, g, -1) else 0
        for y, x, r in horizontal:
            if not (
                top - 16 * g < y < top - 0.65 * g
                and abs(x - start) < 1.55 * g
                and r - x > 4 * g
            ):
                continue
            if not any(
                abs(u - x) < 0.35 * g and abs(a - y) < 0.25 * g and b - a > 0.4 * g
                for u, a, b in vertical
            ):
                continue
            label = next(
                (
                    v.text
                    for v in tokens
                    if x < v.x < x + 2 * g
                    and y < v.y < y + 2 * g
                    and re.fullmatch(r"[1-8][.、]?", v.text)
                ),
                None,
            )
            if label:
                bar.volta = [int(label[0])]
                bar.source_slice = box(
                    fitz.Rect(start, max(0, min(above, y - g)), end, below)
                )
        result.bars.append(bar)
        for t, string in modifiers:
            matches = [
                (abs(x - t.x), n)
                for x, n, _ in local
                if n and n.string == string and abs(x - t.x) <= 2 * g
            ]
            if matches and start <= t.x < end:
                apply_technique(
                    min(matches, key=lambda pair: pair[0])[1].technique, t.text
                )
        xs = []
        for x, n, d in local:
            if not xs or x - xs[-1] > 0.65 * g:
                xs.append(x)
                bar.beats.append(
                    Beat(
                        bbox=box(
                            fitz.Rect(
                                x - 0.45 * g,
                                top - 0.45 * g,
                                x + 0.45 * g,
                                bottom + 0.45 * g,
                            )
                        )
                    )
                )
            beat = bar.beats[-1]
            if n:
                beat.notes.append(n)
            if d:
                beat.strum = d
        if not xs:
            bar.warnings.append(
                BarWarning(code="LOW_CONFIDENCE", message="小节内未找到音符")
            )
            continue

        def nearest(x):
            return bar.beats[min(range(len(xs)), key=lambda i: abs(xs[i] - x))]

        for x, key in chords:
            if start <= x < end:
                beat = nearest(x)
                beat.chord = key
                beat.chord_diagram = result.chords.get(key)
        for t in lyrics:
            if start <= t.x < end:
                nearest(t.x).lyric += t.text
        _quantize(
            bar,
            xs,
            end,
            vertical,
            horizontal,
            bottom,
            g,
            flags=[(fx, fy, fb) for fx, fy, fb in flags if start <= fx < end],
            aug_dots=[(dx, dy) for dx, dy in aug_dots if start <= dx < end],
        )


def extract_vector_pdf_page(
    page_input: PageInput, tab_style: str = "auto"
) -> PageRecognitionResult:
    if page_input.pdf_path is None and page_input.pdf_bytes is None:
        raise ValueError("矢量识谱需要原始 PDF")
    result = PageRecognitionResult()
    with fitz.open(
        page_input.pdf_path, stream=page_input.pdf_bytes, filetype="pdf"
    ) as doc:
        page = doc[page_input.pdf_page_no or 0]
        width, height = page.cropbox.width, page.cropbox.height
        rotation, bounds = page.rotation_matrix, page.rect
        drawings = page.get_drawings()
        spans, tokens = _tokens(page)

    def box(rect):
        r = (rect * rotation) & bounds
        return SourceBox(
            page=page_input.page_index,
            x=r.x0 / bounds.width,
            y=r.y0 / bounds.height,
            w=r.width / bounds.width,
            h=r.height / bounds.height,
        )

    horizontal, vertical, slopes, dots = [], [], [], []
    for x, y, u, v in drawing_segments(drawings):
        if abs(y - v) <= min(width * 0.001, 0.04 * abs(x - u)):
            horizontal.append(((y + v) / 2, min(x, u), max(x, u)))
        elif abs(x - u) <= 0.04 * abs(y - v):
            vertical.append(((x + u) / 2, min(y, v), max(y, v)))
        else:
            slopes.extend([(x, y, u, v), (u, v, x, y)])
    for path in drawings:
        r = path["rect"]
        if path.get("fill") is not None and 0.6 * r.height < r.width < 1.6 * r.height:
            dots.append(((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2))
    systems = _systems(horizontal, width)
    limit = systems[0][0][0] - 0.45 * systems[0][-1] if systems else height
    header = [
        t.text for t in sorted(spans, key=lambda t: (-t.size, t.y)) if t.y < limit
    ]
    result.expected_bars = header_count(header)
    if systems:
        result.string_count = len(systems[0][0])
    meta = parse_metadata_from_lines(header)
    result.capo = meta.pop("capo", None)
    result.time_signature = meta.pop("time_signature", None)
    result.metadata_patch = meta
    if not systems:
        result.warnings.append(
            BarWarning(code="LOW_CONFIDENCE", message="未检测到独立六线或四线谱系统")
        )
    for i, system in enumerate(systems):
        ys, _, _, g = system
        above = max(0, ys[0] - 10 * g)
        below = min(height, ys[-1] + 6 * g)
        if i:
            above = max(above, (systems[i - 1][0][-1] + ys[0]) / 2)
        if i + 1 < len(systems):
            below = min(below, (ys[-1] + systems[i + 1][0][0]) / 2)
        _extract_system(
            result,
            system,
            i,
            tokens,
            horizontal,
            vertical,
            slopes,
            dots,
            box,
            above,
            below,
        )
    result.detected_style = detect_style(result.bars, tab_style)
    return result
