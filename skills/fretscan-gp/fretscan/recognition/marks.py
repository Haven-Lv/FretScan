"""Musical marks anchored by staff spacing. Keep the evidence separate from the proposed notes."""

import re
import cv2
import numpy as np


def parts(mask):
    return (
        cv2.connectedComponentsWithStats(mask.astype(np.uint8))[2][1:].tolist()
        if mask.size
        else []
    )


def dot_pair(points, boundary, middle, g, side):
    """Two vertically aligned dots in the central spaces, just inside a barline."""
    close = [(x, y) for x, y in points if 0.22 * g < side * (x - boundary) < 1.7 * g]
    for x, y in close:
        if not 0.3 * g < middle - y < 1.35 * g:
            continue
        if any(
            abs(u - x) < 0.24 * g
            and abs((v - middle) - (middle - y)) < 0.32 * g
            and 0.35 * g < v - middle < 1.35 * g
            for u, v in close
        ):
            return True
    return False


def repeat_marks(ink, ys, start, end, g):
    top, bottom = ys[0], ys[-1]
    center = (top + bottom) / 2
    result = []
    for edge, side in [(start, 1), (end, -1)]:
        x0 = max(0, edge - round(2 * g))
        x1 = edge + round(2 * g)
        band = ink[top : bottom + 1, x0:x1]
        if band.size == 0:
            continue
        # A broken staff can mimic punctuation. Require both dots and an actual vertical line.
        if np.max(np.count_nonzero(band, axis=0)) < 0.75 * (bottom - top):
            continue
        horizontal = cv2.morphologyEx(
            band, cv2.MORPH_OPEN, np.ones((1, max(2, round(1.45 * g))), np.uint8)
        )
        dots = [
            (x0 + x + w / 2, top + y + h / 2)
            for x, y, w, h, n in parts(cv2.subtract(band, horizontal))
            if 0.12 * g <= w <= 0.49 * g
            and 0.12 * g <= h <= 0.49 * g
            and 0.60 < h / w < 1.7
            and n >= 0.47 * w * h
        ]
        if dot_pair(dots, edge, center, g, side):
            result.append("repeat_start" if side == 1 else "repeat_end")
    return result


def voltas(ink, top, previous, cuts, g, recognize):
    """A left hook, a long horizontal and a number underneath, aligned to a bar."""
    y0 = max(0, int(previous) + 1, round(top - 16 * g))
    band = ink[y0 : max(y0, round(top - 0.8 * g))]
    if not band.size:
        return {}
    rules = cv2.morphologyEx(
        band, cv2.MORPH_OPEN, np.ones((1, max(3, round(4.5 * g))), np.uint8)
    )
    marks = {}
    for x, y, w, h, _ in parts(rules):
        if h > 0.34 * g or x < cuts[0] - 1.5 * g or x >= cuts[-1]:
            continue
        start = min(cuts[:-1], key=lambda z: abs(z - x))
        if abs(start - x) > 1.55 * g:
            continue
        left = max(0, x - round(0.3 * g))
        crop = band[y + h : y + round(2.2 * g), left : x + round(2.7 * g)]
        boxes = parts(crop)
        if not any(
            abs(a + left - x) < 0.32 * g
            and cw < 0.36 * g
            and b < 0.25 * g
            and ch >= 0.45 * g
            for a, b, cw, ch, _ in boxes
        ):
            continue
        for a, b, cw, ch, n in sorted(boxes):
            if not (
                0.2 * g < a + left - x < 1.4 * g
                and b < 0.65 * g
                and 0.18 * g <= cw <= 1.2 * g
                and 0.5 * g < ch < 1.8 * g
            ):
                continue
            value, certainty = recognize(crop[b : b + ch, a : a + cw])
            if value in "12345678" and len(value) == 1 and certainty >= 0.65:
                marks[start] = (int(value), int(y0 + y), int(x + w))
            break
    return marks


def brackets(rects, clean, g):
    """Remove a matched pair of curved side strokes only. Retain every enclosed digit."""

    def curve(rect):
        x, y, r, b = rect
        if not (0.78 * g <= b - y <= 1.5 * g and 0.10 * g <= r - x <= 0.56 * g):
            return 0
        widths = []
        for part in np.array_split(clean[y:b, x:r], 3):
            xs = np.nonzero(part)[1]
            if not xs.size:
                return 0
            widths.append(xs.mean())
        first, middle, last = widths
        if min(first, last) - middle > 0.035 * g:
            return 1
        if middle - max(first, last) > 0.035 * g:
            return -1
        return 0

    wrapped = set()
    sides = set()
    for i, rect in enumerate(rects):
        if curve(rect) != 1:
            continue
        for j in (i + 2, i + 3):
            if j >= len(rects):
                continue
            other = rects[j]
            if (
                0.32 * g < other[0] - rect[2] < 2.1 * g
                and abs(rect[1] - other[1]) < 0.24 * g
                and abs(rect[3] - other[3]) < 0.24 * g
                and curve(other) == -1
                and all(0.32 * g <= b - y < 1.18 * g for _, y, _, b in rects[i + 1 : j])
            ):
                wrapped.update(rects[i + 1 : j])
                sides.update([rect, other])
                break
    return [r for r in rects if r not in sides], wrapped


