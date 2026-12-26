"""Everything about one map, read once, in a form the view can draw.

Split out of :mod:`.session` when that module grew past the size where one file
is still one idea: the session is the *model* — it owns the linter, the history
and the writing — and this is the reading. Nothing in here mutates anything, and
nothing in here takes a lock, which is what lets `Session.load` run it on a
thread while the UI stays alive.

Nothing in here opens a file either, any more. Every question about the tree
goes to the mounted hack's read adapter (`hacks/mount`), which answers with the
tree's schemas, a map's entities of each kind and its blocks, and this module
only assembles those answers into the :class:`MapData` the view draws. Which five
files a map's eight header facts are spread across, and what each of them calls
the map, is exactly the knowledge that made this module prism's; it is the
adapter's now, and that is why the view is still not allowed to ask.

A map whose entries cannot all be read still comes back **with its geometry**,
and the reason where those entries would have been. Hiding a broken map from the
person looking for the break is the worst thing this could do.
"""

from __future__ import annotations

from dataclasses import dataclass

from crystal_studio_sdk.contract import (Blocks, Entity, EntityKind, MapConst,
                                         MapLabel, Reads, Unreadable)
from pret_toolkit.shared.coords import Tile

from .kinds import KIND_TABLES, LETTER_PRECEDENCE, KindTable
from .model import MapData, MapGeometry
from .tables import Tab, build_tab, build_unreadable_tab, find_tile


@dataclass(frozen=True)
class _Listing:
    """One map's entries: their tabs, their letters on the grid, and why some of
    them could not be read."""
    tabs: list[Tab]
    marks: dict[Tile, str]
    refusal: str | None


def read_map(reads: Reads, label: str) -> MapData:
    """One map, whole, from the mounted adapter. No state."""
    map_label: MapLabel = MapLabel(label)
    const: MapConst = reads.list_maps().get(map_label, MapConst(label))
    listing: _Listing = _list_map_entries(reads, map_label)

    try:
        blocks: Blocks = reads.read_blocks(map_label)
    except Unreadable as exc:
        return MapData(label, const, None, str(exc), listing.tabs)

    geometry: MapGeometry = MapGeometry(
        label=label, blocks=blocks.blocks, height=blocks.height, width=blocks.width,
        swatches=blocks.swatches, marks=listing.marks,
    )
    return MapData(label, const, geometry, listing.refusal, listing.tabs)


def _list_map_entries(reads: Reads, label: MapLabel) -> _Listing:
    """Every kind the tree lists, in its order. The kinds that cannot be read
    share one tab, where the first of them would have been, and then no letter is
    drawn: a grid that showed only part of a map's entries would claim the rest of
    its tiles are empty."""
    tabs: list[Tab] = []
    placed: dict[EntityKind, list[Entity]] = {}
    refusal: str | None = None
    for schema in reads.list_schemas():
        try:
            entities: list[Entity] = reads.list_entities(label, schema.kind)
        except Unreadable as exc:
            if refusal is None:
                refusal = str(exc)
                unreadable: Tab = build_unreadable_tab(refusal)
                tabs.append(unreadable)
            continue
        kind_table: KindTable = KIND_TABLES[schema.kind]
        if entities or not kind_table.hidden_when_empty:
            tab: Tab = build_tab(schema, entities, kind_table)
            tabs.append(tab)
        if schema.has_position:
            placed[schema.kind] = entities
    marks: dict[Tile, str] = {} if refusal is not None else _place_letters(placed)
    return _Listing(tabs, marks, refusal)


def _place_letters(placed: dict[EntityKind, list[Entity]]) -> dict[Tile, str]:
    """The letter on each tile: the kind that comes first is drawn over the rest."""
    return {tile: KIND_TABLES[kind].letter
            for kind in reversed(LETTER_PRECEDENCE)
            for entity in placed.get(kind, [])
            if (tile := find_tile(entity)) is not None}


def sketch(reads, action) -> MapGeometry | None:
    """A picture of what an action would put on the grid, before it exists.

    Only the new-map action has anything to show — see `Action.sketch`. The form
    calls this on every keystroke and either draws the result or prints why it
    can't, which is how a `.blk` of the wrong size stops being an arithmetic
    complaint and becomes a map of the wrong shape.

    Raises `ActionError` for a form that isn't ready yet. That is the normal state
    of a form you are typing into, not a failure.
    """
    bd = reads.sketch(action)
    if bd is None:
        return None
    return MapGeometry(
        label=bd.label, blocks=bd.blocks, height=bd.height, width=bd.width,
        swatches=bd.swatches,
        marks={},                        # nothing stands on it yet
    )
