# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING

"""The isomorphic keygrid: cells in columns and rows, their notes and roles, and the hit test.

Every cell has two coordinates (EigenD's key model, ported as an idea): the physical one (col,
row; col 0 at the left, row 0 at the bottom) and the musical one (row, key) the scaler turns into a
note. In this grid the musical row is the physical row and the key is the column; the scaler's
row offset makes the grid isomorphic (e.g. 5 semitones: rows in fourths; 3 scale steps in an
in-key layout).

Touch positions are normalised to the grid: x 0..1 from the left, y 0..1 from the top (as on the
screen). The hit test returns the cell and the position inside it, fx 0..1 from the left and fy
0..1 from the bottom (so 0 is the bottom of the cell, as the CC74 of the absolute Y mode).

Qt-free: the QML surface and the touch controllers (later) draw what ``cells`` says.
"""

import math
from dataclasses import dataclass, field

from .scaler import OUTSIDE, Scaler, note_name


@dataclass
class Cell:
    col: int
    row: int
    note: float
    """The float note of the cell's centre (the scaler's output)."""
    role: str
    """scaler.TONIC, IN_SCALE or OUTSIDE."""
    visible: bool = True
    """False for an out-of-scale cell while they are hidden: drawn empty, not playable."""

    @property
    def mrow(self) -> int:
        """The musical row (course) of the cell."""
        return self.row

    @property
    def mkey(self) -> int:
        """The musical key of the cell (scale degrees or semitones, see Scaler.key_unit)."""
        return self.col

    @property
    def playable(self) -> bool:
        return self.visible and 0 <= round(self.note) <= 127

    @property
    def name(self) -> str:
        return note_name(self.note)


@dataclass
class Hit:
    cell: Cell
    fx: float
    """0..1 from the left edge of the cell."""
    fy: float
    """0..1 from the bottom edge of the cell."""


@dataclass
class Keygrid:
    columns: int = 12
    rows: int = 6
    scaler: Scaler = field(default_factory=Scaler)
    show_outside: bool = True
    """Out-of-scale cells: shown (dimmed by the surface) or hidden (empty, not playable)."""

    def __post_init__(self):
        self.cells: list[Cell] = []
        self.layout()

    def layout(self) -> None:
        """Compute the cells again (after a change of the scaler or the size)."""
        if self.columns < 1 or self.rows < 1:
            raise ValueError("a grid has at least one column and one row")
        self.cells = []
        for row in range(self.rows):
            for col in range(self.columns):
                note = self.note_at(row, col)
                role = self.scaler.role(note)
                self.cells.append(Cell(col, row, note, role, self.show_outside or role != OUTSIDE))

    def cell(self, col: int, row: int) -> Cell | None:
        if 0 <= col < self.columns and 0 <= row < self.rows:
            return self.cells[row * self.columns + col]
        return None

    def note_at(self, row: int, col: float) -> float:
        """The note of a column of a row; also beyond the grid's edges (a glide may leave it)."""
        return self.scaler.note(row, col)

    def hit(self, x: float, y: float) -> Hit | None:
        """The cell under a normalised position (x from the left, y from the top), None outside."""
        if not (0 <= x < 1 and 0 <= y < 1):
            return None
        u = x * self.columns
        v = (1 - y) * self.rows
        col = min(self.columns - 1, int(math.floor(u)))
        row = min(self.rows - 1, int(math.floor(v)))
        return Hit(self.cell(col, row), u - col, v - row)

    def column_position(self, x: float) -> float:
        """A normalised x in column units, the centre of column c at c (for the glide)."""
        return x * self.columns - 0.5

    def row_position(self, y: float) -> float:
        """A normalised y in row units from the bottom, the bottom edge of row r at r."""
        return (1 - y) * self.rows
