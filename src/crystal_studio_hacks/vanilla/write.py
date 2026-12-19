"""The family's write adapter: what `hacks.mount` hands `Session` as
``Hack.writes`` for a vanilla or polished tree.

The parsing and splicing live in :mod:`.eventblock`, the split prism makes
between `eventheader` and `write`: a file that knows the shape of a ``def_*``
list, and an adapter that knows what the studio may ask of it. Here are the
vocabulary (:data:`CHOICES`) and the :class:`Writer` that answers the protocol
in `hacks/mount.py`'s docstring; the deletions live in :mod:`.removal`.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

import crystal_studio_sdk.contract as contract
from crystal_studio_sdk.contract import Ref, Refused
from pret_toolkit.shared.constants import ConstSet, read_set
from pret_toolkit.asmedit import regions, trainerroster
from pret_toolkit.asmedit.warpdel import WarpGrammar
from . import newmap
from .catalog import MAP_FOLDER
from .entry import Entry
from .eventblock import TAIL_ANCHOR, EventBlock, parse_map
from .removal import WARPS, Remove, RemoveWarp, resolve, shown_coords
from .shapes import VANILLA_LAYOUT, VANILLA_OBJECT, ObjectShape

if TYPE_CHECKING:
    from .resize import FamilyResize

_Adders = dict[str, tuple[type[Entry], ...]]
_Editors = dict[str, type[Entry]]

#: What a family form may offer, by the field vocabulary `crystal_studio_sdk/contract/choices.py`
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

class Writer:
    """The family's write adapter — what `hacks.mount` hands `Session` as
    ``Hack.writes`` for a vanilla or polished tree. A derived tree subclasses
    this and answers the forks below; every method here calls them, so an
    override reaches every write.

    **Deletion crosses, warps included.** For everything but a warp its blast
    radius is a single file. A warp's is the repo, and it crosses through
    :attr:`warp_grammar`: the rule and the scan live in `asmedit/warpdel`, this
    dialect's spelling of them is a record, and the one thing the dialect cannot
    do (spell a door to nowhere) is a refusal that names the doors.

    **Editing crosses for all four lists, adding for every tab.** An editor
    rewrites one line in place. An adder appends a line, and the ones that also
    write the script block it points at (the item ball, fruit tree and hidden
    item on vanilla, the trainer on both) mint the block, names and flag that go
    with it. See `.actions` and `.trainer`.

    `follows` and `sprite_hint` are argued absences, not stubs. The protocol is
    `hacks/mount.py`'s docstring.
    """

    def __init__(self, root: Path) -> None:
        self.root = root
        self._forms: tuple[_Adders, _Editors] | None = None

    # -- the forks a derived tree answers ------------------------------------ #
    @property
    def map_folder(self) -> str:
        return MAP_FOLDER

    def locate_map_file(self, label: str) -> Path:
        return Path(self.map_folder) / f"{label}.asm"

    @property
    def event_anchor(self) -> str:
        return TAIL_ANCHOR

    @property
    def warp_grammar(self) -> WarpGrammar:
        return WARPS

    @property
    def choice_sets(self) -> dict[str, ConstSet]:
        return CHOICES

    @property
    def object_shape(self) -> ObjectShape:
        return VANILLA_OBJECT

    @property
    def block_layout(self) -> regions.Layout:
        return VANILLA_LAYOUT

    @property
    def extra_adders(self) -> _Adders:
        from .actions import VANILLA_EXTRA
        return VANILLA_EXTRA

    @property
    def resize_dialect(self) -> FamilyResize:
        from .resize import FamilyResize, follow_writer
        return follow_writer(FamilyResize, self.map_folder, self.event_anchor)

    @property
    def newmap_dialect(self) -> newmap.FamilyNewMap:
        return newmap.VANILLA

    def build_action_forms(self) -> tuple[_Adders, _Editors]:
        """This tree's adders and editors, stamped with what the forks above say."""
        from .actions import fork
        return fork(self.event_anchor, self.object_shape, "Family",
                    layout=self.block_layout, map_folder=self.map_folder,
                    extra=self.extra_adders)

    # -- what a form may offer ----------------------------------------------- #
    @property
    def _stamped_forms(self) -> tuple[_Adders, _Editors]:
        """Built on first use, not at mount."""
        if self._forms is None:
            self._forms = self.build_action_forms()
        return self._forms

    def adders(self, kind: str) -> tuple:
        """What the tab-foot "Add new…" row opens.

        All four lists are here, plus the block-writing adders: the item ball,
        fruit tree and hidden item on vanilla alone, and the trainer on both
        trees — the first adder that writes a block which itself forks between
        the dialects. Which of those the stamped forms hold is the fork this
        tree declared; this method only looks the tab's word up in it.
        """
        return self._stamped_forms[0].get(kind, ())

    def form(self, name: str) -> Any:
        """The three app-level forms, each over the dialect this tree's forks
        declare. `reword` takes no dialect: both trees write the same text
        macros into the same box."""
        if name == "reword":
            from .text import EditText
            return type("FamilyEditText", (EditText,),
                        {"map_folder": self.map_folder, "__doc__": EditText.__doc__})
        if name == "resize":
            from .resize import resize_for
            return resize_for(self.resize_dialect, "Family")
        if name == "newmap":
            from ..mapadd import newmap_for
            d = self.newmap_dialect
            return newmap_for(d, "Family", d.header_fields, d.asks)
        return None

    def choices(self, kind: str, map_consts: tuple[str, ...],
                values: dict[str, str] | None = None) -> list[str]:
        """The constants a family field of this kind will accept.

        An unknown kind is `[]` — free text, not an error. The trainer classes
        and their parties are rostered from `constants/trainer_constants.asm`
        (`PARTIES` narrows as the class is filled); the TMs are not, since
        `add_tm` pastes them together at assembly time and they appear nowhere in
        the source (`TMHMS`), the trap prism's `edits/offers.py` documents. The
        map-header enums are read because the new-map form asks, and the
        landmarks are a fork: vanilla writes `LANDMARK_OLIVINE_CITY`, polished
        `OLIVINE_CITY`, and the prefix that filters one file empties the other.

        The two section kinds answer through the placement record rather than a
        `ConstSet`: their answers are `SECTION` names, and an empty list means
        *this tree mints*, not "nothing found".
        """
        if kind == contract.MAPS:
            return list(map_consts)
        if kind == contract.CLASSES:
            return trainerroster.classes(self.root)
        if kind == contract.PARTIES:
            cls = (values or {}).get("cls", "").strip()
            return trainerroster.parties(self.root, cls) if cls else []
        if (offered := newmap.offers(
                self.root, self.newmap_dialect, kind)) is not None:
            return offered
        if (cs := self.choice_sets.get(kind)) is None:
            return []
        return list(read_set(self.root, cs))

    def follows(self, action, changed: str,
                values: dict[str, str]) -> dict[str, str]:
        """Nothing follows from anything here, and that is a measurement.

        Prism's one rule fills the sprite and palette a trainer class usually
        wears, by *counting* every trainer in the repo — see
        `pokeprism_devtools/prism/battles/trainerstats.py`. The family's forms
        have no class field to hang that off, and an invented suggestion would
        be worse than an empty one.
        """
        return {}

    def sprite_hint(self, map_const: str, sprite: str) -> str:
        """No hint, honestly.

        Prism answers this with two facts, and the family can supply neither.
        *Who wears this sprite* is counted off prism's trainer tables. *Whether
        they can walk here* is `maplint`'s VRAM-table measurement, written
        against prism. A hint from half the facts would read as authoritative,
        so the field gets no hint line at all.
        """
        return ""

    def warm(self) -> None:
        """Read the constant sets off the UI thread, so the first form to open
        does not pay for 2,254 event flags."""
        for cs in self.choice_sets.values():
            read_set(self.root, cs)

    def forget(self) -> None:
        """Something was written: a new flag is a new name the next form must
        offer. `shared/caches.py` clears this cache too; this is belt and braces."""
        read_set.cache_clear()

    def editor(self, label: str, const: str, ref: Ref,
               said: list[object]) -> tuple[type, dict[str, str], dict[str, str]]:
        """The form `e` would open on this row, filled in with what is there.

        The map row opens the header form (`.mapedit`): the dialect's own `map`
        arguments plus the border block, split across `maps.asm` and
        `attributes.asm`. Every other row is keyed by the **list** the entry
        lives in rather than by `ref.what`: an `object_event` is an NPC or a
        fruit tree depending on a block elsewhere, but an editor rewrites a line,
        and a line belongs to exactly one of four lists.

        `said` goes unused: a family text block is not a field on any of these
        forms.
        """
        if ref.what == "map":
            from . import mapedit
            d = self.newmap_dialect
            try:
                return (mapedit.editmap_for(d, self.choice_sets, "Family"),
                        mapedit.values(self.root, label, d), {})
            except mapedit.EditError as exc:
                raise Refused(str(exc)) from exc
        if ref.what == "connection":
            raise Refused(
                "editing a connection in place means rewriting the neighbour's "
                "side too — not wired up. Delete it (`d`) and connect it again.")

        from . import actions as fa
        block: EventBlock = parse_map(self.root / self.locate_map_file(label),
                                      self.event_anchor)
        kind, index = resolve(block, label, ref)
        action = self._stamped_forms[1][kind]
        return action, fa.prefill(block, kind, index, action.shape), {}

    # -- what a selected row can do ------------------------------------------- #
    def deletion(self, label: str, const: str, ref: Ref) -> Any:
        """The action `d` would run on this row — or the reason there isn't one."""
        from crystal_studio_sdk.contract import Refused
        if ref.what == "map":
            raise Refused("deleting a whole map is not something this does.")
        if ref.what == "connection":
            from .mapactions import FamilyDisconnect
            return FamilyDisconnect(const, direction=ref.key)

        block: EventBlock = parse_map(self.root / self.locate_map_file(label),
                                      self.event_anchor)
        kind, index = resolve(block, label, ref)
        if ref.what == "warp":
            return RemoveWarp(label, const, self.event_anchor, self.warp_grammar,
                              self.map_folder, index=str(index))

        entry = block.lists[kind].entries[index]
        y, x = shown_coords(entry.args)
        return Remove(label, self.event_anchor, self.map_folder,
                      what=ref.what, kind=kind, index=str(index),
                      name=ref.handle if isinstance(ref.handle, str) else "",
                      y=y, x=x)
