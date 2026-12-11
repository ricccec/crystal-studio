"""The family's write adapter: what `hacks.mount` hands `Session` as
``Hack.writes`` for a vanilla or polished tree.

The parsing and splicing this stands on lives next door in :mod:`.eventblock`,
and the split is the same one prism makes between `eventheader` and `write`: a
file that knows the shape of a ``def_*`` list, and an adapter that knows what
the studio is allowed to ask of it. What is left here is the seam's own
vocabulary — the record the mount declares (:data:`CHOICES`) and the :class:`Writer` that answers the protocol in
`hacks/mount.py`'s docstring. The deletions it hands back live in :mod:`.removal`.
"""

from __future__ import annotations

from pathlib import Path

import crystal_studio_api as contract
from crystal_studio_api import Ref, Refused
from pret_toolkit.shared.constants import ConstSet, read_set
from pret_toolkit.asmedit import trainerroster
from pret_toolkit.asmedit.warpdel import WarpGrammar
from . import newmap
from .eventblock import parse_map
from .removal import WARPS, Remove, RemoveWarp, resolve, shown_coords

#: What a family form may offer, by the field vocabulary `crystal_studio_api/choices.py`
#: names. The keys are field *kinds*, not answers: naming one here says this
#: dialect can enumerate that sort of thing, and a kind absent from this map
#: answers `[]`, which the form renders as a plain text box.
#:
#: Both trees keep all six in the same six files — the survey checked rather
#: than assumed, since `elevfloor` was once exactly this question answered
#: wrong. The event flags are the one set that is a *suggestion* rather than a
#: bound: see `pokeprism_devtools/prism/edits/offers.py` on why holding you to the list would mean the
#: only NPCs you could gate are the gated ones.
CHOICES = {
    contract.SPRITES: ConstSet("constants/sprite_constants.asm", "SPRITE_"),
    contract.MOVEMENTS: ConstSet("constants/map_object_constants.asm",
                                "SPRITEMOVEDATA_"),
    #: `PAL_NPC_*`, and the prefix is the whole finding. Prism's objects wear
    #: `PAL_OW_RED`; both family trees define a `PAL_OW_*` set *and never put
    #: one on an object_event* — all 1,466 vanilla and 2,161 polished object
    #: lines name a `PAL_NPC_*`. Offering the `PAL_OW_` set would have been a
    #: palette field that suggested only constants the maps never use.
    contract.PALETTES: ConstSet("constants/sprite_data_constants.asm", "PAL_NPC_"),
    contract.ITEMS: ConstSet("constants/item_constants.asm"),
    contract.FLAGS: ConstSet("constants/event_flags.asm", "EVENT_"),
    #: The family's signpost kinds. Prism calls these `SIGNPOST_*` and the
    #: studio's field is still named `facings` after them; the family says
    #: `BGEVENT_*` and neither tree has ever heard of the other's spelling.
    contract.FACINGS: ConstSet("constants/script_constants.asm", "BGEVENT_"),
    #: The map header's own vocabulary — tileset, landmark, music, palette,
    #: fishing group — lives next door in `.newmap`, which is the thing that
    #: asks for it.
    **newmap.HEADER_SETS,
}

# --------------------------------------------------------------------------- #
# the write adapter                                                           #
# --------------------------------------------------------------------------- #

