"""音符从细弦起计，和弦图按吉他手习惯从粗弦起写。"""

from fractions import Fraction
from typing import Literal, Self
from uuid import uuid4

from pydantic import BaseModel, Field, model_validator


class SourceBox(BaseModel):
    page: int = 0
    x: float = 0
    y: float = 0
    w: float = 0
    h: float = 0
    coord_unit: Literal["ratio", "px"] = "ratio"


class ChordDiagram(BaseModel):
    name: str
    frets: list[int | None] = Field(min_length=4, max_length=8)
    base_fret: int = Field(1, ge=1)
    barres: list[int] = Field(default_factory=list)
    fingers: list[Literal[0, 1, 2, 3, 4, "T"] | None] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_positions(self):
        if self.fingers and (
            len(self.fingers) != len(self.frets)
            or any(i and (f or 0) <= 0 for i, f in zip(self.fingers, self.frets))
        ):
            raise ValueError("和弦指位须与各弦对应，空弦或禁弹弦请填 0 或 null")
        return self

    source: Literal["diagram", "library", "manual"] = "library"

    def fret_for_string(self, string_1based: int) -> int | None:
        if not 1 <= string_1based <= len(self.frets):
            raise ValueError("弦号超出和弦图范围")
        fret = self.frets[-string_1based]
        return None if fret == -1 else fret


class NoteTechnique(BaseModel):
    left: Literal["1", "2", "3", "4", "T"] | None = None
    right: Literal["p", "i", "m", "a", "c"] | None = None
    let_ring: bool = False
    hammer_on: bool = False
    pull_off: bool = False
    slide: Literal[
        "none", "shift", "legato", "in_below", "in_above", "out_down", "out_up"
    ] = "none"
    bend_semitones: float = 0.0
    vibrato: bool = False
    palm_mute: bool = False
    harmonic: Literal["none", "natural", "artificial", "pinch"] = "none"
    dead_note: bool = False
    tie_origin: bool = False
    tie_destination: bool = False
    ghost: bool = False
    staccato: bool = False


class TabNote(BaseModel):
    parenthesized: bool = Field(default=False, exclude=True)
    # 暂存识别越界值，供逐小节校验和人工纠错。
    string: int
    fret: int
    source_symbol: Literal["number", "pluck_x", "strum", "dead_x", "manual"] = "number"
    confidence: float = 1.0
    edited: bool = False
    technique: NoteTechnique = Field(default_factory=NoteTechnique)
    bbox: SourceBox | None = None


class DurationValue(BaseModel):
    base: Literal[1, 2, 4, 8, 16, 32, 64] = 8
    dots: Literal[0, 1, 2] = 0
    tuplet_num: int = Field(1, gt=0)
    tuplet_den: int = Field(1, gt=0)

    def to_fraction(self) -> Fraction:
        return Fraction(4 * self.tuplet_den, self.base * self.tuplet_num) * (
            2 - Fraction(1, 2**self.dots)
        )


class Beat(BaseModel):
    id: str = Field(default_factory=lambda: uuid4().hex[:16])
    duration: DurationValue = Field(default_factory=DurationValue)
    is_rest: bool = False
    notes: list[TabNote] = Field(default_factory=list)
    chord: str | None = None
    chord_diagram: ChordDiagram | None = None
    strum: Literal["none", "down", "up", "arpeggio_down", "arpeggio_up"] = "none"
    lyric: str = ""
    lyrics: list[str] = Field(default_factory=list, max_length=5)

    @model_validator(mode="after")
    def check_verses(self):
        if self.lyrics and self.lyric and self.lyric != self.lyrics[0]:
            raise ValueError("lyric 与 lyrics 首行不一致")
        return self

    def verses(self):
        return self.lyrics or ([self.lyric] if self.lyric else [])

    text: str = ""
    dynamic: Literal["ppp", "pp", "p", "mp", "mf", "f", "ff", "fff"] = "f"
    confidence: float = 1.0
    bbox: SourceBox | None = None


class BarWarning(BaseModel):
    code: str
    severity: Literal["warning", "error", "info"] = "warning"
    message: str
    beat_id: str | None = None


class Bar(BaseModel):
    index: int = Field(ge=0)
    time_numerator: int = Field(4, gt=0)
    time_denominator: int = Field(4, gt=0)
    tempo: int | None = None
    section: str = ""
    repeat_start: bool = False
    repeat_end: int = 0
    volta: list[int] = Field(default_factory=list)
    directions: list[str] = Field(default_factory=list)
    is_anacrusis: bool = False
    beats: list[Beat] = Field(default_factory=list)
    source_slice: SourceBox | None = None
    source_page: int | None = None
    source_row: int | None = None
    system_index: int = 0
    warnings: list[BarWarning] = Field(default_factory=list)

    def expected_quarter_beats(self) -> Fraction:
        return Fraction(4 * self.time_numerator, self.time_denominator)

    def actual_quarter_beats(self) -> Fraction:
        return sum((b.duration.to_fraction() for b in self.beats), Fraction())


class Track(BaseModel):
    name: str = "吉他"
    instrument_program: int = Field(25, ge=0, le=127)
    string_count: int = Field(6, ge=4, le=8)
    tuning: list[int] = Field(default_factory=lambda: [64, 59, 55, 50, 45, 40])
    capo: int = Field(0, ge=0)
    bars: list[Bar] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_tuning(self) -> Self:
        if len(self.tuning) != self.string_count:
            raise ValueError("调弦音高数量必须等于弦数")
        return self

    def sounding_midi(self, string_1based: int, fret: int) -> int:
        if not 1 <= string_1based <= self.string_count:
            raise ValueError("弦号越界")
        return self.tuning[string_1based - 1] + self.capo + fret


class ScoreMetadata(BaseModel):
    title: str = "未命名吉他谱"
    subtitle: str = ""
    artist: str = ""
    album: str = ""
    tabber: str = "FretScan"
    tempo: int = 100
    key_signature: str = "C"
    original_key: str = ""
    tab_style: Literal["auto", "numeric", "pop_strum", "mixed"] = "auto"
    notices: str = ""


class ScoreDocument(BaseModel):
    version: str = "1.0"
    metadata: ScoreMetadata = Field(default_factory=ScoreMetadata)
    chords: dict[str, ChordDiagram] = Field(default_factory=dict)
    tracks: list[Track] = Field(default_factory=list)
    recognition: dict = Field(default_factory=dict)
    page_count: int = 1
    recognition_engine: str = "cpu"
    warnings: list[BarWarning] = Field(default_factory=list)
