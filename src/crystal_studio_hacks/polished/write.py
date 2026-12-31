"""Polished's write adapter: the family's writer, answering each fork with
polished's side: the head anchor, the larger warp grammar, its constant sets,
its object shape and layout, its item adders, and the resize and new-map
dialects its read adapter's block index feeds.
"""

from __future__ import annotations

from pathlib import Path

import crystal_studio_sdk.contract as contract
from crystal_studio_sdk.contract import MapLabel, TextRef
from pret_toolkit.shared.constants import ConstSet
from pret_toolkit.asmedit.warpdel import BlindTable, WarpGrammar, WarpMacro
from pret_toolkit.asmedit import regions
from ..vanilla import write as vanilla_write
from ..vanilla.entry import Entry
from ..vanilla.newmap import FamilyNewMap
from ..vanilla.resize import FamilyResize, follow_writer
from ..vanilla.removal import WARPS
from ..vanilla.shapes import ObjectShape
from ..vanilla.write import CHOICES
from . import newmap
from . import read as polished_read
from .actions import POLISHED_EXTRA, POLISHED_LAYOUT, POLISHED_OBJECT
from .events import HEAD_ANCHOR, texts

#: Polished's, which forks the macro set as it forks everything else: it adds
#: `digmod` (Dig's exit, two uses), and it keeps hidden-grotto return warps in
#: `data/` as bare numbers whose map is named nowhere on the line — a table this
#: scan cannot see and will not guess at, so it is declared and warned about.
POLISHED_WARPS: WarpGrammar = WarpGrammar(
    macros=WARPS.macros + (WarpMacro("digmod", at=0, at_map=1),),
    dead_door=WARPS.dead_door,
    blind=(BlindTable(
        "data/events/hidden_grottoes/grottoes.asm",
        "each row's warp belongs to the map its HIDDENGROTTO_* constant is "
        "named after, and a naming convention is not a reference"),),
)

#: Polished's, forking in exactly one entry — and that entry is why `ConstSet`
#: carries a `macro` field at all. Vanilla writes `const PAL_NPC_RED`; polished
#: writes `ow_npc_pal_const RED`, one macro that defines both the `PAL_OW_` and
#: the `PAL_NPC_` name and lets rgbasm paste the prefix on, so neither appears
#: in the source. Reading polished with vanilla's record does not fail loudly —
#: it returns **one** palette, `PAL_NPC_DEFAULT`, the only member written out
#: longhand. A near-empty list is indistinguishable from "this field is free
#: text", so the palette box would have quietly stopped suggesting anything on
#: exactly one tree out of three. Measured, not assumed.
POLISHED_CHOICES = {
    **CHOICES,
    contract.PALETTES: ConstSet("constants/sprite_data_constants.asm", "PAL_NPC_",
                               macro="ow_npc_pal_const"),
    **newmap.POLISHED_HEADER_SETS,
}


class PolishedResize(FamilyResize):
    """Polished's resize answers: the head anchor and the block index its own
    read adapter keeps."""

    @property
    def event_anchor(self) -> str:
        return HEAD_ANCHOR

    def index_block_files(self, root: Path) -> dict[str, str]:
        return polished_read.block_files(root)


class Writer(vanilla_write.Writer):
    """The family's writer, with each fork answered by polished's side."""

    @property
    def event_anchor(self) -> str:
        return HEAD_ANCHOR

    @property
    def warp_grammar(self) -> WarpGrammar:
        return POLISHED_WARPS

    @property
    def choice_sets(self) -> dict[str, ConstSet]:
        return POLISHED_CHOICES

    @property
    def object_shape(self) -> ObjectShape:
        return POLISHED_OBJECT

    @property
    def block_layout(self) -> regions.Layout:
        return POLISHED_LAYOUT

    @property
    def extra_adders(self) -> dict[str, tuple[type[Entry], ...]]:
        return POLISHED_EXTRA

    @property
    def resize_dialect(self) -> FamilyResize:
        return follow_writer(PolishedResize, self.map_folder, self.event_anchor)

    @property
    def newmap_dialect(self) -> FamilyNewMap:
        return newmap.POLISHED

    def list_texts(self, label: MapLabel) -> list[TextRef]:
        path: Path = self.root / self.locate_map_file(label)
        return texts(path)
