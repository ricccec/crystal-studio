"""Vanilla's read adapter: a stock pokecrystal tree, in the seam's records.

The facts come from the catalog parsers in :mod:`.catalog`; this module
shapes them into the seam's records. Every lookup still degrades to a dash — a
tree mid-edit is a tree you especially want to look at.
"""

from __future__ import annotations

from pathlib import Path

import crystal_studio_api as contract
from crystal_studio_api import ActionError
from . import events, measures, metrics, swatches
from .catalog import (MAP_FOLDER, attrs, blk, dims, labels_by_const, roof_colors,
                      roof_table, styles, wild_file)


class Reader:
    """One pokecrystal tree, answering the studio's questions in the seam's
    words. `sketch` is present: the new-map form draws before it writes.
    `measure` is not here but in :class:`MeasuringReader`, which is what the
    mount builds when the tree's text engine is on disk to measure against."""

    def __init__(self, root: Path) -> None:
        self.root = root

    # -- the catalog --------------------------------------------------------- #
    def maps(self) -> dict[str, str]:
        """label -> const, in `attributes.asm` order — the file that says a
        map exists at all."""
        return {label: a.const for label, a in attrs(self.root).items()}

    def parses(self, const: str) -> bool:
        label = labels_by_const(self.root).get(const)
        if label is None:
            return False
        return (self.root / f"{MAP_FOLDER}/{label}.asm").exists()

    def connections(self, const: str) -> list[contract.Link]:
        """The modern `connection` macro declares only the offset and lets
        the assembler compute the rest, so the computed columns cross empty
        and the table above the seam narrows to match."""
        label = labels_by_const(self.root).get(const)
        a = attrs(self.root).get(label or "")
        return [contract.Link(direction=d, target=target, offset=offset)
                for d, target, offset in (a.connections if a else [])]

    # -- one map ------------------------------------------------------------- #
    def tables(self, label: str) -> contract.MapTables:
        return events.tables(self.root / f"{MAP_FOLDER}/{label}.asm")

    def attributes(self, label: str, const: str) -> contract.Attributes:
        d = dims(self.root).get(const)
        m = styles(self.root).get(label)
        a = attrs(self.root).get(label)
        return contract.Attributes(
            label=label, const=const,
            group=d.group if d else 0, map_id=d.map_id if d else 0,
            height=d.height if d else 0, width=d.width if d else 0,
            blk=blk(self.root).get(label, "—"),
            tileset=m.tileset if m else "—",
            permission=m.environment if m else "—",
            landmark=m.landmark if m else "—",
            music=m.music if m else "—",
            palette=m.palette if m else "—",
            fishgroup=m.fishgroup if m else "—",
            phone=m.phone if m else "0",
            border_block=a.border if a else "—")

    def geometry(self, label: str) -> contract.Blocks:
        const = attrs(self.root).get(label)
        d = dims(self.root).get(const.const) if const else None
        rel = blk(self.root).get(label)
        if d is None or rel is None:
            raise contract.Unreadable(
                f"{label} is not in constants/map_constants.asm and "
                "data/maps/blocks.asm both — it has no declared shape.")
        path = self.root / rel
        try:
            blocks = path.read_bytes()
        except FileNotFoundError as exc:
            raise contract.Unreadable(f"{path} does not exist.") from exc
        if len(blocks) != d.width * d.height:
            raise contract.Unreadable(
                f"{path} is {len(blocks)} bytes; map_const says "
                f"{d.width}×{d.height} = {d.width * d.height}.")
        m = styles(self.root).get(label)
        return contract.Blocks(
            blocks=blocks, height=d.height, width=d.width,
            swatches=swatches.for_tileset(self.root, m.tileset) if m else ())

    # -- what a form is sketching -------------------------------------------- #
    def sketch(self, action) -> contract.Blocks | None:
        """A picture of what the new-map form would put on the grid.

        The form draws the *shape* — it is neutral code and a grid file is
        bytes in any tree. This puts the tree's *colour* on it, which is the
        half only an adapter can answer.

        A tileset that is merely unfinished draws uncoloured, because a form is
        unfinished for as long as you are typing into it and the shape is the
        half that catches a wrong height. One that is finished and *wrong* is
        refused, with what is wrong about it: a map drawn in another tileset's
        colours looks perfectly fine and is perfectly wrong, so it is the one
        case where saying nothing would be worse than drawing nothing.
        """
        drawn = action.sketch(self.root)
        if drawn is None:
            return None
        try:
            colors = swatches.for_tileset(self.root, drawn.tileset) if drawn.tileset else ()
        except contract.Unreadable as exc:
            raise ActionError(str(exc)) from exc
        return contract.Blocks(blocks=drawn.blocks, height=drawn.height,
                             width=drawn.width, swatches=colors,
                             label=drawn.label)

    def wild(self, const: str) -> dict[str, dict[str, list[contract.WildMon]]]:
        """Grass splits by time of day, water doesn't — seven slots ×3 and
        three slots ×1, fixed by the engine. A map with no encounters is the
        common case, not an error."""
        found: dict[str, dict[str, list[contract.WildMon]]] = {}
        for kind, rel in (("grass", "data/wild/johto_grass.asm"),
                          ("grass", "data/wild/kanto_grass.asm"),
                          ("water", "data/wild/johto_water.asm"),
                          ("water", "data/wild/kanto_water.asm")):
            mons = wild_file(self.root, rel).get(const)
            if mons is None:
                continue
            if kind == "grass":
                found[kind] = {time: mons[i * 7:(i + 1) * 7]
                               for i, time in enumerate(("morn", "day", "nite"))}
            else:
                found[kind] = {"any": mons}
        return found

    def roof(self, const: str) -> contract.Roof | None:
        """The roof this map's group loads. Vanilla's `MapGroupRoofs` covers
        every group and its comments agree with its engine, so the pathology
        fields prism fills stay empty — absence, not luck."""
        d = dims(self.root).get(const)
        if d is None:
            return None
        names, values, files = roof_table(self.root)
        if d.group >= len(values):
            return contract.Roof(group=d.group, past_end=True,
                               entries=len(values), colors=roof_colors(self.root, d.group))
        tiles = names.index(values[d.group]) if values[d.group] in names else None
        return contract.Roof(
            group=d.group, tiles=tiles,
            tile_file=files[tiles] if tiles is not None and tiles < len(files)
            else None,
            colors=roof_colors(self.root, d.group))

    # -- the words ----------------------------------------------------------- #
    def texts(self, label: str) -> list[contract.TextRef]:
        return events.texts(self.root / f"{MAP_FOLDER}/{label}.asm")


class MeasuringReader(Reader):
    """The same reader, on a tree whose text engine can be read.

    Two classes rather than one method that sometimes refuses, because the seam
    declares `measures` as a flag and the two must not be able to disagree: a
    reader that answers `measure` on a tree it cannot measure is a crash on a
    keystroke, and a flag that is false on a reader that could is a gutter nobody
    ever sees. The mount picks one, once, from what is actually on disk.
    """

    def measure(self, text: str, box: str) -> contract.TextPreview:
        """Dialogue-in-progress against the box it lands in, in tiles.

        Fixed-width tiles, which is why this exists at all: the family dialogue
        path is `PlaceString`, one tile per glyph, so the count is exact rather
        than the pixel guess a proportional font would need. What has no answer
        here is the *pixel* width of polished's menu VWF, and nothing on the
        dialogue path asks for it.
        """
        return measures.measure_lines(self.root, metrics.load(self.root), text)
