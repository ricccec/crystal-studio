#!/usr/bin/env python3
"""What the vanilla and polished writers answer by intent, against their named methods.

Each pinned tree, mounted through the real mount by adapter name, is asked twice for the
same change: by `open_form`, `submit` and `compute_edits`, and by the writer's `editor`,
`deletion`, `adders` or `form` and the action's `run`. The two must open on the same values
and give the same edits, or refuse with the same sentence. Nothing is written.

Every row of every map is edited, deleted and reworded, in worker processes. Computing a
warp's deletion reads every map file, so only a sample of warps has its edits computed; every
other warp is compared up to the sentence that describes the deletion.

A test marked `expected_failure` must fail on its own assertion, and one that passes while
still marked fails the file. A tree that is missing, refused or not built fails every test
that asks it.

    PYTHONDONTWRITEBYTECODE=1 python tests/test_open_form.py
    PYTHONDONTWRITEBYTECODE=1 python tests/test_open_form.py --runxfail
"""

from __future__ import annotations

import multiprocessing
import os
import sys
import tempfile
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from pret_toolkit.shared import paths  # noqa: E402
import crystal_studio_sdk.contract as contract  # noqa: E402
from crystal_studio_sdk.contract import (ActionError, AddEntity, DeleteEntity,  # noqa: E402
                                         EditEntity, EntityKind, FieldType, MapLabel,
                                         Ref, Refused, ResizeMap, Unreadable, conformance)
from crystal_studio_sdk.contract import mount as hackmount  # noqa: E402
from crystal_studio_sdk.record_entities import RecordAction, RecordField  # noqa: E402

TestFn = Callable[[], None]
#: A form's field names, each with its box and the line under it.
ShownFields = list[tuple[str, str, str]]
#: The word the adders are asked for, and what is typed over the defaults.
AddCase = tuple[str, dict[str, str]]
_EXPECTED_FAILURES: dict[str, str] = {}

#: Adapter name -> the folder of the checkout it reads.
TREES: dict[str, str] = {"vanilla": "pokecrystal", "polished": "polishedcrystal"}

#: Each kind the object form offers, with the item its box starts with.
OBJECT_KINDS: dict[str, dict[str, str]] = {
    "vanilla": {"itemball": "POTION", "fruittree": "BERRY", "hiddenitem": "POTION"},
    "polished": {"itemball": "POTION", "hiddenitem": "POTION"},
}

#: The kinds whose rows can be edited or deleted.
ROW_KINDS = ("npc", "trainer", "prop", "warp", "sign", "trigger", "connection", "map")
#: Kinds whose deletion reads the whole tree, and how many of each have edits computed.
SLOW_DELETIONS = ("warp",)
DELETIONS_COMPUTED = 16
WORKERS = min(8, os.cpu_count() or 1)
#: What a method may raise to say no.
REFUSALS = (Refused, ActionError, Unreadable)

#: The map every single add and resize is asked on.
TOWN: MapLabel = MapLabel("NewBarkTown")
_AT: dict[str, str] = {"y": "8", "x": "8"}
#: Each kind that is added once.
ADDS: dict[EntityKind, AddCase] = {
    EntityKind.NPC: ("NPC", {**_AT, "script": "NewBarkTownSign"}),
    EntityKind.TRAINER: ("trainer", {**_AT, "cls": "YOUNGSTER", "party": "JOEY1",
                                     "seen": "You there!", "defeated": "Oh no.",
                                     "after": "Good game."}),
    EntityKind.WARP: ("warp", {**_AT, "to_map": "ROUTE_29"}),
    EntityKind.SIGN: ("signpost", {**_AT, "points_at": "NewBarkTownSign"}),
    EntityKind.TRIGGER: ("trigger", {**_AT, "script": "NewBarkTownSign"}),
    EntityKind.CONNECTION: ("connection", {"b": "ROUTE_29", "direction": "north",
                                           "offset": "2"}),
}
NEW_MAP_HEADER: dict[str, dict[str, str]] = {
    "vanilla": dict(tileset="TILESET_HOUSE", environment="INDOOR",
                    landmark="LANDMARK_OLIVINE_CITY", music="MUSIC_VIOLET_CITY",
                    phone="FALSE", palette="PALETTE_DAY", fishgroup="FISHGROUP_SHORE"),
    "polished": dict(tileset="TILESET_JOHTO_HOUSE", environment="INDOOR",
                     sign="SIGN_BUILDING", landmark="OLIVINE_CITY",
                     music="MUSIC_VIOLET_CITY", phone="0", palette="PALETTE_DAY"),
}


