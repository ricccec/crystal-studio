"""Deleting a row of a family map: an entry, or a warp and the doors that count it.

A warp is the one deletion whose blast radius is the repo rather than the map
file, so its dialect, :data:`WARPS`, lives here beside the actions that spend it.
Handles are resolved afresh at run time (:func:`resolve`) so a map that changed
under the table refuses with the reason.
"""

from __future__ import annotations

from pathlib import Path
from typing import cast

import crystal_studio_sdk.contract as contract
from crystal_studio_sdk.contract import ActionError, Ref, Refused, Result
from crystal_studio_sdk.record_entities import RecordAction
from pret_toolkit.asmedit import warpdel
from pret_toolkit.asmedit.warpdel import DeadDoor, WarpGrammar, WarpMacro
from .catalog import MAP_FOLDER
from .eventblock import TAIL_ANCHOR, EventBlock, UnparseableEvents, parse_map

#: How the family spells a warp reference, for :mod:`...asmedit.warpdel`. The
#: survey that produced this record is why this is a port and not a copy:
#: prism's two macros are three here, and neither tree has prism's
#: `dummy_warp`.
#:
#: * ``warp_event x, y, MAP, n`` — the coordinates turn and the seats move, which
#:   is the whole reason the grammar is data.
#: * ``warpmod n, MAP`` — the one macro the family spells exactly as prism does.
#: * ``elevfloor FLOOR, n, MAP`` — an elevator's floor list. Prism has no such
#:   macro; both family trees use it (14 rows in vanilla, 17 in polished), and
#:   missing it would have left every elevator quietly off by one.
#:
#: The dead door took the longest to find, because the family has no
#: `dummy_warp` and the obvious conclusion — that it therefore cannot spell one
#: — is wrong. Both trees ``DEF GROUP_NONE`` and ``DEF MAP_NONE`` to 0, and
#: ``map_id NONE`` emits ``db 0, 0``, so ``warp_event x, y, NONE, -1`` assembles
#: to the very five bytes prism's ``dummy_warp y, x`` does. It is the same door
#: to nowhere, spelled in the family's own declared constants rather than in a
#: macro prism invented — and, as :class:`~...asmedit.warpdel.DeadDoor` records,
#: "nowhere" is a weaker promise than either dialect's comments claim.
WARPS = WarpGrammar(
    macros=(WarpMacro("warp_event", at=3, at_map=2, door=True),
            WarpMacro("warpmod", at=0, at_map=1),
            WarpMacro("elevfloor", at=1, at_map=2)),
    dead_door=DeadDoor("warp_event", keeps=(0, 1), extra=("NONE", "-1")),
)


def resolve(block: EventBlock, label: str, ref: Ref) -> tuple[str, int]:
    """The (list, position) a handle names, freshly resolved. A named object's
    handle is its const — resolution *is* the name lookup, which is what makes
    it survive the list reordering underneath it — and a stale handle of
    either shape refuses with the reason rather than pointing at whatever is
    standing in its place now."""
    handle = ref.handle
    if isinstance(handle, str):
        index = block.index_of(handle)
        if index is None:
            raise Refused(
                f"{label} no longer declares {handle} — the map changed under "
                "the table. Select it again.")
        return "object", index
    kind, index = cast(tuple[str, int], handle)
    if block.entry_at(kind, index) is None:
        raise Refused(
            f"{label} no longer has a {ref.what} at {handle} — the map "
            "changed under the table. Select it again.")
    return kind, index


def shown_coords(args: list[str]) -> tuple[str, str]:
    """The (y, x) to *say* on the confirm screen — the macro writes (x, y),
    the turn the read adapter makes at the seam, made here for the same
    sentence. "" where the source wrote an expression."""
    x = args[0] if args and args[0].isdigit() else ""
    y = args[1] if len(args) > 1 and args[1].isdigit() else ""
    return y, x


