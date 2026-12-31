#!/usr/bin/env python3
"""A snapshot of everything the two family adapters answer on the pinned trees.

Each tree (pokecrystal and polishedcrystal, mounted through the real mount by
adapter name) is asked the same fixed questions, section by section: the
catalog, every map's attributes and geometry, tables, texts, wild encounters
and roof, the mounted flags, what the writer offers (adders, editors, the
vocabulary behind every field), the previews of nine operations, the linter's
findings and the text measure. Each answer is reduced to canonical JSON and
compared by its sha256 and item count with `tests/adapter-surface.json`. A
mismatch names the tree and the section, so the behaviour that moved is found
by the name and not by a diff of thousands of lines.

The point is to hold behaviour still while code behind the adapters is moved
around: nothing here imports an internal module, only the mount, the contract,
the record action type and the answers they give.

    python tests/test_adapter_surface.py            compare
    python tests/test_adapter_surface.py --record   rewrite the snapshot

`--record` refuses unless the checkout is clean, because a snapshot taken from
half-edited code would pin the half-edit. A tree that is absent, or not at the
commit `pyproject.toml` pins, is skipped by name; the pinned run provides both.
"""

from __future__ import annotations

import dataclasses
import enum
import hashlib
import json
import subprocess
import sys
import tempfile
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))

from pret_toolkit.shared import paths  # noqa: E402
import crystal_studio_sdk.contract as contract  # noqa: E402
from crystal_studio_hacks.vanilla import read as vanilla_read  # noqa: E402
from crystal_studio_sdk.contract import mount as hackmount  # noqa: E402
from crystal_studio_sdk.record_entities import RecordAction  # noqa: E402

SNAPSHOT = REPO / "tests" / "adapter-surface.json"
OWN_FILES = ("tests/test_adapter_surface.py", "tests/adapter-surface.json")

#: Adapter name -> the folder of the checkout it reads.
TREES: dict[str, str] = {"vanilla": "pokecrystal", "polished": "polishedcrystal"}

#: A map that appears in both trees, with a warp that other maps count their way
#: past, a connection-free side, and an NPC.
WARP_MAP_LABEL = "RuinsOfAlphOutside"
TOWN_LABEL = "NewBarkTown"
CONNECTION_NEIGHBOUR = "ROUTE_29"
CONNECTION_SIDE = "north"

#: Every tab word the studio asks `adders` about, and two it never offers.
ADDER_KINDS = ("NPC", "trainer", "object", "warp", "signpost", "trigger",
               "connection", "npc", "prop", "map")

#: The list of a map's tables each kind of row lives in.
LIST_OF_ROW = {"npc": "npcs", "trainer": "trainers", "prop": "props",
               "signpost": "signposts", "warp": "warps", "trigger": "triggers"}

#: What the new-map form is given beyond its base fields, per tree.
NEW_MAP_HEADER: dict[str, dict[str, str]] = {
    "vanilla": dict(tileset="TILESET_HOUSE", environment="INDOOR",
                    landmark="LANDMARK_OLIVINE_CITY", music="MUSIC_VIOLET_CITY",
                    phone="FALSE", palette="PALETTE_DAY",
                    fishgroup="FISHGROUP_SHORE"),
    "polished": dict(tileset="TILESET_JOHTO_HOUSE", environment="INDOOR",
                     sign="SIGN_BUILDING", landmark="OLIVINE_CITY",
                     music="MUSIC_VIOLET_CITY", phone="0", palette="PALETTE_DAY"),
}
NEW_MAP_HEIGHT = 4
NEW_MAP_WIDTH = 5

#: Three lines for the text measure: short, long, and one with name buffers.
MEASURED_LINES = ("Hello there!", "This line is far too long to fit the box",
                  "<PLAYER> and #MON")
MEASURED_BOX = "speech"

#: What an action class is called with: the map it was opened from, then its
#: fields as keywords. The contract leaves the constructor open, so this is the
#: shape every adapter's forms and adders actually share.
ActionFactory = Callable[..., RecordAction]


@dataclass
class Tally:
    failed: int = 0
    skipped: int = 0


TALLY: Tally = Tally()


def check(label: str, cond: bool, detail: str = "") -> None:
    print(f"  [{'OK  ' if cond else 'FAIL'}] {label}{f' — {detail}' if detail else ''}")
    if not cond:
        TALLY.failed += 1


# --------------------------------------------------------------------------- #
# turning answers into canonical JSON                                         #
# --------------------------------------------------------------------------- #

