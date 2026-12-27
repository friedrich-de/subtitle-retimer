"""Captions whose lines are placed on the screen one by one.

Japanese broadcast captions turned into ASS hold one event for every row of
text, each with a place of its own, and one more for every reading: the small
kana above a word (furigana). The styles say nothing about where or how large
a line is, the tags do. A player shows that as the broadcaster did.

Without the tags nothing of it is left. The rows of one caption stack up in
the wrong order, in the corner the style names, and the readings stand among
them as if somebody had said them. So where places are lost, because the
formatting goes or because the file is written as SRT, the readings are taken
out and the rows of a caption become one line of text.
"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import pairwise

import pysubs2

from retimer.model import Subtitle
from retimer.text import OVERRIDE_BLOCK, is_drawing, strip_tags

# From this share of its lines on, a script is one whose lines are placed one
# by one. A script by hand places its signs and leaves dialogue to the styles.
_PLACED_SHARE = 0.9
# A reading is written at half the size of the word below it, or a little more.
_READING_SIZE = 0.65
# How far above its row a reading sits, in heights of that row.
_READING_REACH = 1.6
# Two lines are on one row when their places differ by less than this share of the height.
_SAME_ROW = 0.5
# Pieces of a row with this much room between them, in widths of a letter, have a space there.
_PIECE_GAP = 0.4
# So many pieces that follow each other say how wide the letters really are.
_MIN_PIECES = 8

_POSITION = re.compile(r"\\pos\(\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*\)")
_SIZE_TAG = re.compile(r"\\(fscx|fscy|fs)(\d+(?:\.\d+)?)|\\(r)")
_READING = re.compile(r"[ぁ-ゖァ-ヺーゝゞヽヾ・゛゜･-ﾟ\s]+")
_OUTER_BREAKS = re.compile(r"^(?:\\[Nn]|\s)+|(?:\\[Nn]|\s)+$")


@dataclass(frozen=True)
class _Placed:
    """Where a line is on the screen, and how large its letters are."""

    id: int
    x: float
    y: float
    # The height of its largest letter, and the widths of a full-width letter
    # and of the whole line, going by the size of the font.
    height: float
    letter: float
    width: float
    text: str


def _place(line_id: int, text: str, style: pysubs2.SSAStyle) -> _Placed | None:
    position = _POSITION.search("".join(OVERRIDE_BLOCK.findall(text)))
    if position is None:
        return None
    x, y = float(position[1]), float(position[2])
    start = size, wide, tall = style.fontsize, style.scalex / 100, style.scaley / 100
    width = height = 0.0
    at = 0
    for block in [*OVERRIDE_BLOCK.finditer(text), None]:
        for char in text[at : block.start() if block else len(text)]:
            full = unicodedata.east_asian_width(char) not in ("Na", "H")
            width += (size + style.spacing) * wide * (1 if full else 0.5)
            height = max(height, size * tall)
        if block is None:
            break
        at = block.end()
        for name, value, reset in _SIZE_TAG.findall(block[0]):
            if reset:
                size, wide, tall = start
            elif name == "fs":
                size = float(value)
            elif name == "fscx":
                wide = float(value) / 100
            else:
                tall = float(value) / 100
    letter = style.fontsize + style.spacing
    return _Placed(line_id, x, y, height, letter, width, strip_tags(text))


class PlacedCaptions:
    """What the places of the lines say, for a script that places all of them.

    For any other subtitle there is nothing to say: no readings, no groups.
    """

    # Lines that show nothing, such as the space between two pieces of a row.
    blank: list[int]

    def __init__(self, subtitle: Subtitle) -> None:
        self._lines: dict[int, _Placed] = {}
        self._captions: list[list[_Placed]] = []
        self._narrower = 1.0
        self.blank = []
        if subtitle.format != "ass":
            return
        styles = subtitle.ssa.styles
        captions: defaultdict[tuple[int, int], list[_Placed]] = defaultdict(list)
        seen = 0
        for line in subtitle.lines:
            if line.is_comment or is_drawing(line.text):
                continue
            if not strip_breaks(strip_tags(line.text)):
                self.blank.append(line.id)
                continue
            seen += 1
            style = styles.get(line.style, pysubs2.SSAStyle.DEFAULT_STYLE)
            placed = _place(line.id, line.text, style)
            if placed is not None:
                self._lines[line.id] = placed
                captions[(line.start_ms, line.end_ms)].append(placed)
        if not seen or len(self._lines) < _PLACED_SHARE * seen:
            self._lines, self.blank = {}, []
            return
        self._captions = [caption for caption in captions.values() if len(caption) > 1]
        self._narrower = self._measure_letters()

    def _measure_letters(self) -> float:
        """How wide letters are drawn, against the size their font is given.

        The size of a font counts the room above and below its letters, and how
        much that is differs from font to font. Pieces of a row mostly follow
        each other without a gap, so their places tell.
        """
        readings = set(self.readings())
        shares = sorted(
            (after.x - piece.x) / piece.width
            for caption in self._captions
            for row in _rows([line for line in caption if line.id not in readings])
            for piece, after in pairwise(row)
            if piece.width >= piece.letter
        )
        return min(1.0, shares[len(shares) // 2]) if len(shares) >= _MIN_PIECES else 1.0

    def _has_gap(self, piece: _Placed, after: _Placed) -> bool:
        gap = after.x - piece.x - piece.width * self._narrower
        return gap >= _PIECE_GAP * piece.letter * self._narrower

    def readings(self) -> list[int]:
        """The lines that only say how a word in the row below them is read."""
        return sorted(
            line.id
            for caption in self._captions
            for line in caption
            if _READING.fullmatch(strip_breaks(line.text))
            and any(
                line.height <= _READING_SIZE * row.height
                and 0 < row.y - line.y <= _READING_REACH * row.height
                for row in caption
            )
        )

    def groups(self, without: set[int]) -> list[list[int]]:
        """The rows of every caption of two or more, in reading order."""
        groups = []
        for caption in self._captions:
            rows = _rows([line for line in caption if line.id not in without])
            group = [line.id for row in rows for line in row]
            if len(group) > 1:
                groups.append(group)
        return groups

    def join(self, texts: Mapping[int, str]) -> str:
        """One text for the lines of a caption, given what became of the text of each."""
        rows = _rows([self._lines[line_id] for line_id in texts])
        written = []
        for row in rows:
            text = ""
            before: _Placed | None = None
            for line in row:
                if before is not None and self._has_gap(before, line):
                    text += "\u3000"
                text += strip_breaks(texts[line.id]) + _reset(texts[line.id])
                before = line
            written.append(text)
        return "\\N".join(written)

    def __contains__(self, line_id: int) -> bool:
        return line_id in self._lines


def _rows(lines: Sequence[_Placed]) -> list[list[_Placed]]:
    """Lines as they are read: top to bottom, and left to right on one row."""
    rows: list[list[_Placed]] = []
    for line in sorted(lines, key=lambda line: (line.y, line.x, line.id)):
        if rows and line.y - rows[-1][0].y < _SAME_ROW * max(line.height, rows[-1][0].height):
            rows[-1].append(line)
        else:
            rows.append([line])
    return [sorted(row, key=lambda line: (line.x, line.id)) for row in rows]


def strip_breaks(text: str) -> str:
    """Text without the line breaks and the space around it."""
    return _OUTER_BREAKS.sub("", text)


def _reset(text: str) -> str:
    """Ends what the tags of a line switched on, so that it does not reach the next one."""
    return "{\\r}" if OVERRIDE_BLOCK.search(text) else ""


def make_plain(ssa: pysubs2.SSAFile) -> None:
    """Give every style and every line the look of a plain subtitle.

    White with a dark edge, at the bottom in the middle, in a size that fits
    the script's own measure of the screen.
    """

    def measure(name: str, default: int) -> int:
        try:
            return max(1, int(ssa.info.get(name, default)))
        except ValueError:
            return default

    # What players take when a script does not say.
    height, width = measure("PlayResY", 288), measure("PlayResX", 384)
    side = round(width * 0.04)
    for name in ssa.styles:
        ssa.styles[name] = pysubs2.SSAStyle(
            fontname="Arial",
            fontsize=round(height * 0.065, 1),
            primarycolor=pysubs2.Color(255, 255, 255),
            outlinecolor=pysubs2.Color(0, 0, 0),
            backcolor=pysubs2.Color(0, 0, 0, 128),
            outline=round(height * 0.0035, 1),
            shadow=round(height * 0.0015, 1),
            alignment=pysubs2.Alignment.BOTTOM_CENTER,
            marginl=side,
            marginr=side,
            marginv=round(height * 0.045),
        )
    ssa.info.pop("WrapStyle", None)
    for event in ssa.events:
        if event.is_comment:
            continue
        event.marginl = event.marginr = event.marginv = 0
        event.effect = ""
