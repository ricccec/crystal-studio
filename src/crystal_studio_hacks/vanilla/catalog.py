"""The catalog files of a family tree, each parsed on first use and kept.

The catalog lives in three files and each fact is read from the one that
owns it: `data/maps/attributes.asm` names the maps (label <-> const, border,
connections), `constants/map_constants.asm` sizes and groups them, and
`data/maps/maps.asm` styles them (tileset, environment, landmark, music,
palette, fish group). `data/maps/blocks.asm` says where each shape's bytes
are. None of the five is optional in a checkout that builds, but every
lookup here still degrades to a dash — a tree mid-edit is a tree you
especially want to look at.

Everything file-shaped is parsed on first use and kept through `lru_cache`;
`shared.caches.clear` finds these caches by walking the imported modules, so
they are dropped without this module knowing when a file changes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Protocol

import crystal_studio_sdk.contract as contract

#: The folder a map's `.asm` and `.blk` live in, under the tree's root.
MAP_FOLDER = "maps"

#: Morning/day and night colours of a roof, two of each.
RoofColors = tuple[str, str, str, str]

_ATTR = re.compile(r"^\s*map_attributes\s+(\w+)\s*,\s*(\w+)\s*,\s*(\$\w+|\d+)")
_CONN = re.compile(r"^\s*connection\s+(\w+)\s*,\s*(\w+)\s*,\s*(\w+)\s*,\s*(-?\d+)")
#: Vanilla names its groups, polished's `newgroup` is bare — both count.
_GROUP = re.compile(r"^\s*newgroup\b")
_MAP_CONST = re.compile(r"^\s*map_const\s+(\w+)\s*,\s*(\d+)\s*,\s*(\d+)")
_MAP = re.compile(r"^\s*map\s+(\w+)\s*,\s*(.+)")
_BLOCKS_LABEL = re.compile(r"^(\w+)_Blocks:")
_INCBIN = re.compile(r'INCBIN\s+"([^"]+)"')
_DB = re.compile(r"^\s*db\s+(\S+)")
_ROOF_CONST = re.compile(r"^\s*const\s+(ROOF_\w+)")
_RGB = re.compile(r"^\s*RGB\s+([\d, ]+)")
_WILDMON = re.compile(r"^\s*db\s+(\d+)\s*,\s*(\w+)")


@dataclass(frozen=True)
class Attr:
    const: str
    border: str
    connections: tuple[tuple[str, str, int], ...]   # direction, target, offset


@dataclass(frozen=True)
class Dims:
    group: int
    map_id: int
    width: int
    height: int


@dataclass(frozen=True)
class _Style:
    tileset: str
    environment: str
    landmark: str
    music: str
    phone: str
    palette: str
    fishgroup: str


class MapStyle(Protocol):
    """What a map's line in `maps.asm` says, as the reader's `attributes` asks it."""

    @property
    def tileset(self) -> str: ...
    @property
    def environment(self) -> str: ...
    @property
    def landmark(self) -> str: ...
    @property
    def music(self) -> str: ...
    @property
    def phone(self) -> str: ...
    @property
    def palette(self) -> str: ...
    @property
    def fishgroup(self) -> str: ...


@lru_cache(maxsize=None)
def attrs(root: Path) -> dict[str, Attr]:
    out: dict[str, Attr] = {}
    label, const, border = "", "", ""
    conns: list[tuple[str, str, int]] = []

    def flush() -> None:
        if label:
            out[label] = Attr(const, border, tuple(conns))

    for raw in lines(root / "data/maps/attributes.asm"):
        if m := _ATTR.match(raw):
            flush()
            label, const, border = m.group(1), m.group(2), m.group(3)
            conns = []
        elif m := _CONN.match(raw):
            conns.append((m.group(1), m.group(3), int(m.group(4))))
    flush()
    return out


@lru_cache(maxsize=None)
def labels_by_const(root: Path) -> dict[str, str]:
    return {a.const: label for label, a in attrs(root).items()}


@lru_cache(maxsize=None)
def dims(root: Path) -> dict[str, Dims]:
    out: dict[str, Dims] = {}
    group = map_id = 0
    for raw in lines(root / "constants/map_constants.asm"):
        if _GROUP.match(raw):
            group += 1
            map_id = 0
        elif m := _MAP_CONST.match(raw):
            map_id += 1
            out[m.group(1)] = Dims(group, map_id,
                                    int(m.group(2)), int(m.group(3)))
    return out


@lru_cache(maxsize=None)
def styles(root: Path) -> dict[str, _Style]:
    out: dict[str, _Style] = {}
    for raw in lines(root / "data/maps/maps.asm"):
        if m := _MAP.match(raw):
            args = [a.strip() for a in m.group(2).split(";")[0].split(",")]
            if len(args) >= 7:
                out[m.group(1)] = _Style(*args[:7])
    return out


@lru_cache(maxsize=None)
def blk(root: Path) -> dict[str, str]:
    """label -> the .blk path its `INCBIN` names. Several labels may stack on
    one INCBIN — maps that share a shape — so pending labels drain together."""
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
def wild_file(root: Path, rel: str) -> dict[str, list[contract.WildMon]]:
    """Every map's slots in one wild file, in written order. The rates line
    also matches `db N, M` shapes, so it is skipped by its `percent` word."""
    out: dict[str, list[contract.WildMon]] = {}
    current: list[contract.WildMon] | None = None
    for raw in lines(root / rel):
        s = raw.split(";")[0]
        if "wildmons" in s:
            if s.strip().startswith("def_"):
                current = out.setdefault(s.strip().split()[-1], [])
            else:
                current = None
        elif current is not None and "percent" not in s:
            if m := _WILDMON.match(s):
                current.append(contract.WildMon(int(m.group(1)), m.group(2)))
    return out


@lru_cache(maxsize=None)
def roof_table(root: Path) -> tuple[list[str], list[str], list[str]]:
    """(ROOF_* names in ordinal order, MapGroupRoofs values by group,
    roof tile files in ordinal order)."""
    names: list[str] = []
    values: list[str] = []
    files: list[str] = []
    in_groups = False
    for raw in lines(root / "data/maps/roofs.asm"):
        if m := _ROOF_CONST.match(raw):
            names.append(m.group(1))
        elif raw.startswith("MapGroupRoofs"):
            in_groups = True
        elif raw.startswith("Roofs"):
            in_groups = False
        elif in_groups and (m := _DB.match(raw.split(";")[0])):
            values.append(m.group(1))
        elif not in_groups and (m := _INCBIN.search(raw)):
            files.append(m.group(1))
    return names, values, files


@lru_cache(maxsize=None)
def roof_palettes(root: Path) -> list[RoofColors]:
    """One (morn/day ×2, nite ×2) tuple per map group, in file order —
    `roofs.pal` is indexed by *group*, unlike the tiles."""
    colors: list[str] = []
    for raw in lines(root / "gfx/tilesets/roofs.pal"):
        if m := _RGB.match(raw):
            vals = [int(v) for v in m.group(1).replace(",", " ").split()]
            colors += ["#{:02x}{:02x}{:02x}".format(*(v * 255 // 31 for v in vals[i:i + 3]))
                       for i in (0, 3) if len(vals) >= i + 3]
    return [(colors[i], colors[i + 1], colors[i + 2], colors[i + 3])
            for i in range(0, len(colors) - 3, 4)]


def lines(path: Path) -> list[str]:
    try:
        return path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