#: A result's field that an adapter's own action leaves unset. It is left out while it is
#: None, so that a result that names no map reads as one without the field.
_UNSET_MAP_FIELD = "select_map"


def _plain(value: object) -> object:
    """The JSON shape of an answer. Refuses a type it has no rule for, so a new
    kind of answer is noticed instead of silently left out of the snapshot."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, enum.Enum):
        return value.name
    if isinstance(value, bytes):
        return {"bytes": len(value), "sha256": hashlib.sha256(value).hexdigest()}
    if isinstance(value, Path):
        return str(value)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: _plain(getattr(value, f.name))
                for f in dataclasses.fields(value)
                if f.name != _UNSET_MAP_FIELD or getattr(value, f.name) is not None}
    if isinstance(value, dict):
        pairs = [[_plain(k), _plain(v)] for k, v in cast(dict[object, object], value).items()]
        return sorted(pairs, key=lambda pair: json.dumps(pair[0], sort_keys=True))
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in cast(list[object], value)]
    if isinstance(value, (set, frozenset)):
        return sorted((_plain(item) for item in cast(set[object], value)),
                      key=lambda item: json.dumps(item, sort_keys=True))
    raise TypeError(f"no snapshot rule for {type(value).__name__}")


def _answer(ask: Callable[[], object]) -> object:
    """What `ask` returns, or what it raised: a refusal is part of the surface."""
    try:
        return {"value": _plain(ask())}
    except Exception as error:
        return {"raised": type(error).__name__, "message": str(error)}


@dataclass(frozen=True)
class Subject:
    """One mounted tree and the catalog its sections walk."""
    tree: str
    root: Path
    hack: contract.Hack
    catalog: tuple[tuple[str, str], ...]

    @property
    def reads(self) -> vanilla_read.Reader:
        """The reader with its record reads; polished's is a subclass."""
        return cast(vanilla_read.Reader, self.hack.reads)

    @property
    def writes(self) -> contract.Writes:
        assert self.hack.writes is not None, f"{self.tree} mounted read-only"
        return self.hack.writes

    def adders(self, kind: str) -> tuple[ActionFactory, ...]:
        return cast(tuple[ActionFactory, ...], cast(Any, self.writes).adders(kind))

    def form(self, name: str) -> ActionFactory | None:
        return cast(ActionFactory | None, self.writes.form(name))

    def required_form(self, name: str) -> ActionFactory:
        form: ActionFactory | None = self.form(name)
        assert form is not None, f"{self.tree} offers no {name} form"
        return form

    def deletion(self, label: str, const: str, ref: contract.Ref) -> RecordAction:
        return cast(RecordAction, cast(Any, self.writes).deletion(label, const, ref))

    def measure(self, line: str) -> contract.TextPreview:
        return cast(contract.Measures, self.reads).measure(line, MEASURED_BOX)

    @property
    def consts(self) -> tuple[str, ...]:
        return tuple(const for _, const in self.catalog)

    def per_map(self, ask: Callable[[str, str], object]) -> list[object]:
        return [[label, const, _answer(lambda: ask(label, const))]
                for label, const in self.catalog]


# --------------------------------------------------------------------------- #
# the sections that read                                                      #
# --------------------------------------------------------------------------- #

def _section_catalog(s: Subject) -> object:
    return {"maps": [list(pair) for pair in s.catalog],
            "connections": s.per_map(lambda _, const: s.reads.connections(const)),
            "parses": s.per_map(lambda _, const: s.reads.parses(const))}


def _section_attributes(s: Subject) -> object:
    return s.per_map(lambda label, const: (s.reads.attributes(label, const),
                                           s.reads.geometry(label)))


def _section_tables(s: Subject) -> object:
    return s.per_map(lambda label, _: s.reads.tables(label))


def _section_texts(s: Subject) -> object:
    return s.per_map(lambda label, _: s.reads.texts(label))


def _section_wild(s: Subject) -> object:
    return s.per_map(lambda _, const: s.reads.wild(const))


def _section_roof(s: Subject) -> object:
    return s.per_map(lambda _, const: s.reads.roof(const))


def _section_hack(s: Subject) -> object:
    flags: dict[str, object] = {}
    for field in dataclasses.fields(s.hack):
        held: object = getattr(s.hack, field.name)
        flags[field.name] = held if isinstance(held, (bool, str)) else held is not None
    flags["answers measure"] = isinstance(s.reads, contract.Measures)
    flags["answers sketch"] = isinstance(s.reads, contract.Sketches)
    return flags


