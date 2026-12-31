"""What goes in the tables under the grid — and what a selected row *is*.

Pure functions: a tab is built from a kind's schema, one map's entities of that
kind and the studio's table for the kind, so the contents of every tab can be
tested without starting a terminal and the widgets stay dumb. Nothing here opens
a file — and nothing here parses one either. What a tab shows of an entity is the
fields its schema lists, under their labels — a column each, or a row each in a
field-and-value table — and this side never learns what a `person_event` is.

Every coordinate shown is the number **written in the source**, because that is
the number you would type to change it. Offsets a macro adds while assembling
belong to the assembled bytes and appear nowhere in this file.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from crystal_studio_sdk.contract import (UNSAID, Entity, EntityKind, EntitySchema,
                                         FieldName, Ref, SourceText)
from crystal_studio_sdk.contract.schema import Field
from pret_toolkit.shared.coords import Tile

from .kinds import UNREADABLE_TITLE, KindTable, Layout

#: What a required cell with no value shows, unless its field groups the rows: the
#: dash the contract fills an unsaid header field with, imported rather than
#: respelled so the two cannot drift apart.
_NONE = UNSAID

_Y: FieldName = FieldName("y")
_X: FieldName = FieldName("x")


# --------------------------------------------------------------------------- #
# what a row is                                                               #
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Row:
    cells: list[str]
    #: None for a row that names nothing you can act on — a wild encounter, a
    #: roof colour. Such a row has nothing to edit or delete.
    ref: Ref | None = None
    #: Where this row's object stands, in coordinate tiles — which is what makes
    #: the grid a way to *navigate* rather than a picture beside the table: point
    #: at a tile, and the row that owns it is the row that says so here.
    #:
    #: The number written in the source, like every other coordinate on this side
    #: of the seam, and that is not a coincidence — a coordinate tile *is* the
    #: source number. The `+4` the `person_event` macro adds exists only in the
    #: assembled struct, which is why `play.boot` can hand the grid's cursor
    #: straight to `wYCoord` and be right.
    #:
    #: None for a row that is not on the map at all: a connection is a property of
    #: the whole edge, a wild encounter is not a place.
    tile: Tile | None = None


Table = tuple[list[str], list[Row]]


@dataclass(frozen=True)
class Tab:
    """One tab: its table, and what "Add new…" would mean on it."""
    name: str
    table: Table
    #: What the dim last row offers, e.g. "NPC". Empty = no adding here (Wild,
    #: Roof, Attributes), and the row is not drawn at all.
    adds: str = ""
    #: Why this tab is read-only, when it is. Shown above the table.
    note: str = ""
    #: None for a tab that lists no kind.
    kind: EntityKind | None = None
    #: Whether an entry of the kind can be removed.
    deletable: bool = False


#: Marks a row whose entity carries a warning: something wrong with an entry that
#: can still be edited, such as one past its list's `db N` count byte, which is
#: written in the file and never loaded by the game.
UNDECLARED = "⚠"

#: What the unreadable tab says above the reason.
_UNREADABLE_NOTE = ("this map's events do not parse, so nothing on it can be "
                    "listed or edited. Its shape is still real.")


#: The columns that hold numbers. A DataTable column is as wide as its widest
#: cell, and the dim "Add new NPC…" row at the foot of every tab was putting
#: twenty characters of prose in the first one — so `#`, a column of single
#: digits, was drawn twenty cells wide on every tab, and every number in it sat
#: under a stripe of empty air. The prompt has to go somewhere; it goes in the
#: first column that is *words*, where its width costs nothing.
NUMERIC = {"#", "y", "x", "qty", "scene", "sight", "coord", "offset", "strip", "delta"}


def prompt_column(cols: list[str]) -> int:
    """Which cell of the "Add new…" row its words are written in.

    Never column 0, which is where the ▸ goes: one cell wide, and a caret at the
    left edge is what makes the row scan as a row you can stand on.
    """
    return next((i for i, name in enumerate(cols) if i and name not in NUMERIC), 0)


# --------------------------------------------------------------------------- #
# building a tab                                                              #
# --------------------------------------------------------------------------- #


def build_tab(schema: EntitySchema, entities: Sequence[Entity],
              kind_table: KindTable) -> Tab:
    table: Table = (
        _build_field_value_table(schema, entities)
        if kind_table.layout is Layout.FIELD_AND_VALUE
        else _build_row_table(schema, entities, kind_table.grouped))
    adds: str = kind_table.adds if schema.editable else ""
    return Tab(kind_table.title, table, adds=adds, note=kind_table.note,
               kind=schema.kind, deletable=schema.deletable)


def build_unreadable_tab(why: str) -> Tab:
    table: Table = (["why"], [Row([why])])
    return Tab(UNREADABLE_TITLE, table, note=_UNREADABLE_NOTE)


def find_tile(entity: Entity) -> Tile | None:
    """The tile written in the entity's `y` and `x`, or None when either is not a
    number. Such an entity keeps its row but nothing can point at it on the grid,
    and pretending otherwise would put it at (0, 0)."""
    try:
        return Tile(y=int(entity.values.get(_Y, "")), x=int(entity.values.get(_X, "")))
    except ValueError:
        return None


def _build_row_table(schema: EntitySchema, entities: Sequence[Entity],
                     grouped: tuple[FieldName, ...]) -> Table:
    """An optional field that no entity fills is no column."""
    fields: list[Field] = [
        field for field in schema.fields
        if field.required or any(entity.values.get(field.name) for entity in entities)]
    rows: list[Row] = []
    above: Entity | None = None
    for entity in entities:
        cells: list[str] = _draw_cells(entity, above, fields, grouped)
        if entity.warning:
            cells[0] = f"{cells[0]} {UNDECLARED}"
        row: Row = _build_row(schema, entity, cells)
        rows.append(row)
        above = entity
    return [field.label for field in fields], rows


def _build_field_value_table(schema: EntitySchema,
                             entities: Sequence[Entity]) -> Table:
    """A required field always has a row, an optional one only with a value."""
    rows: list[Row] = [
        _build_row(schema, entity, [field.label, entity.values.get(field.name) or _NONE])
        for entity in entities for field in schema.fields
        if field.required or entity.values.get(field.name)]
    return ["field", "value"], rows


def _build_row(schema: EntitySchema, entity: Entity, cells: list[str]) -> Row:
    ref: Ref | None = entity.ref if schema.editable else None
    tile: Tile | None = find_tile(entity) if schema.has_position else None
    return Row(cells, ref, tile)


def _draw_cells(entity: Entity, above: Entity | None, fields: list[Field],
                grouped: tuple[FieldName, ...]) -> list[str]:
    repeated: set[FieldName] = _find_repeated_groups(entity, above, grouped)
    return ["" if field.name in repeated else _draw_value(entity, field, grouped)
            for field in fields]


def _draw_value(entity: Entity, field: Field, grouped: tuple[FieldName, ...]) -> str:
    value: SourceText | None = entity.values.get(field.name)
    if value:
        return value
    return "" if field.name in grouped or not field.required else _NONE


def _find_repeated_groups(entity: Entity, above: Entity | None,
                          grouped: tuple[FieldName, ...]) -> set[FieldName]:
    """The grouped fields that say what the row above says, up to the first one
    that differs."""
    repeated: set[FieldName] = set()
    if above is None:
        return repeated
    for name in grouped:
        if entity.values.get(name) != above.values.get(name):
            break
        repeated.add(name)
    return repeated