def delete_warp(root: Path, label: str, map_const: str, index: int,
                anchor: str = TAIL_ANCHOR, grammar: WarpGrammar = WARPS,
                map_folder: str = MAP_FOLDER) -> warpdel.Deletion:
    """Take warp #(index+1) out of `label`, and fix the whole repo behind it.

    The mirror of prism's :func:`..prism.write.delete_warp` over the family's
    own parser: this half is the dialect's — find the map file, splice the entry
    out of its ``def_warp_events`` list — and :mod:`...asmedit.warpdel` does the
    half that is every tree's, from the grammar handed to it. Neither function
    is a copy of the other; the rule they share lives in one place and each
    tree's spelling of it is a record.
    """
    own_rel: str = f"{map_folder}/{label}.asm"
    path: Path = root / own_rel
    try:
        block = parse_map(path, anchor)
    except (UnparseableEvents, contract.Unreadable) as exc:
        raise warpdel.WarpDelError(
            f"{map_const}'s event block can't be read, so its warps can't be "
            f"counted: {exc}") from exc

    warps = block.lists["warp"].entries
    if not 0 <= index < len(warps):
        raise warpdel.WarpDelError(
            f"{map_const} has {len(warps)} warp{'s' if len(warps) != 1 else ''}, "
            f"so there is no warp #{index + 1} to delete")

    y, x = shown_coords(warps[index].args)
    block.remove_entry("warp", index)
    return warpdel.delete_warp(root, map_const, index, grammar,
                               own_rel=own_rel,
                               spliced=block.to_text(),
                               where=f"({y}, {x})" if y else "")


class RemoveWarp(RecordAction):
    """A warp is the one deletion whose blast radius is not one map file.

    Its destination is a *position* in the destination map's warp list, so
    every door in the repo that counted its way past this one has to be pulled
    back a step — and in this dialect three different macros do that counting.
    The preview shows every file that touches, which for a busy map is a dozen;
    that is not the preview being noisy, it is the true cost of the operation.

    Unlike prism's, this one can refuse *after* you have pointed at it: a door
    that led here has nowhere to go in a dialect with no `dummy_warp`, and the
    refusal names the doors so they can be repointed first.
    """
    name = "remove warp"
    title = "Remove a warp"

    def __init__(self, label: str, map_const: str, anchor: str,
                 grammar: WarpGrammar, map_folder: str = MAP_FOLDER,
                 **values: str) -> None:
        super().__init__(**values)
        self.label = label
        self.map = map_const
        self.anchor = anchor
        self.grammar = grammar
        self.map_folder = map_folder

    def describe(self) -> str:
        return f"remove warp #{self.integer('index') + 1} from {self.map}"

    def run(self, root: Path) -> Result:
        try:
            d = delete_warp(root, self.label, self.map, self.integer("index"),
                            self.anchor, self.grammar, self.map_folder)
        except warpdel.WarpDelError as e:
            raise ActionError(str(e)) from e
        return Result(d.summary, d.changes, d.warnings)


class Remove(RecordAction):
    """Take one entry out of a map — the family's other write today.

    `name`/`kind`+`index` say **which** entry, and the rest only says what to
    call it on the confirm screen. A named object is found by its const at
    run time, not by the position it had when you pointed at it: the name is
    the identity the dialect itself uses, so it is the identity this trusts.

    The script block the entry pointed at is left alone, and the notes say
    so: the linter doesn't check for leftover scripts, so an orphaned block is
    yours to notice.
    """
    name = "remove"
    title = "Remove an entry"

    def __init__(self, label: str, anchor: str, map_folder: str = MAP_FOLDER,
                 **values: str) -> None:
        super().__init__(**values)
        self.label = label
        self.anchor = anchor
        self.map_folder = map_folder

    def describe(self) -> str:
        what = self.text("name") or (
            f"{self.text('what')} at ({self.text('y')}, {self.text('x')})"
            if self.text("y") else f"{self.text('what')} #{self.integer('index') + 1}")
        return f"remove {what} from {self.label}"

    def run(self, root: Path) -> Result:
        path: Path = root / self.map_folder / f"{self.label}.asm"
        block: EventBlock = parse_map(path, self.anchor)
        if name := self.text("name"):
            index = block.index_of(name)
            if index is None:
                raise ActionError(
                    f"{self.label} no longer declares {name} — nothing was removed.")
            kind = "object"
        else:
            kind, index = self.text("kind"), self.integer("index")
            if block.entry_at(kind, index) is None:
                raise ActionError(
                    f"{self.label} no longer has a {self.text('what')} there — "
                    "nothing was removed.")
        entry = block.lists[kind].entries[index]
        pointer = next((a for a in entry.args if a and a[0].isupper()
                        and not a.isupper()), "")
        removed = block.remove_entry(kind, index)
        notes: list[str] = []
        if removed:
            notes.append(f"removed const {removed} with it — scripts that "
                         f"named it no longer assemble until they let go")
        if pointer:
            notes.append(f"{pointer} and its text stay in the file — "
                         "the linter doesn't check for leftover scripts, so "
                         "an orphan is yours to notice")
        return Result(self.describe(), [block.to_edit(root, self.describe())], notes)