def _section_lint(s: Subject) -> object:
    assert s.hack.ctx is not None, f"{s.tree} mounted without a linter"
    return [finding.as_dict() for finding in s.hack.ctx.lint()]


def _section_measure(s: Subject) -> object:
    assert isinstance(s.reads, contract.Measures), f"{s.tree} cannot measure"
    return [_answer(lambda: s.measure(line))
            for line in MEASURED_LINES]


# --------------------------------------------------------------------------- #
# the sections that describe what the writer offers                           #
# --------------------------------------------------------------------------- #

def _describe_action(action: ActionFactory,
                     values: dict[str, str]) -> dict[str, object]:
    kind: type[RecordAction] = cast(type[RecordAction], action)
    return {"name": kind.name, "title": kind.title, "sketches": kind.sketches,
            "fields": _plain(kind.fields_for(values))}


def _section_adders(s: Subject) -> object:
    adders = {kind: [_describe_action(a, {}) for a in s.adders(kind)]
              for kind in ADDER_KINDS}
    forms = {name: (_describe_action(form, {})
                    if (form := s.form(name)) is not None else None)
             for name in ("reword", "resize", "newmap", "nothing")}
    return {"adders": adders, "forms": forms}


def _first_row(s: Subject, what: str) -> tuple[str, str, contract.Ref] | None:
    for label, const in s.catalog:
        tables: contract.MapTables = s.reads.tables(label)
        rows: list[Any] = getattr(tables, LIST_OF_ROW[what])
        if rows:
            return label, const, contract.Ref(what, rows[0].handle)
    return None


def _open_editor(s: Subject, label: str, const: str, ref: contract.Ref) -> object:
    answer: tuple[ActionFactory, dict[str, str], dict[str, str]] = cast(
        tuple[ActionFactory, dict[str, str], dict[str, str]],
        cast(Any, s.writes).editor(label, const, ref, []))
    action, values, boxes = answer
    return {"row": [label, const], "action": _describe_action(action, values),
            "values": values, "boxes": boxes}


def _section_editors(s: Subject) -> object:
    opened: dict[str, object] = {}
    for what in LIST_OF_ROW:
        row: tuple[str, str, contract.Ref] | None = _first_row(s, what)
        if row is None:
            opened[what] = None
            continue
        label, const, ref = row
        opened[what] = _answer(lambda: _open_editor(s, label, const, ref))
    town: str = dict(s.catalog)[TOWN_LABEL]
    map_row: contract.Ref = contract.Ref("map")
    connection_row: contract.Ref = contract.Ref("connection", key="west")
    opened["map"] = _answer(lambda: _open_editor(s, TOWN_LABEL, town, map_row))
    opened["connection"] = _answer(
        lambda: _open_editor(s, TOWN_LABEL, town, connection_row))
    return opened


def _vocabulary_kinds() -> list[str]:
    kinds = [value for name, value in vars(contract.choices).items()
             if name.isupper() and isinstance(value, str)]
    return sorted(kinds)


def _section_choices(s: Subject) -> object:
    classes: list[str] = s.writes.choices(contract.CLASSES, ())
    party_of = {"cls": classes[0]} if classes else {}
    return {kind: _answer(lambda: s.writes.choices(kind, s.consts, party_of))
            for kind in _vocabulary_kinds()}


# --------------------------------------------------------------------------- #
# the sections that preview an operation                                      #
# --------------------------------------------------------------------------- #

def _preview(s: Subject, factory: ActionFactory, *seats: str,
             **values: str) -> object:
    """What the action would change: built and run inside the answer, so a form
    that refuses at either step is part of the surface."""
    action: RecordAction = factory(*seats, **values)
    return action.run(s.root)


def _preview_action(s: Subject, action: RecordAction) -> object:
    return action.run(s.root)


def _section_warp_deletion(s: Subject) -> object:
    const: str = dict(s.catalog)[WARP_MAP_LABEL]
    first_warp: contract.Warp = s.reads.tables(WARP_MAP_LABEL).warps[0]
    ref: contract.Ref = contract.Ref("warp", first_warp.handle)
    action: RecordAction = s.deletion(WARP_MAP_LABEL, const, ref)
    return _answer(lambda: _preview_action(s, action))


def _section_entry_removal(s: Subject) -> object:
    const: str = dict(s.catalog)[TOWN_LABEL]
    first_npc: contract.Npc = s.reads.tables(TOWN_LABEL).npcs[0]
    ref: contract.Ref = contract.Ref("npc", first_npc.handle)
    action: RecordAction = s.deletion(TOWN_LABEL, const, ref)
    return _answer(lambda: _preview_action(s, action))


