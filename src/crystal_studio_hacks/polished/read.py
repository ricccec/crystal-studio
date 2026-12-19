"""Polished's read adapter: what the fork changed, and only that.

The catalog grammar polished kept — `map_attributes`, `connection`,
`map_const` — is read by vanilla's parsers, imported. What is parsed here is
what polished rewrote: the eight-arg `map` macro (a location sign where
vanilla's landmark prefix was, no fish group), `_BlockData` labels over
compressed `.ablk.lzp` INCBINs whose *plain* sibling holds the bytes,
`wildmon` slots that may carry a form, roof constants that moved to
`constants/tileset_constants.asm`, and a `roofs.pal` that packs morn/day,
nite and eve onto one line per group.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import crystal_studio_sdk.contract as contract
from crystal_studio_sdk.contract import UNSAID
from ..vanilla import read as vanilla_read
from ..vanilla.catalog import MapStyle, RoofColors, lines
from . import events, metrics, swatches

_MAP = re.compile(r"^\s*map\s+(\w+)\s*,\s*(.+)")
_BLOCKS_LABEL = re.compile(r"^(\w+)_BlockData:")
_INCBIN = re.compile(r'INCBIN\s+"([^"]+)"')
_DB = re.compile(r"^\s*db\s+(\S+)")
_ROOF_CONST = re.compile(r"^\s*const\s+(ROOF_\w+)")
_ROOF_GFX = re.compile(r'RoofGFX::?\s+INCBIN\s+"([^"]+)"')
_RGB = re.compile(r"^\s*RGB\s+([\d, ]+)")
_WILDMON = re.compile(r"^\s*wildmon\s+(\d+)\s*,\s*(\w+)\s*,?\s*(\w+)?")


class Reader(vanilla_read.Reader):
    """One polishedcrystal tree, answering the studio's questions in the
    seam's words: vanilla's reader over polished's own spelling of each fact.
    Like vanilla it sketches, and it keeps `measure` in a subclass the mount
    builds only when the text engine is there to measure against."""

    @property
    def engine_files(self) -> tuple[str, ...]:
        return metrics.ENGINE_FILES

    def read_map_tables(self, path: Path) -> contract.MapTables:
        return events.tables(path)

    def read_map_texts(self, path: Path) -> list[contract.TextRef]:
        return events.texts(path)

    def read_styles(self) -> Mapping[str, MapStyle]:
        return _styles(self.root)

    def read_block_files(self) -> Mapping[str, str]:
        return block_files(self.root)

    def locate_block_grid(self, rel: str) -> Path:
        """The build INCBINs `maps/X.ablk.lzp`; the tracked, editable bytes
        are the plain `maps/X.ablk` beside it, one byte per block like any
        `.blk` — that sibling is what is read."""
        return self.root / rel.removesuffix(".lzp")

    def read_wild_slots(self, rel: str) -> Mapping[str, list[contract.WildMon]]:
        return _wild_file(self.root, rel)

    def read_roof_table(self) -> tuple[list[str], list[str], list[str]]:
        names, values = _roof_table(self.root)
        return names, values, _roof_files(self.root)

    def read_roof_palettes(self) -> list[RoofColors]:
        return _roof_pal(self.root)

    def read_swatches(self, tileset: str) -> tuple[contract.Swatch, ...]:
        return swatches.for_tileset(self.root, tileset)


class MeasuringReader(Reader, vanilla_read.MeasuringReader):
    """The same reader, on a tree whose n-gram widths can be read.

    Vanilla's `MeasuringReader` with polished's `Metrics` handed in — the fork is
    the one hook, exactly as it is for the linter. The measuring itself, the
    box and the tile arithmetic are shared, because polished's map dialogue draws
    through the same fixed-width path vanilla's does. Its menu VWF is somewhere
    else entirely and no line measured here goes through it.
    """

    def load_text_metrics(self) -> metrics.Metrics:
        return metrics.load(self.root)


# --------------------------------------------------------------------------- #
# what polished rewrote, each file parsed once                                #
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class _Style:
    """The eight-arg `map` macro: a SIGN_* slot vanilla doesn't have, a bare
    landmark, and no fish group anywhere — so `fishgroup` keeps its dash and
    the row above the seam says so honestly."""
    tileset: str
    environment: str
    sign: str
    landmark: str
    music: str
    phone: str
    palette: str
    fishgroup: str = UNSAID


@lru_cache(maxsize=None)
def _styles(root: Path) -> dict[str, _Style]:
    out: dict[str, _Style] = {}
    for raw in lines(root / "data/maps/maps.asm"):
        if m := _MAP.match(raw):
            args = [a.strip() for a in m.group(2).split(";")[0].split(",")]
            if len(args) >= 7:
                out[m.group(1)] = _Style(*args[:7])
    return out


@lru_cache(maxsize=None)
def block_files(root: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    pending: list[str] = []
    for raw in lines(root / "data/maps/blocks.asm"):
        if m := _BLOCKS_LABEL.match(raw):
            pending.append(m.group(1))
        elif m := _INCBIN.search(raw):
            for label in pending:
                out[label] = m.group(1)
            pending = []
    return out


@lru_cache(maxsize=None)
def _wild_file(root: Path, rel: str) -> dict[str, list[contract.WildMon]]:
    out: dict[str, list[contract.WildMon]] = {}
    current: list[contract.WildMon] | None = None
    for raw in lines(root / rel):
        s = raw.split(";")[0]
        if "wildmons" in s and s.strip().startswith(("def_", "end_")):
            current = (out.setdefault(s.strip().split()[-1], [])
                       if s.strip().startswith("def_") else None)
        elif current is not None and (m := _WILDMON.match(s)):
            current.append(contract.WildMon(int(m.group(1)), m.group(2),
                                          m.group(3) or ""))
    return out


@lru_cache(maxsize=None)
def _roof_table(root: Path) -> tuple[list[str], list[str]]:
    """(ROOF_* names in ordinal order, MapGroupRoofs values by group). The
    constants live with the tilesets now, the table kept its file."""
    names = [m.group(1)
             for raw in lines(root / "constants/tileset_constants.asm")
             if (m := _ROOF_CONST.match(raw))]
    values: list[str] = []
    in_groups = False
    for raw in lines(root / "data/maps/roofs.asm"):
        if raw.startswith("MapGroupRoofs"):
            in_groups = True
        elif in_groups and not raw.startswith(("\t", " ", ";")) and raw.strip():
            break
        elif in_groups and (m := _DB.match(raw.split(";")[0])):
            values.append(m.group(1))
    return names, values


@lru_cache(maxsize=None)
def _roof_files(root: Path) -> list[str]:
    """Roof tile files in ROOF_* order, from `gfx/misc.asm`'s `*RoofGFX`
    INCBINs — polished compresses them, but the file it names is the file."""
    return [m.group(1) for raw in lines(root / "gfx/misc.asm")
            if (m := _ROOF_GFX.search(raw))]


@lru_cache(maxsize=None)
def _roof_pal(root: Path) -> list[RoofColors]:
    """One (morn/day ×2, nite ×2) tuple per map group. Polished writes all
    three times on one line — morn/day, nite, eve, two colors each — and the
    seam's record wants the first four."""
    out: list[RoofColors] = []
    for raw in lines(root / "gfx/tilesets/roofs.pal"):
        if m := _RGB.match(raw):
            vals = [int(v) for v in m.group(1).replace(",", " ").split()]
            if len(vals) >= 12:
                hexes: list[str] = ["#{:02x}{:02x}{:02x}".format(*(v * 255 // 31
                                                                  for v in vals[i:i + 3]))
                                    for i in (0, 3, 6, 9)]
                out.append((hexes[0], hexes[1], hexes[2], hexes[3]))
    return out
