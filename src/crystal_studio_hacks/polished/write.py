"""Polished's write-side forks of the family's writer: the larger warp grammar,
its constant sets, and the resize dialect its read adapter's block index feeds.
"""

from __future__ import annotations

import crystal_studio_api as contract
from pret_toolkit.shared.constants import ConstSet
from pret_toolkit.asmedit.warpdel import BlindTable, WarpGrammar, WarpMacro
from ..vanilla.resize import FamilyResize
from ..vanilla.removal import WARPS
from ..vanilla.write import CHOICES
from . import newmap
from . import read as polished_read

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


def polished_resize() -> FamilyResize:
    """Polished's fork of the resize answers: the head anchor, and the block
    index its own read adapter keeps."""
    return FamilyResize("_MapScriptHeader", polished_read.block_files)