def _section_resize(s: Subject) -> object:
    const = dict(s.catalog)[TOWN_LABEL]
    form: ActionFactory = s.required_form("resize")
    return {f"{mode} {edge}": _answer(
        lambda: _preview(s, form, const, edge=edge, mode=mode, blocks="1"))
        for edge, mode in (("right", "grow"), ("bottom", "shrink"))}


def _new_map_values(s: Subject, blk: Path) -> dict[str, str]:
    script: list[str] = s.writes.choices(contract.SCRIPT_SECTIONS, ())
    blocks: list[str] = s.writes.choices(contract.BLOCK_SECTIONS, ())
    return {"label": "MtEmberSmallRoom", "const": "MT_EMBER_SMALL_ROOM",
            "group": "1", "height": str(NEW_MAP_HEIGHT),
            "width": str(NEW_MAP_WIDTH), "blk": str(blk), "border_block": "$5",
            "script_section": script[0] if script else "",
            "blocks_section": blocks[0] if blocks else "",
            **NEW_MAP_HEADER[s.tree]}


def _section_new_map(s: Subject) -> object:
    form: ActionFactory = s.required_form("newmap")
    with tempfile.TemporaryDirectory() as scratch:
        blk: Path = Path(scratch) / "MtEmberSmallRoom.blk"
        blk.write_bytes(bytes(NEW_MAP_HEIGHT * NEW_MAP_WIDTH))
        values: dict[str, str] = _new_map_values(s, blk)
        return _answer(lambda: _preview(s, form, "", **values))


def _section_reword(s: Subject) -> object:
    const: str = dict(s.catalog)[TOWN_LABEL]
    block: contract.TextRef = s.reads.texts(TOWN_LABEL)[0]
    form: ActionFactory = s.required_form("reword")
    longer: str = block.prose + "\nAnd more."
    return _answer(lambda: _preview(s, form, const, label=block.label,
                                    at=str(block.lineno), text=longer))


def _section_connection_add(s: Subject) -> object:
    const: str = dict(s.catalog)[TOWN_LABEL]
    (adder,) = s.adders("connection")
    return _answer(lambda: _preview(s, adder, const, b=CONNECTION_NEIGHBOUR,
                                    direction=CONNECTION_SIDE, offset="2"))


SECTIONS: dict[str, Callable[[Subject], object]] = {
    "catalog": _section_catalog,
    "attributes": _section_attributes,
    "tables": _section_tables,
    "texts": _section_texts,
    "wild": _section_wild,
    "roof": _section_roof,
    "hack": _section_hack,
    "adders": _section_adders,
    "editors": _section_editors,
    "choices": _section_choices,
    "warp-deletion": _section_warp_deletion,
    "entry-removal": _section_entry_removal,
    "resize": _section_resize,
    "new-map": _section_new_map,
    "reword": _section_reword,
    "connection-add": _section_connection_add,
    "lint": _section_lint,
    "measure": _section_measure,
}


# --------------------------------------------------------------------------- #
# digests, the snapshot file and the pinned trees                             #
# --------------------------------------------------------------------------- #

def _digest(s: Subject, section: str) -> dict[str, object]:
    """sha256 and item count of one section, with the machine's paths removed."""
    answer: object = _answer(lambda: SECTIONS[section](s))
    text: str = json.dumps(answer, sort_keys=True, ensure_ascii=True)
    for spelling in {str(s.root), str(s.root.resolve())}:
        text = text.replace(spelling, "<root>")
    held: object = cast(dict[str, object], answer).get("value")
    count: int = len(cast(list[object], held)) if isinstance(held, (list, dict)) else 1
    return {"sha256": hashlib.sha256(text.encode()).hexdigest(), "count": count}


def _pinned_commits() -> dict[str, str]:
    with open(REPO / "pyproject.toml", "rb") as handle:
        pins: dict[str, dict[str, str]] = tomllib.load(handle)["tool"]["pret-test"]["upstreams"]
    return {folder: pins[folder]["commit"] for folder in TREES.values()}


def _git(root: Path, *args: str) -> str:
    argv: list[str] = ["git", "-C", str(root), *args]
    done: subprocess.CompletedProcess[str] = subprocess.run(
        argv, capture_output=True, text=True)
    return done.stdout.strip() if done.returncode == 0 else ""


