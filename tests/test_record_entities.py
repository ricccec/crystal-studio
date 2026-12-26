#!/usr/bin/env python3
"""What the two family adapters answer as entities, against what they answer as records.

Each tree (pokecrystal and polishedcrystal, mounted through the real mount by adapter name)
is asked for every kind's entities on every map. They must name the same things as the
records the same reader gives: the same refs, the same tiles, the same warnings, and the same
refusals. A tree that is absent is skipped by name.

Each test marked `expected_failure` must fail on its own assertion (a name that is not built
yet is asserted, not imported), and a test that passes while still marked fails the file.

    PYTHONDONTWRITEBYTECODE=1 python tests/test_record_entities.py
    PYTHONDONTWRITEBYTECODE=1 python tests/test_record_entities.py --runxfail
"""

from __future__ import annotations

import importlib
import importlib.util
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from types import ModuleType
from typing import Any, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from pret_toolkit.shared import paths  # noqa: E402
import crystal_studio_sdk.contract as contract  # noqa: E402
from crystal_studio_sdk.contract import (Entity, EntityKind, EntitySchema,  # noqa: E402
                                         FieldName, Ref, Unreadable)
from crystal_studio_sdk.contract import mount as hackmount  # noqa: E402

TestFn = Callable[[], None]
#: One wild table's mons by time of day.
MonsByTime = dict[str, list[contract.WildMon]]
#: One entry of a map's event lists.
EventRecord = (contract.Npc | contract.Trainer | contract.Prop | contract.Signpost
               | contract.Warp | contract.Trigger)
#: The names of the `y` and `x` fields of a kind.
TileNames = tuple[FieldName, FieldName]
_EXPECTED_FAILURES: dict[str, str] = {}

#: Adapter name -> the folder of the checkout it reads.
TREES: dict[str, str] = {"vanilla": "pokecrystal", "polished": "polishedcrystal"}

#: The maps of each tree whose event lists cannot be read.
UNREADABLE: dict[str, list[str]] = {"vanilla": [], "polished": []}

#: Each kind with a position: the list of `MapTables` it reads and what its refs name.
POSITIONED: dict[str, tuple[str, str]] = {
    "npc": ("npcs", "npc"), "trainer": ("trainers", "trainer"), "prop": ("props", "prop"),
    "warp": ("warps", "warp"), "sign": ("signposts", "signpost"),
    "trigger": ("triggers", "trigger"),
}
OTHER_KINDS = ("map", "connection", "roof", "wild_slot")


class TreeUnavailable(Exception):
    pass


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


@dataclass
class MapListing:
    """One map's entities by kind, beside the records they are read from."""
    label: str
    const: str
    #: None when the event lists cannot be read.
    tables: contract.MapTables | None
    other_refs: dict[str, list[Ref]]
    entities: dict[str, list[Entity]] = field(default_factory=dict[str, list[Entity]])
    refused: set[str] = field(default_factory=set[str])


def mount_reader(tree: str) -> Any:
    """The mounted tree's reader, asserted to answer with entities."""
    folder: str = TREES[tree]
    root: Path = paths.find_checkout(folder)
    if not root.exists():
        raise TreeUnavailable(f"{root} is missing: {paths.explain_missing_checkout(folder)}")
    hack: contract.Hack | hackmount.NearMiss = hackmount.ask_adapter(root, tree)
    assert isinstance(hack, contract.Hack), f"{root} was refused by {tree}: {hack.reason}"
    reader: Any = hack.reads
    package: str = "crystal_studio_sdk.record_entities"
    need(importlib.util.find_spec(package) is not None, f"{package} is not built yet")
    loaded: ModuleType = importlib.import_module(package)
    need(hasattr(loaded, "RecordEntityReads"),
         f"{package}.RecordEntityReads is not built yet")
    need(isinstance(reader, getattr(loaded, "RecordEntityReads")),
         f"the {tree} reader is not a RecordEntityReads")
    return reader


def collect_other_refs(reader: Any, label: str, const: str) -> dict[str, list[Ref]]:
    links: list[contract.Link] = reader.connections(const)
    wild: dict[str, MonsByTime] = reader.wild(const)
    slots: int = sum(len(mons) for times in wild.values() for mons in times.values())
    roofs: list[Ref] = [] if reader.roof(const) is None else [Ref("roof")]
    return {"map": [Ref("map")],
            "connection": [Ref("connection", key=direction)
                           for direction in sorted(c.direction for c in links)],
            "roof": roofs,
            "wild_slot": [Ref("wild_slot")] * slots}


def list_map(reader: Any, label: str, const: str) -> MapListing:
    try:
        tables: contract.MapTables | None = reader.tables(label)
    except Unreadable:
        tables = None
    other_refs: dict[str, list[Ref]] = collect_other_refs(reader, label, const)
    listing: MapListing = MapListing(label, const, tables, other_refs)
    for kind in (*POSITIONED, *OTHER_KINDS):
        try:
            listing.entities[kind] = reader.list_entities(label, EntityKind(kind))
        except Unreadable:
            listing.refused.add(kind)
    return listing


@lru_cache(maxsize=None)
def list_tree(tree: str) -> tuple[MapListing, ...]:
    reader: Any = mount_reader(tree)
    catalog: list[tuple[str, str]] = list(reader.maps().items())
    need(bool(catalog), f"{tree} lists no map")
    return tuple(list_map(reader, label, const) for label, const in catalog)


def list_records(listing: MapListing, kind: str) -> list[EventRecord]:
    assert listing.tables is not None
    return getattr(listing.tables, POSITIONED[kind][0])