class Writer:
    """The family's write adapter — what `hacks.mount` hands `Session` as
    ``Hack.writes`` for a vanilla or polished tree. Polished mounts this very
    class with its head anchor, the same way its read adapter imports
    vanilla's parsers: the fork relation is real, so the code states it.

    **Deletion is the write that crosses today**, now including warps. Removing
    an entry is the operation the seam's whole identity story was built for — a
    handle resolved by handing it back, the const list kept in step — and for
    everything but a warp its blast radius is a single file. A warp's is the
    repo, and it crosses through :data:`WARPS`: the rule and the scan live in
    `asmedit/warpdel`, this dialect's spelling of them is a record, and the one
    thing the dialect cannot do (spell a door to nowhere) is a refusal that
    names the doors rather than a silence.

    **Editing crosses for all four lists, adding for every tab.** An editor
    rewrites one line in place, which moves nothing and renumbers nothing, so it
    is safe wherever the line already parses. An adder appends a line, and the
    ones that also write the script block it points at — the item ball, fruit
    tree and hidden item on vanilla, and the trainer on both trees — mint the
    block, the names and the flag that go with it. See `.actions` for the slot
    orders, which fork between the two trees in four columns and swap the
    movement radius between two of them, and `.trainer` for the block that forks
    too.

    What is left is a declared hole rather than a capability the session could
    misread: of the three app-level forms `form()` answers only `resize` — new
    map is unwritten and rewording is the text project — and `follows` and
    `sprite_hint` are argued absences, not stubs. The protocol is
    `hacks/mount.py`'s docstring.
    """

    def __init__(self, root: Path, anchor: str = "_MapEvents",
                 grammar: WarpGrammar = WARPS,
                 set_of: dict[str, ConstSet] | None = None,
                 forms: tuple[dict, dict] | None = None,
                 resize=None, adds=None) -> None:
        self.root = root
        self.anchor = anchor
        #: The fifth fork: how this tree answers a resize. Declared and not
        #: derived from the anchor, because the anchor says where a map file
        #: opens and says nothing about how its blocks are indexed — and the
        #: two trees spell that label differently. See `.resize`.
        self._resize = resize
        #: The sixth fork: how this tree adds a map. Separate from `_resize`
        #: even though both are "how this tree handles a map's shape", because
        #: they diverge on the question that matters — a resized map keeps the
        #: section it is already in, and a new one has to be put somewhere.
        self._newmap = adds
        #: The fourth fork the mount declares: which dialect's actions these
        #: are, already stamped with its anchor and its `object_event` slot
        #: order. Resolved lazily rather than defaulted in the signature so
        #: that mounting a tree does not build both dialects' form tables to
        #: use one of them.
        self._forms = forms
        #: Which warp macros this tree writes — the family's, or polished's
        #: larger set. Declared by the mount beside the anchor, for the same
        #: reason: both are forks the code states rather than sniffs.
        self.grammar = grammar
        #: Where this tree keeps each constant set a form may offer. The third
        #: fork the mount declares, and the third one a survey found rather
        #: than a rule predicted.
        self.set_of = CHOICES if set_of is None else set_of

    # -- what a form may offer ----------------------------------------------- #
    @property
    def _actions(self) -> tuple[dict, dict]:
        from . import actions as fa
        if self._forms is None:
            self._forms = (fa.VANILLA_ADDERS, fa.VANILLA_EDITORS)
        return self._forms

    def adders(self, kind: str) -> tuple:
        """What the tab-foot "Add new…" row opens.

        All four lists are here, plus the block-writing adders: the item ball,
        fruit tree and hidden item on vanilla alone, and the trainer on both
        trees — the first adder that writes a block which itself forks between
        the dialects. Which of those `self._actions` holds is the fork the mount
        stamped; this method only looks the tab's word up in it.
        """
        return self._actions[0].get(kind, ())

    def form(self, name: str):
        """All three cross now, and `reword` is the one that is shared whole.

        The plan had resize standing on `newmap`, and the survey said it does
        not: a resized map keeps whatever section it was already in, so resize
        never asks the placement question that makes `newmap` hard. They are
        two capabilities and the cheap one arrived first.

        `reword` takes no dialect argument at all — the two trees write the same
        text macros into the same box, and the only thing that forked (how wide
        a glyph draws) is not something a splice has to know. So both mount the
        same class, which is what `.text`'s one parse buys.

        Each dialect is the one the mount declared, defaulting to vanilla's,
        and each is resolved lazily for the reason `_forms` gives below.
        """
        if name == "reword":
            from .text import EditText
            return EditText
        if name == "resize":
            from .resize import VANILLA, resize_for
            return resize_for(self._resize or VANILLA, "Family")
        if name == "newmap":
            from ..mapadd import newmap_for
            d = self._newmap or newmap.VANILLA
            return newmap_for(d, "Family", d.header_fields, d.asks)
        return None

    def choices(self, kind: str, map_consts: tuple[str, ...],
                values: dict[str, str] | None = None) -> list[str]:
        """The constants a family field of this kind will accept.

        An unknown kind is `[]` — free text, not an error — and that is the
        honest answer for most of the vocabulary here rather than a stub. The
        trainer classes and their parties are rostered from
        `constants/trainer_constants.asm` (`CLASSES`, `PARTIES`), the file both
        dialects declare them in — `PARTIES` depends on the class already
        chosen, the one kind here whose answers narrow as another field is
        filled. What stays unrostered are the TMs, pasted together by `add_tm`
        at assembly time and appearing nowhere in the source (`TMHMS`), the same
        trap prism's `edits/offers.py` documents. The map-header enums
        (`TILESETS`, `LANDMARKS`, `MUSIC`, `TIMES`, `FISHGROUPS`, `SIGNS`) are
        read now, because the new-map form asks — and the landmarks are a fork
        rather than a shared entry: vanilla writes `LANDMARK_OLIVINE_CITY`,
        polished writes `OLIVINE_CITY`, and the prefix that filters one file
        empties the other.

        The two section kinds are the odd ones out and answer through the
        placement record rather than a `ConstSet`: their answers are not
        constants in a file but `SECTION` names. An empty list from them means
        *this tree mints* rather than "nothing found" — a case the form never
        reaches, since it drops the field for a minted blob, but answering it
        the same way here keeps the two statements of it from disagreeing.
        """
        if kind == contract.MAPS:
            return list(map_consts)
        if kind == contract.CLASSES:
            return trainerroster.classes(self.root)
        if kind == contract.PARTIES:
            cls = (values or {}).get("cls", "").strip()
            return trainerroster.parties(self.root, cls) if cls else []
        if (offered := newmap.offers(
                self.root, self._newmap or newmap.VANILLA, kind)) is not None:
            return offered
        if (cs := self.set_of.get(kind)) is None:
            return []
        return list(read_set(self.root, cs))

    def follows(self, action, changed: str,
                values: dict[str, str]) -> dict[str, str]:
        """Nothing follows from anything here, and that is a measurement.

        Prism's one rule fills the sprite and palette a trainer class usually
        wears, and it does that by *counting* every trainer in the repo — see
        `pokeprism_devtools/prism/battles/trainerstats.py`, which exists because no rule was ever
        going to produce `SPRITE_BUENA` for a `SKIER`. The family's forms have
        no class field to hang that off, so there is nothing to suggest, and an
        invented suggestion would be worse than an empty one.
        """
        return {}

    def sprite_hint(self, map_const: str, sprite: str) -> str:
        """No hint, honestly.

        Prism answers this with two facts, and the family can supply neither.
        *Who wears this sprite* is counted off prism's trainer tables. *Whether
        they can walk here* is `maplint`'s VRAM-table measurement, and the
        linter is written against prism — `Hack.ctx` is None for these trees,
        which is the same absence the Diagnostics pane already renders. A hint
        assembled from half the facts would read as authoritative, so the field
        gets no hint line at all rather than a misleading one.
        """
        return ""

    def warm(self) -> None:
        """Read the constant sets off the UI thread, so the first form to open
        does not pay for 2,254 event flags while you look at an empty box."""
        for cs in self.set_of.values():
            read_set(self.root, cs)

    def forget(self) -> None:
        """Something was written: a new flag is a new name the next form must
        offer. `read_set` is an `lru_cache` on a module function, so
        `shared/caches.py` finds it too — this is belt and braces, and the belt
        is the one that gets tested."""
        read_set.cache_clear()

    def editor(self, label: str, const: str, ref: Ref,
               said: list[object]) -> tuple[type, dict[str, str], dict[str, str]]:
        """The form `e` would open on this row, filled in with what is there.

        The map row opens the header form (`.mapedit`), which crosses the same
        way prism's does — the dialect's own `map` arguments plus the border
        block, split across `maps.asm` and `attributes.asm`. Every other row is
        keyed by the **list** the entry lives in rather than by `ref.what`: the
        six tables above the seam are a reading of the block each entry points at
        — an `object_event` is an NPC or a fruit tree depending on a macro in
        another block entirely — but what an editor rewrites is a line, and a
        line belongs to exactly one of four lists. So resolving the handle *is*
        choosing the form, and the row's kind never comes into it.

        `said` goes unused: rewording is the text project, and a family text
        block is not a field on any of these forms.
        """
        if ref.what == "map":
            from . import mapedit
            d = self._newmap or newmap.VANILLA
            try:
                return (mapedit.editmap_for(d, self.set_of, "Family"),
                        mapedit.values(self.root, label, d), {})
            except mapedit.EditError as exc:
                raise Refused(str(exc)) from exc
        if ref.what == "connection":
            raise Refused(
                "editing a connection in place means rewriting the neighbour's "
                "side too — not wired up. Delete it (`d`) and connect it again.")

        from . import actions as fa
        block = parse_map(self.root / f"maps/{label}.asm", self.anchor)
        kind, index = resolve(block, label, ref)
        action = self._actions[1][kind]
        return action, fa.prefill(block, kind, index, action.shape), {}

    # -- what a selected row can do ------------------------------------------- #
    def deletion(self, label: str, const: str, ref: Ref):
        """The action `d` would run on this row — or the reason there isn't one."""
        from crystal_studio_api import Refused
        if ref.what == "map":
            raise Refused("deleting a whole map is not something this does.")
        if ref.what == "connection":
            from .mapactions import FamilyDisconnect
            return FamilyDisconnect(const, direction=ref.key)

        block = parse_map(self.root / f"maps/{label}.asm", self.anchor)
        kind, index = resolve(block, label, ref)
        if ref.what == "warp":
            return RemoveWarp(label, const, self.anchor, self.grammar,
                              index=str(index))

        entry = block.lists[kind].entries[index]
        y, x = shown_coords(entry.args)
        return Remove(label, self.anchor,
                      what=ref.what, kind=kind, index=str(index),
                      name=ref.handle if isinstance(ref.handle, str) else "",
                      y=y, x=x)