def _skip_reason(root: Path, folder: str, pinned: str) -> str:
    """Why this tree cannot be asked, or "" when it is present, pinned and clean.
    Only facts about the tree itself excuse it: a tree the adapter refuses is
    not excused, it is a failure."""
    if not root.exists():
        return f"{root} is missing: {paths.explain_missing_checkout(folder)}"
    found: str = _git(root, "rev-parse", "HEAD")
    if found != pinned:
        return f"{root} is at {found or 'no commit'}, not the pinned {pinned}"
    if _git(root, "status", "--porcelain"):
        return f"{root} has uncommitted changes"
    return ""


def _build_asked_adapter(root: Path, tree: str) -> contract.Hack | hackmount.NearMiss:
    """The hack of the adapter named `tree`, or why it was not claimed or built."""
    answer: hackmount.Claimant | hackmount.NearMiss = hackmount.ask_adapter(root, tree)
    if isinstance(answer, hackmount.NearMiss):
        return answer
    copy: contract.LoadedTree = contract.LoadedTree(root)
    files: contract.ReadOnlyTree = contract.ReadOnlyTree(copy)
    return answer.build_hack(files)


def _mount_tree(tree: str, root: Path) -> Subject | str:
    """The mounted tree, or the reason the adapter gave for not mounting it."""
    try:
        hack: contract.Hack | hackmount.NearMiss = _build_asked_adapter(root, tree)
        if not isinstance(hack, contract.Hack):
            return f"{root} was refused by {tree}: {hack.reason}"
        catalog: tuple[tuple[str, str], ...] = tuple(hack.reads.maps().items())
    except Exception as error:
        return f"{root} raised {type(error).__name__} under {tree}: {error}"
    return Subject(tree, root, hack, catalog)


def _repo_is_clean() -> bool:
    status: list[str] = _git(REPO, "status", "--porcelain").splitlines()
    return all(line[3:] in OWN_FILES for line in status)


def _record(subjects: dict[str, Subject]) -> int:
    if not _repo_is_clean():
        print(f"refusing to record: {REPO} has uncommitted changes")
        return 1
    pinned: dict[str, str] = _pinned_commits()
    recorded = {tree: {"commit": pinned[TREES[tree]],
                       "sections": {name: _digest(s, name) for name in SECTIONS}}
                for tree, s in subjects.items()}
    SNAPSHOT.write_text(json.dumps(recorded, indent=1, sort_keys=True) + "\n")
    print(f"recorded {len(SECTIONS)} sections for {', '.join(recorded)}")
    return 0


def _compare(tree: str, s: Subject, recorded: dict[str, dict[str, object]]) -> None:
    print(f"\n{tree} — {len(s.catalog)} maps at {s.root}")
    held: dict[str, dict[str, object]] = cast(
        dict[str, dict[str, object]], recorded.get(tree, {}).get("sections", {}))
    for name in SECTIONS:
        now: dict[str, object] = _digest(s, name)
        before: object = held.get(name)
        detail = "" if now == before else f"recorded {before}, now {now}"
        check(f"{tree}: {name}", now == before, detail)


def _load_subjects() -> dict[str, Subject]:
    pinned: dict[str, str] = _pinned_commits()
    subjects: dict[str, Subject] = {}
    for tree, folder in TREES.items():
        root: Path = paths.find_checkout(folder)
        excuse: str = _skip_reason(root, folder, pinned[folder])
        if excuse:
            print(f"\n(skipping {tree}: {excuse})")
            TALLY.skipped += 1
            continue
        opened: Subject | str = _mount_tree(tree, root)
        if isinstance(opened, Subject):
            subjects[tree] = opened
        else:
            print(f"\n{tree}")
            check(f"{tree}: mount", False, opened)
    return subjects


def main(argv: list[str]) -> int:
    subjects: dict[str, Subject] = _load_subjects()
    if "--record" in argv:
        if len(subjects) != len(TREES):
            print("refusing to record: a tree was skipped or not mounted, see above")
            return 1
        return _record(subjects)
    recorded: dict[str, dict[str, object]] = json.loads(SNAPSHOT.read_text())
    for tree, s in subjects.items():
        _compare(tree, s, recorded)
    if TALLY.skipped:
        print(f"\n{TALLY.skipped} tree(s) skipped, so the surface is not fully checked")
    print(f"\n{'all checks passed' if not TALLY.failed else f'{TALLY.failed} FAILED'}")
    return 1 if TALLY.failed else 0


if __name__ == "__main__":
    exit_code: int = main(sys.argv[1:])
    sys.exit(exit_code)