class TreeUnavailable(Exception):
    """A tree that is missing, refused or not built. Not an assertion, so a marked test
    on such a tree still fails the file."""


def expected_failure(reason: str) -> Callable[[TestFn], TestFn]:
    def register(fn: TestFn) -> TestFn:
        _EXPECTED_FAILURES[fn.__name__] = reason
        return fn
    return register


def need(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def need_equal(actual: object, expected: object, what: str) -> None:
    need(actual == expected, f"{what} is {actual!r}, not {expected!r}")


# --------------------------------------------------------------------------- the trees

@dataclass(frozen=True)
class Tree:
    name: str
    root: Path
    files: contract.ReadOnlyTree
    hack: contract.Hack
    maps: dict[MapLabel, str]

    @property
    def reads(self) -> Any:
        return self.hack.reads

    @property
    def writes(self) -> Any:
        return self.hack.writes

    @property
    def consts(self) -> tuple[str, ...]:
        """Every map id, in label order."""
        return tuple(const for _, const in sorted(self.maps.items()))


@lru_cache(maxsize=None)
def open_tree(name: str) -> Tree:
    folder: str = TREES[name]
    root: Path = paths.find_checkout(folder)
    if not root.exists():
        raise TreeUnavailable(f"{root} is missing: {paths.explain_missing_checkout(folder)}")
    claim: hackmount.Claimant | hackmount.NearMiss = hackmount.ask_adapter(root, name)
    if isinstance(claim, hackmount.NearMiss):
        raise TreeUnavailable(f"{root} is refused by {name}: {claim.reason}")
    copy: contract.LoadedTree = contract.LoadedTree(root)
    files: contract.ReadOnlyTree = contract.ReadOnlyTree(copy)
    hack: contract.Hack | hackmount.NearMiss = claim.build_hack(files)
    if not isinstance(hack, contract.Hack):
        raise TreeUnavailable(f"{root} is not built by {name}: {hack.reason}")
    return Tree(name, root, files, hack, dict(hack.reads.list_maps()))


def open_tree_for_intents(name: str) -> Tree:
    """The tree, asserted to have a writer that answers by intent."""
    tree: Tree = open_tree(name)
    need(hasattr(tree.writes, "open_form"),
         f"the {name} writer's open_form is not built yet")
    return tree


# --------------------------------------------------------------------------- the two paths

@dataclass(frozen=True)
class Outcome:
    """What a step came to: an answer, or the refusal or error it raised."""
    answer: object = None
    raised: str = ""
    #: The error's type, when what was raised is not a refusal.
    crash: str = ""


def read_error(error: Exception) -> Outcome:
    name: str = type(error).__name__
    crash: str = "" if isinstance(error, REFUSALS) else name
    return Outcome(raised=f"{name}: {error}", crash=crash)


def settle(ask: Callable[[], object]) -> Outcome:
    try:
        return Outcome(answer=ask())
    except Exception as error:
        return read_error(error)


def read_result(result: Any) -> tuple[str, list[Any], list[str]]:
    return result.summary, result.edits, result.notes


def show_form_fields(form: Any, values: dict[str, str]) -> ShownFields:
    return [(str(f.name), f.box, f.note) for f in form.list_fields(values)]


def show_record_fields(tree: Tree, action: Any, const: str, values: dict[str, str],
                       boxes: dict[str, str]) -> ShownFields:
    """The same three facts, from the action class and the writer's own methods."""
    records: tuple[Any, ...] = action.fields_for(values)
    classed: bool = any(r.name == "cls" for r in records)
    shown: ShownFields = []
    for record in records:
        sprite: str = values.get("sprite", "").strip()
        noted: bool = record.name == "sprite" and classed and bool(sprite)
        note: str = tree.writes.sprite_hint(const, sprite) if noted else ""
        box: str = boxes.get(record.name) or record.box
        shown.append((record.name, box, note))
    return shown


@dataclass(frozen=True)
class Opened:
    """A form as it opens, and the change its submitted values make."""
    opening: Outcome
    describe: Callable[[dict[str, str]], str]
    compute: Callable[[dict[str, str]], object]


def open_by_method(tree: Tree, const: str, action: Any, values: dict[str, str],
                   boxes: dict[str, str], target: Ref | None) -> Opened:
    def build(submitted: dict[str, str]) -> Any:
        built: Any = action(const, **submitted)
        built.target = target
        return built

    shown: ShownFields = show_record_fields(tree, action, const, values, boxes)
    opening: Outcome = Outcome((action.title, action.sketches, values, shown))
    return Opened(opening, lambda v: build(v).describe(),
                  lambda v: read_result(build(v).run(tree.root)))


def open_by_intent(tree: Tree, intent: contract.Intent) -> Opened:
    form: Any = tree.writes.open_form(intent)
    values: dict[str, str] = dict(form.initial_values)
    opening: Outcome = Outcome((form.title, form.sketches, values,
                                show_form_fields(form, values)))
    return Opened(opening, lambda v: form.submit(v).describe_change(),
                  lambda v: read_result(form.submit(v).compute_edits(tree.files)))


def open_or_refuse(open_one: Callable[[], Opened]) -> Opened:
    try:
        return open_one()
    except Exception as error:
        refused: Outcome = read_error(error)
        return Opened(refused, lambda _: "", lambda _: None)


# --------------------------------------------------------------------------- the rows

@dataclass(frozen=True)
class Row:
    """One row of one map, and what is asked of it."""
    label: MapLabel
    kind: str
    ref: Ref
    #: Its edits are computed, not only its opening and description.
    computed: bool = True


@dataclass(frozen=True)
class Verdict:
    kind: str
    #: "edited" when the old path gave edits, else "quiet" or "refused".
    old: str
    difference: str = ""


#: One map's rows, and whether any kind of them could not be read.
ListedMap = tuple[list[Row], bool]


def list_map_rows(name: str, label: MapLabel) -> ListedMap:
    """One map's rows of every kind, and whether any kind could not be read."""
    reads: Any = open_tree(name).reads
    rows: list[Row] = []
    unreadable: bool = False
    for kind in (*ROW_KINDS, "text"):
        entity_kind: EntityKind = EntityKind(kind)
        try:
            entities: list[contract.Entity] = reads.list_entities(label, entity_kind)
        except (Unreadable, FileNotFoundError):
            unreadable = True
            continue
        rows += [Row(label, kind, entity.ref) for entity in entities]
    return rows, unreadable


@lru_cache(maxsize=None)
def list_rows(name: str) -> tuple[Row, ...]:
    tree: Tree = open_tree(name)
    with multiprocessing.get_context("fork").Pool(WORKERS) as pool:
        listed: list[ListedMap] = pool.starmap(
            list_map_rows, [(name, label) for label in tree.maps], chunksize=8)
    unreadable: list[str] = [str(label) for label, (_, failed) in zip(tree.maps, listed)
                             if failed]
    need(not unreadable, f"{name} has maps that cannot be read: {unreadable}")
    return tuple(row for rows, _ in listed for row in rows)


@lru_cache(maxsize=None)
def read_texts(name: str, label: MapLabel) -> list[contract.TextRef]:
    """One map's text blocks by the reader, parsed once however many rows ask."""
    return open_tree(name).reads.texts(label)


def perturb(values: dict[str, str]) -> dict[str, str]:
    """The values with something changed, so that submitting them writes."""
    changed: dict[str, str] = dict(values)
    if changed.get("y", "").isdigit():
        changed["y"] = str(int(changed["y"]) + 1)
    for prose in ("text", "seen", "defeated", "after"):
        if prose in changed:
            changed[prose] += "\nAnd more."
    if "border_block" in changed:
        changed["border_block"] = "$99"
    return changed


def judge(row: Row, old: Opened, new: Opened) -> Verdict:
    where: str = f"{row.label} {row.kind} {row.ref.handle!r}{row.ref.key}"
    if new.opening != old.opening:
        return Verdict(row.kind, "quiet",
                       f"{where} opens as {new.opening}, not {old.opening}")
    if old.opening.crash:
        return Verdict(row.kind, "quiet", f"{where} crashes on both paths: "
                                          f"{old.opening.raised}")
    if old.opening.raised:
        return Verdict(row.kind, "refused")
    opened: Any = old.opening.answer
    submitted: dict[str, str] = perturb(opened[2])
    steps: list[Callable[[Opened], object]] = [lambda o: o.describe(submitted)]
    if row.computed:
        steps.append(lambda o: o.compute(submitted))
    before: Outcome = Outcome()
    for step in steps:
        before = settle(lambda: step(old))
        after: Outcome = settle(lambda: step(new))
        if after != before:
            return Verdict(row.kind, "quiet", f"{where} gives {after}, not {before}")
        if before.crash:
            return Verdict(row.kind, "quiet",
                           f"{where} crashes on both paths: {before.raised}")
    if before.raised:
        return Verdict(row.kind, "refused")
    answer: Any = before.answer
    return Verdict(row.kind, "edited" if row.computed and answer[1] else "quiet")


def judge_edit(name: str, row: Row) -> Verdict:
    tree: Tree = open_tree(name)
    const: str = tree.maps[row.label]

    def by_method() -> Opened:
        said: list[contract.TextRef] = ([] if row.ref.what == "map"
                                        else read_texts(name, row.label))
        action, values, boxes = tree.writes.editor(row.label, const, row.ref, said)
        return open_by_method(tree, const, action, values, boxes, row.ref)

    old: Opened = open_or_refuse(by_method)
    intent: EditEntity = EditEntity(row.label, row.ref)
    new: Opened = open_or_refuse(lambda: open_by_intent(tree, intent))
    return judge(row, old, new)


def judge_reword(name: str, row: Row) -> Verdict:
    tree: Tree = open_tree(name)
    const: str = tree.maps[row.label]

    def by_method() -> Opened:
        block: contract.TextRef = next(
            b for b in read_texts(name, row.label)
            if (b.owner, b.label, b.lineno) == row.ref.handle)
        values: dict[str, str] = {"label": block.label, "owner": block.owner,
                                  "at": str(block.lineno), "text": block.prose}
        action: Any = tree.writes.form("reword")
        return open_by_method(tree, const, action, values, {"text": block.box}, None)

    old: Opened = open_or_refuse(by_method)
    intent: EditEntity = EditEntity(row.label, row.ref)
    new: Opened = open_or_refuse(lambda: open_by_intent(tree, intent))
    return judge(row, old, new)


def judge_deletion(name: str, row: Row) -> Verdict:
    tree: Tree = open_tree(name)
    const: str = tree.maps[row.label]

    def by_method() -> Opened:
        action: Any = tree.writes.deletion(row.label, const, row.ref)
        nothing: dict[str, str] = {}
        unfilled: ShownFields = []
        opening: Outcome = Outcome((action.title, False, nothing, unfilled))
        return Opened(opening, lambda _: action.describe(),
                      lambda _: read_result(action.run(tree.root)))

    old: Opened = open_or_refuse(by_method)
    intent: DeleteEntity = DeleteEntity(row.label, row.ref)
    new: Opened = open_or_refuse(lambda: open_by_intent(tree, intent))
    return judge(row, old, new)


def sample_slow_deletions(rows: list[Row]) -> list[Row]:
    """The rows, with only an evenly spread sample of the slow ones to be computed."""
    computed: set[Row] = set()
    for kind in SLOW_DELETIONS:
        slow: list[Row] = [row for row in rows if row.kind == kind]
        step: int = max(1, len(slow) // DELETIONS_COMPUTED)
        computed.update(slow[::step][:DELETIONS_COMPUTED])
    return [row if row.kind not in SLOW_DELETIONS or row in computed
            else Row(row.label, row.kind, row.ref, computed=False) for row in rows]


def need_same_answers(name: str, judge_row: Callable[[str, Row], Verdict],
                      rows: list[Row], edited_kinds: tuple[str, ...]) -> None:
    with multiprocessing.get_context("fork").Pool(WORKERS) as pool:
        verdicts: list[Verdict] = pool.starmap(
            judge_row, [(name, row) for row in rows], chunksize=16)
    differences: list[str] = [v.difference for v in verdicts if v.difference]
    need(not differences, f"{name}: {len(differences)} of {len(rows)} rows differ: "
                          f"{' | '.join(differences[:2])[:900]}")
    edited: Counter[str] = Counter(v.kind for v in verdicts if v.old == "edited")
    silent: list[str] = [kind for kind in edited_kinds if not edited[kind]]
    need(not silent, f"{name}: no {silent} row gave an edit, so nothing was compared")


# --------------------------------------------------------------------------- every row

@expected_failure("the write protocol asks for a form by intent")
def test_the_contract_s_writes_asks_for_a_form_by_intent() -> None:
    asked: list[str] = conformance.protocol_methods(contract.Writes)
    need("open_form" in asked, f"Writes asks {asked}, with no open_form")


@expected_failure("an edit by intent opens and writes as the editor does, on every row")
def test_editing_every_row_gives_what_the_editor_gives() -> None:
    for name in TREES:
        open_tree_for_intents(name)
        rows: list[Row] = [r for r in list_rows(name) if r.kind in ROW_KINDS]
        need_same_answers(name, judge_edit, rows,
                          ("npc", "trainer", "prop", "warp", "sign", "trigger", "map"))


@expected_failure("a deletion by intent refuses and writes as the deletion "
                  "does, on every row")
def test_deleting_every_row_gives_what_the_deletion_gives() -> None:
    for name in TREES:
        open_tree_for_intents(name)
        rows: list[Row] = [r for r in list_rows(name) if r.kind in ROW_KINDS]
        sampled: list[Row] = sample_slow_deletions(rows)
        need_same_answers(name, judge_deletion, sampled,
                          ("npc", "trainer", "prop", "warp", "sign", "trigger",
                           "connection"))


@expected_failure("a text edited by intent is reworded as the reword form does it")
def test_rewording_every_text_gives_what_the_reword_form_gives() -> None:
    for name in TREES:
        open_tree_for_intents(name)
        rows: list[Row] = [r for r in list_rows(name) if r.kind == "text"]
        need_same_answers(name, judge_reword, rows, ("text",))


# --------------------------------------------------------------------------- one of each

def fill_values(action: Any, typed: dict[str, str]) -> dict[str, str]:
    """A form's values: each shown field's default, with `typed` over them."""
    defaults: dict[str, str] = {r.name: r.default for r in action.fields_for(typed)}
    return {**defaults, **typed}


def need_same_change(tree: Tree, form: Any, action: Any, const: str,
                     values: dict[str, str], extra: dict[str, str], what: str) -> None:
    """The submitted form computes what the action class computes from `values`."""
    old: Outcome = settle(lambda: read_result(action(const, **values).run(tree.root)))
    need(not old.raised and bool(old.answer[1]),  # type: ignore[index]
         f"{what}: the action itself gives no edit: {old}")
    new: Outcome = settle(lambda: read_result(
        form.submit({**values, **extra}).compute_edits(tree.files)))
    need(new == old, f"{what} gives {str(new)[:400]}, not {str(old)[:400]}")


def need_same_choices(tree: Tree, form: Any, action: Any, values: dict[str, str],
                      extra: dict[str, str], what: str) -> None:
    """Each field the action class has offers its options, or the writer's choices."""
    for record in action.fields_for(values):
        offered: list[str] = list(record.options)
        if not offered and record.choices:
            offered = tree.writes.choices(record.choices, tree.consts, values)
        found: list[str] = form.list_choices(record.name, "", {**values, **extra})
        need(found == offered, f"{what}: the choices of {record.name} differ: "
                               f"{found[:4]} of {len(found)}, not {offered[:4]} of "
                               f"{len(offered)}")


def need_same_form(tree: Tree, form: Any, action: Any, values: dict[str, str],
                   what: str) -> None:
    """The form shows the action class's own fields, and offers their choices."""
    shown: ShownFields = show_form_fields(form, values)
    declared: ShownFields = show_record_fields(tree, action, tree.maps[TOWN], values, {})
    need_equal(shown, declared, f"{what}: the fields shown")
    need_same_choices(tree, form, action, values, {}, what)


@expected_failure("an add by intent offers and writes what the kind's adder does")
def test_adding_each_kind_gives_what_its_adder_gives() -> None:
    for name in TREES:
        tree: Tree = open_tree_for_intents(name)
        const: str = tree.maps[TOWN]
        for kind, (word, typed) in ADDS.items():
            (action,) = tree.writes.adders(word)
            intent: AddEntity = AddEntity(TOWN, kind)
            form: Any = tree.writes.open_form(intent)
            what: str = f"{name}: adding a {word}"
            need_equal((form.title, form.sketches), (action.title, action.sketches),
                       f"{what}'s title and whether it sketches")
            values: dict[str, str] = fill_values(action, typed)
            need_same_change(tree, form, action, const, values, {}, what)
            need_same_form(tree, form, action, values, what)


def build_new_map_values(tree: Tree, scratch: Path) -> dict[str, str]:
    blk: Path = scratch / "MtEmberSmallRoom.blk"
    blk.write_bytes(bytes(4 * 5))
    script: list[str] = tree.writes.choices(contract.SCRIPT_SECTIONS, ())
    blocks: list[str] = tree.writes.choices(contract.BLOCK_SECTIONS, ())
    return {"label": "MtEmberSmallRoom", "const": "MT_EMBER_SMALL_ROOM", "group": "1",
            "height": "4", "width": "5", "blk": str(blk), "border_block": "$5",
            "script_section": script[0] if script else "",
            "blocks_section": blocks[0] if blocks else "",
            **NEW_MAP_HEADER[tree.name]}


@expected_failure("a map added by intent writes what the new map form writes")
def test_adding_a_map_gives_what_the_new_map_form_gives() -> None:
    for name in TREES:
        tree: Tree = open_tree_for_intents(name)
        action: Any = tree.writes.form("newmap")
        intent: AddEntity = AddEntity(TOWN, EntityKind.MAP)
        form: Any = tree.writes.open_form(intent)
        need_equal((form.title, form.sketches), (action.title, action.sketches),
                   f"{name}: the new map form's title and whether it sketches")
        with tempfile.TemporaryDirectory() as scratch:
            folder: Path = Path(scratch)
            values: dict[str, str] = build_new_map_values(tree, folder)
            need_same_change(tree, form, action, tree.maps[TOWN], values, {},
                             f"{name}: adding a map")
            need_same_form(tree, form, action, values, f"{name}: adding a map")


@expected_failure("a resize by intent writes what the resize form writes")
def test_resizing_a_map_gives_what_the_resize_form_gives() -> None:
    for name in TREES:
        tree: Tree = open_tree_for_intents(name)
        action: Any = tree.writes.form("resize")
        intent: ResizeMap = ResizeMap(TOWN)
        form: Any = tree.writes.open_form(intent)
        need_equal(form.title, action.title, f"{name}: the resize form's title")
        values: dict[str, str] = {"edge": "right", "mode": "grow", "blocks": "1",
                                  "fill": ""}
        need_same_change(tree, form, action, tree.maps[TOWN], values, {},
                         f"{name}: resizing")
        need_same_form(tree, form, action, values, f"{name}: resizing")


# --------------------------------------------------------------------------- objects

def open_object_form(tree: Tree) -> Any:
    intent: AddEntity = AddEntity(TOWN, EntityKind.PROP)
    try:
        return tree.writes.open_form(intent)
    except (Refused, NotImplementedError) as error:
        raise AssertionError(f"{tree.name}: no object form: {error!r}") from error


def find_object_adder(tree: Tree, kind: str) -> Any:
    return next(a for a in tree.writes.adders("object") if a.name == kind)


def show_fields(fields: tuple[contract.Field, ...]) -> list[tuple[object, ...]]:
    return [(str(f.name), f.label, f.type, f.default, f.help, f.box, f.note)
            for f in fields]


def build_single_kind_fields(tree: Tree, kind: str) -> list[tuple[object, ...]]:
    """What one adder's own fields show as."""
    action: Any = find_object_adder(tree, kind)
    types: dict[str, FieldType] = {"y": FieldType.INT, "x": FieldType.INT,
                                   "quantity": FieldType.INT, "item": FieldType.CHOICE,
                                   "flag": FieldType.CHOICE}
    return [(r.name, r.label, types[r.name], r.default, r.help, r.box, "")
            for r in action.fields_for({})]


@expected_failure("the several object adders are one form")
def test_adding_an_object_opens_one_form_titled_add_an_object() -> None:
    for name in TREES:
        tree: Tree = open_tree_for_intents(name)
        form: Any = open_object_form(tree)
        need_equal((form.title, form.sketches), ("Add an object", False),
                   f"{name}: the title and whether it sketches")


@expected_failure("the object form opens on a Kind box of the adders' names")
def test_the_object_form_opens_on_a_kind_box_holding_every_adder() -> None:
    for name, kinds in OBJECT_KINDS.items():
        tree: Tree = open_tree_for_intents(name)
        form: Any = open_object_form(tree)
        first: contract.Field = form.list_fields({})[0]
        need_equal((str(first.name), first.label, first.type, first.default),
                   ("kind", "Kind", FieldType.CHOICE, next(iter(kinds))),
                   f"{name}: the first field")
        offered: list[str] = form.list_choices("kind", "", {})
        need_equal(offered, list(kinds), f"{name}: the kinds offered")


@expected_failure("the Kind box decides the other fields and their choices")
def test_the_object_form_shows_the_chosen_kind_s_fields() -> None:
    for name, kinds in OBJECT_KINDS.items():
        tree: Tree = open_tree_for_intents(name)
        form: Any = open_object_form(tree)
        for kind in kinds:
            shown: list[tuple[object, ...]] = show_fields(
                form.list_fields({"kind": kind}))
            need_equal([f[0] for f in shown[:1]], ["kind"], f"{name}: the first field")
            expected: list[tuple[object, ...]] = build_single_kind_fields(tree, kind)
            need_equal(shown[1:], expected,
                       f"{name}: the fields after Kind for {kind}")
            action: Any = find_object_adder(tree, kind)
            need_same_choices(tree, form, action, {}, {"kind": kind}, f"{name}: {kind}")


@expected_failure("the object form adds the chosen kind")
def test_the_object_form_submits_the_chosen_kind() -> None:
    for name, kinds in OBJECT_KINDS.items():
        tree: Tree = open_tree_for_intents(name)
        form: Any = open_object_form(tree)
        for kind, item in kinds.items():
            action: Any = find_object_adder(tree, kind)
            values: dict[str, str] = fill_values(action, {**_AT, "item": item})
            need_same_change(tree, form, action, tree.maps[TOWN], values,
                             {"kind": kind}, f"{name}: adding an object of kind {kind}")


@expected_failure("a half-typed kind shows the first kind's fields")
def test_a_kind_that_is_not_one_shows_the_first_kind_s_fields() -> None:
    for name, kinds in OBJECT_KINDS.items():
        tree: Tree = open_tree_for_intents(name)
        form: Any = open_object_form(tree)
        first: list[tuple[object, ...]] = build_single_kind_fields(tree, next(iter(kinds)))
        for typed in ("", "fruit", "boulder"):
            shown: list[tuple[object, ...]] = show_fields(
                form.list_fields({"kind": typed}))
            need_equal(shown[1:], first, f"{name}: the fields after Kind for {typed!r}")


@expected_failure("a half-typed kind is refused on submit")
def test_submitting_a_kind_that_is_not_one_is_refused() -> None:
    for name, kinds in OBJECT_KINDS.items():
        tree: Tree = open_tree_for_intents(name)
        form: Any = open_object_form(tree)
        action: Any = find_object_adder(tree, next(iter(kinds)))
        values: dict[str, str] = fill_values(action, {**_AT})
        for typed in ("", "itemb", "boulder"):
            try:
                submitted: Any = form.submit({**values, "kind": typed})
            except ActionError:
                continue
            raise AssertionError(f"{name}: the kind {typed!r} submitted "
                                 f"{submitted.describe_change()!r}")


@expected_failure("a change of kind suggests that kind's item")
def test_a_change_of_kind_suggests_the_item_of_the_new_kind() -> None:
    for name, kinds in OBJECT_KINDS.items():
        tree: Tree = open_tree_for_intents(name)
        form: Any = open_object_form(tree)
        for kind, item in kinds.items():
            suggested: dict[str, str] = form.suggest_values("kind", {"kind": kind})
            need_equal(dict(suggested), {"item": item},
                       f"{name}: what {kind} suggests")


# --------------------------------------------------------------------------- derived

class PlainAdder(RecordAction):
    name = "plain"
    title = "Add a plain thing"
    FIELDS = (RecordField("item", "Item", choices=contract.ITEMS, default="POTION"),)


class FlaggedAdder(RecordAction):
    name = "flagged"
    title = "Add a flagged thing"
    FIELDS = (RecordField("item", "Item", choices=contract.FLAGS, default="BERRY"),)


def open_derived_object_form(tree: Tree) -> Any:
    """The object form of a writer derived from the tree's, whose two object adders
    offer different choices and whose `follows` names what it was asked."""
    def adders(self: object, kind: str) -> tuple[type[RecordAction], ...]:
        return (PlainAdder, FlaggedAdder) if kind == "object" else ()

    def follows(self: object, action: type[RecordAction], changed: str,
                values: dict[str, str]) -> dict[str, str]:
        return {"flag": f"{action.name} after {changed}={values[changed]}"}

    base: type[Any] = cast("type[Any]", type(tree.writes))
    derived: Any = type("DerivedWriter", (base,),
                        {"adders": adders, "follows": follows})
    writer: Any = derived(tree.root)
    intent: AddEntity = AddEntity(TOWN, EntityKind.PROP)
    return writer.open_form(intent)


@expected_failure("a field of the object form offers the chosen kind's choices")
def test_the_object_form_offers_the_choices_of_the_chosen_kind() -> None:
    for name in TREES:
        tree: Tree = open_tree_for_intents(name)
        form: Any = open_derived_object_form(tree)
        for action in (PlainAdder, FlaggedAdder):
            need_same_choices(tree, form, action, {}, {"kind": action.name},
                              f"{name}: {action.name}")


@expected_failure("a change of another field suggests what the chosen kind follows")
def test_a_change_of_another_field_suggests_what_the_chosen_kind_follows() -> None:
    for name in TREES:
        tree: Tree = open_tree_for_intents(name)
        form: Any = open_derived_object_form(tree)
        for kind in ("plain", "flagged"):
            values: dict[str, str] = {"kind": kind, "item": "TYPED"}
            suggested: dict[str, str] = form.suggest_values("item", values)
            need_equal(dict(suggested), {"flag": f"{kind} after item=TYPED"},
                       f"{name}: what a change of item suggests on {kind}")


# --------------------------------------------------------------------------- runner

def collect_tests() -> list[tuple[str, TestFn]]:
    """Every module-level `test_*` function in definition order, marked or not."""
    return [(name, cast(TestFn, fn)) for name, fn in list(globals().items())
            if name.startswith("test_") and callable(fn)]


def main(argv: list[str]) -> int:
    run_markers_ignored: bool = "--runxfail" in argv
    unexpected: int = 0
    for name, fn in collect_tests():
        reason: str | None = _EXPECTED_FAILURES.get(name)
        marked: bool = reason is not None and not run_markers_ignored
        try:
            fn()
        except AssertionError as exc:
            if marked:
                print(f"  ok   {name} (expected failure: {reason})")
            else:
                print(f"  FAIL {name}: {exc}")
                unexpected += 1
            continue
        except Exception as exc:
            print(f"  FAIL {name}: {type(exc).__name__}: {exc}")
            unexpected += 1
            continue
        if marked:
            print(f"  FAIL {name}: passes while marked as an expected failure; "
                  "remove its expected_failure decorator")
            unexpected += 1
        else:
            print(f"  ok   {name}")
    print(f"\n{'FAILURES: ' + str(unexpected) if unexpected else 'all ok'}")
    return 1 if unexpected else 0


if __name__ == "__main__":
    exit_code: int = main(sys.argv[1:])
    raise SystemExit(exit_code)