def wavy_columns(clean, g):
    """Distinguish a wavy shaft from a straight brush before removing stems."""
    result = []
    for x, y, w, h, _ in parts(clean):
        if not (h > 2.55 * g and 0.30 * g <= w <= 0.93 * g and h > 3 * w):
            continue
        crop = clean[y : y + h, x : x + w]
        trim = round(0.65 * g)
        centers = [np.flatnonzero(row).mean() for row in crop[trim:-trim] if row.any()]
        if len(centers) < g:
            continue
        a = np.array(centers)
        widths = np.count_nonzero(crop[trim:-trim], axis=1)
        # Thin straight lines with a few glyphs attached are barlines or stems.
        if np.median(widths) < 0.20 * g and np.std(a) < 0.08 * g:
            continue
        if np.quantile(widths, 0.9) > 2.2 * max(1, np.median(widths)):
            continue
        # A pair of digits joined by a straight stem moves only at its ends.
        middle = np.array_split(a, 3)[1]
        if not middle.size or np.ptp(middle) < max(0.8, 0.045 * g):
            continue
        swings = (a > np.mean(a)).astype(int)
        if np.ptp(a) < max(1, 0.065 * g) or np.sum(np.abs(np.diff(swings))) < 4:
            continue
        direction = (
            "down"
            if np.count_nonzero(crop[:trim]) > np.count_nonzero(crop[-trim:])
            else "up"
        )
        result.append((x, y, w, h, direction))
    return result


def ring_text(words):
    text = re.sub(r"[^a-z]", "", " ".join(words).lower())
    return "letringthroughout" in text


def resolve_marks(score):
    """Resolve across page breaks after the reading order is known. Never invent a missing fret."""
    previous = None
    pending = []
    for bar in score.tracks[0].bars:
        row = score.recognition["pages"][bar.source_page - 1]

        def flag(kind, **detail):
            row.setdefault("evidence", []).append(
                dict(bar=bar.index + 1, row=bar.source_row, kind=kind, **detail)
            )

        if bar.repeat_start:
            flag("repeat_start")
        if bar.repeat_end:
            flag("repeat_end", count=bar.repeat_end)
        if bar.volta:
            flag("volta", ending=bar.volta)
            pending = [bar] if bar.volta == [1] else []
        elif pending:
            pending.append(bar)
        if bar.repeat_end and pending:
            if len(pending) > 1:
                flag("volta_candidate", start=pending[0].index + 1, end=bar.index + 1)
                # A short ending or shared passage can be intentional. Only
                # carry across the immediately following closing bar as a draft.
                if len(pending) == 2:
                    bar.volta = [1]
            pending = []
        if not bar.beats:
            previous = None
        for index, beat in enumerate(bar.beats, 1):
            if beat.strum.startswith("arpeggio"):
                flag(beat.strum, beat=index)
            for note in beat.notes:
                if not note.parenthesized:
                    continue
                candidates = (
                    [
                        n
                        for n in previous.notes
                        if n.string == note.string
                        and n.fret == note.fret
                        and n.source_symbol == "number"
                        and not n.technique.dead_note
                    ]
                    if previous
                    else []
                )
                if (
                    len(candidates) == 1
                    and note.source_symbol == "number"
                    and len([n for n in beat.notes if n.string == note.string]) == 1
                ):
                    candidates[0].technique.tie_origin = True
                    note.technique.tie_destination = True
                    flag("parenthesis_tie", beat=index, string=note.string)
                else:
                    note.technique.ghost = True
                    flag("parenthesis_unresolved", beat=index, string=note.string)
            previous = beat if not beat.is_rest else None
    ringing = False
    for bar in score.tracks[0].bars:
        row = score.recognition["pages"][bar.source_page - 1]
        if row.get("let_ring_from") == bar.source_row and not ringing:
            ringing = True
            row.setdefault("evidence", []).append(
                dict(kind="let_ring_throughout", bar=bar.index + 1, row=bar.source_row)
            )
        if ringing:
            for beat in bar.beats:
                for n in beat.notes:
                    if not n.technique.dead_note and not n.technique.palm_mute:
                        n.technique.let_ring = True
