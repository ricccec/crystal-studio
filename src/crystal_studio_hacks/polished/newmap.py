"""How polished adds a map, as answers to what `vanilla/newmap.py` asks.

Polished differs from vanilla in the new-map form in four ways: its `map` macro
takes a location sign and no fishing group, its environment list names an
`ISOLATED` slot where vanilla's is unused, its landmarks carry no prefix, and
it mints one block section per map where vanilla joins one of three.
"""

from __future__ import annotations

from pathlib import Path

import crystal_studio_sdk.contract as contract
from crystal_studio_sdk.record_entities import RecordField
from pret_toolkit.shared.constants import ConstSet
from pret_toolkit.asmedit.placement import MINT, Placement
from ..vanilla.newmap import BLOCKS, HEADER_SETS, FamilyNewMap

POLISHED_ENVIRONMENTS: tuple[str, ...] = (
    "TOWN", "ROUTE", "INDOOR", "CAVE", "ISOLATED", "GATE", "DUNGEON")

POLISHED_FIELDS: tuple[RecordField, ...] = (
    RecordField("tileset", "Tileset", choices=contract.TILESETS),
    RecordField("environment", "Environment", options=POLISHED_ENVIRONMENTS,
                default="INDOOR"),
    RecordField("sign", "Location sign", choices=contract.SIGNS,
                default="SIGN_BUILDING",
                help="the plaque that slides in when you walk on — vanilla has none"),
    RecordField("landmark", "Landmark", choices=contract.LANDMARKS,
                help="no LANDMARK_ prefix in this tree — just OLIVINE_CITY"),
    RecordField("music", "Music", choices=contract.MUSIC),
    RecordField("phone", "Phone service", options=("0", "1"), default="0"),
    RecordField("palette", "Palette", choices=contract.TIMES, default="PALETTE_AUTO"),
)

#: Unprefixed landmarks, and a location sign vanilla's `map` macro does not take
#: at all.
POLISHED_HEADER_SETS: dict[str, ConstSet] = {
    **HEADER_SETS,
    contract.LANDMARKS: ConstSet("constants/landmark_constants.asm"),
    contract.SIGNS: ConstSet("constants/map_data_constants.asm", "SIGN_"),
}

_POLISHED_TEMPLATE = """\
{label}_MapScriptHeader:
\tdef_scene_scripts

\tdef_callbacks

\tdef_warp_events

\tdef_coord_events

\tdef_bg_events

\tdef_object_events
"""


class PolishedNewMap(FamilyNewMap):
    """Polished's spellings of the family's new-map hooks."""

    @property
    def header_fields(self) -> tuple[RecordField, ...]:
        return POLISHED_FIELDS

    @property
    def block_label_suffix(self) -> str:
        return "_BlockData"

    @property
    def grid_extension(self) -> str:
        return ".ablk"

    @property
    def incbin_suffix(self) -> str:
        return ".lzp"

    @property
    def asks(self) -> tuple[str, ...]:
        return ("script",)

    def template(self, label: str) -> str:
        return _POLISHED_TEMPLATE.format(label=label)

    def place_blocks(self, root: Path, pins: dict[str, int]) -> Placement:
        """`<Label>_BlockData` is not a convention invented here but the label the
        read adapter already looks the blocks up by, so the section and the label
        are one name, written once. Measured: 432 of the tree's 436 blockdata
        sections are spelled exactly like a block label. The four that are not are
        shared grids named for a *kind* of room rather than a map
        (`KantoHouse1_BlockData`, `Special Map Blockdata`) — which a new map is
        not, and which is why minting is safe to do by rule."""
        return Placement(blob="blocks", kind=MINT, path=BLOCKS,
                         convention="{label}_BlockData")


POLISHED: FamilyNewMap = PolishedNewMap()
