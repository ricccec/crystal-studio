"""Polished's forms: its object shape, its layout, and the adders and editors
the family's `fork` stamps with them.

Polished's item ball and hidden item bake the item into the line, so they are
this tree's alone (see :mod:`.items`), the mirror of vanilla's block writers.
"""

from __future__ import annotations

from pret_toolkit.asmedit import regions
from ..vanilla.actions import fork
from ..vanilla.entry import Entry as _Entry
from ..vanilla.shapes import ObjectShape
from ..vanilla.trainer import GenericTrainer
from .events import HEAD_ANCHOR
from .items import AddPolishedHiddenitem, AddPolishedItemball

#: polished's twelve: the two hour bytes collapsed into one time-of-day arg,
#: the palette moved up past it, and the radius pair swapped. Four differences
#: in eight columns, none of them announced anywhere but the macro body.
POLISHED_OBJECT: ObjectShape = ObjectShape(
    slots=("x", "y", "sprite", "movement", "radius_y", "radius_x", "time",
           "palette", "type", "sight", "script", "flag"),
    defaults={"radius_x": "0", "radius_y": "0", "time": "-1",
              "sprite": "SPRITE_GRAMPS",
              "movement": "SPRITEMOVEDATA_STANDING_DOWN",
              "palette": "PAL_NPC_RED", "type": "OBJECTTYPE_SCRIPT",
              "sight": "0", "flag": "-1"},
)

#: Polished puts the event header first and its texts last: 461/461 of its maps do,
#: where 331/331 vanilla maps put their texts before the event header.
POLISHED_LAYOUT: regions.Layout = regions.Layout(
    (regions.EVENTS, regions.SCRIPTS, regions.TEXTS))

#: And polished's, the mirror image: the same two objects on screen — a ball on
#: the floor and a hidden item — but baked into the line itself, so each is one
#: `object_event` or `bg_event` with no block. Declared here rather than
#: branched on for the same reason vanilla's `VANILLA_ONLY` is: what a tree does *not*
#: point a line at is as much a dialect fact as what it does. See
#: :mod:`.items`.
POLISHED_ONLY: dict[str, tuple[type[_Entry], ...]] = {
    "object": (AddPolishedItemball, AddPolishedHiddenitem),
}

POLISHED_EXTRA: dict[str, tuple[type[_Entry], ...]] = {
    **POLISHED_ONLY, "trainer": (GenericTrainer,)}

POLISHED_ADDERS, POLISHED_EDITORS = fork(HEAD_ANCHOR, POLISHED_OBJECT,
                                         "Polished", layout=POLISHED_LAYOUT,
                                         extra=POLISHED_EXTRA)