def read_tile_names(reader: Any) -> dict[str, TileNames]:
    """The names of the `y` and `x` fields of each kind that has a position."""
    names: dict[str, TileNames] = {}
    schemas: tuple[EntitySchema, ...] = reader.list_schemas()
    for schema in schemas:
        if schema.has_position:
            by_label: dict[str, FieldName] = {f.label: f.name for f in schema.fields}
            names[str(schema.kind)] = (by_label["y"], by_label["x"])
    need_equal(set(names), set(POSITIONED), "the kinds with a position")
    return names


def collect_tiles(listing: MapListing,
                  names: dict[str, TileNames]) -> set[tuple[int, int]]:
    tiles: set[tuple[int, int]] = set()
    for kind, (y_name, x_name) in names.items():
        for entity in listing.entities[kind]:
            y: str = entity.values[y_name]
            x: str = entity.values[x_name]
            if y and x:
                tiles.add((int(y), int(x)))
    return tiles


# --------------------------------------------------------------------------- tests

@expected_failure("each mounted reader of the family answers with entities")
def test_each_mounted_reader_is_a_record_entity_reader() -> None:
    for tree in TREES:
        mount_reader(tree)


@expected_failure("on every map, each kind's entities name the things its records name")
def test_entity_refs_are_the_records_refs() -> None:
    for tree in TREES:
        for listing in list_tree(tree):
            where: str = f"{tree} {listing.label}"
            for kind, expected in listing.other_refs.items():
                found: list[Ref] = [e.ref for e in listing.entities[kind]]
                need_equal(found, expected, f"the {kind} refs of {where}")
            if listing.tables is None:
                continue
            for kind, (_, what) in POSITIONED.items():
                found = [e.ref for e in listing.entities[kind]]
                need_equal(found, [Ref(what, r.handle) for r in list_records(listing, kind)],
                           f"the {kind} refs of {where}")


@expected_failure("on every map, the entities stand on exactly the tiles the records mark")
def test_entities_stand_on_exactly_the_marked_tiles() -> None:
    for tree in TREES:
        listings: tuple[MapListing, ...] = list_tree(tree)
        names: dict[str, TileNames] = read_tile_names(mount_reader(tree))
        for listing in listings:
            if listing.tables is None:
                continue
            marked: set[tuple[int, int]] = {(t.y, t.x) for t in listing.tables.marks}
            need_equal(collect_tiles(listing, names), marked,
                       f"the tiles of {tree} {listing.label}")


@expected_failure("on every map, an entity has a warning exactly when its record is undeclared")
def test_an_entity_is_warned_exactly_when_its_record_is_undeclared() -> None:
    for tree in TREES:
        for listing in list_tree(tree):
            if listing.tables is None:
                continue
            for kind in POSITIONED:
                warned: list[bool] = [bool(e.warning) for e in listing.entities[kind]]
                need_equal(warned, [r.undeclared for r in list_records(listing, kind)],
                           f"the {kind} warnings of {tree} {listing.label}")


@expected_failure("entity lists are refused exactly on the maps whose events cannot be read")
def test_entities_are_refused_exactly_where_the_records_are() -> None:
    for tree in TREES:
        unreadable: list[str] = []
        for listing in list_tree(tree):
            expected: set[str] = set(POSITIONED) if listing.tables is None else set()
            need_equal(listing.refused, expected,
                       f"the kinds refused on {tree} {listing.label}")
            if listing.tables is None:
                unreadable.append(listing.label)
        need_equal(unreadable, UNREADABLE[tree], f"the unreadable maps of {tree}")


@expected_failure("a reader that overrides its event records changes its entities")
def test_overriding_the_event_records_changes_the_entities() -> None:
    npc: contract.Npc = contract.Npc("made-up", 0, 1, 2, "MADE_UP", "STILL", "", "-1")

    def answer_tables(self: object, label: str) -> contract.MapTables:
        return contract.MapTables(npcs=[npc], trainers=[], props=[], signposts=[],
                                  warps=[], triggers=[])

    for tree in TREES:
        reader: Any = mount_reader(tree)
        mounted_class: type[object] = cast(type[object], type(reader))
        overriding: Any = type("OverridingReader", (mounted_class,),
                               {"tables": answer_tables})
        overridden: Any = overriding(reader.root)
        label: str = next(iter(overridden.maps()))
        found: dict[str, list[Ref]] = {
            kind: [e.ref for e in overridden.list_entities(label, EntityKind(kind))]
            for kind in POSITIONED}
        expected: dict[str, list[Ref]] = {kind: [] for kind in POSITIONED}
        expected["npc"] = [Ref("npc", "made-up")]
        need_equal(found, expected, f"the event entities of the overriding {tree} reader")


# --------------------------------------------------------------------------- runner

def collect_tests() -> list[tuple[str, TestFn]]:
    """Every module-level `test_*` function in definition order, marked or not."""
    return [(name, cast(TestFn, fn)) for name, fn in list(globals().items())
            if name.startswith("test_") and callable(fn)]


def main(argv: list[str]) -> int:
    run_markers_ignored: bool = "--runxfail" in argv
    unexpected: int = 0
    skipped: int = 0
    for name, fn in collect_tests():
        reason: str | None = _EXPECTED_FAILURES.get(name)
        marked: bool = reason is not None and not run_markers_ignored
        try:
            fn()
        except TreeUnavailable as exc:
            print(f"  (skipping {name}: {exc})")
            skipped += 1
            continue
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
    if unexpected:
        print(f"\nFAILURES: {unexpected}")
    else:
        print(f"\n{skipped} test(s) skipped" if skipped else "\nall ok")
    return 1 if unexpected else 0


if __name__ == "__main__":
    exit_code: int = main(sys.argv[1:])
    raise SystemExit(exit_code)
