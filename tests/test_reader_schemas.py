#!/usr/bin/env python3
"""The studio draws a map from the reader's schemas and entities.

Most tests hand `read_map` a fake that answers only the questions about schemas, entities
and blocks, over schemas written here, so every drawing rule is asked of an entity that
shows it. The expected titles, notes, letters and their order are written here, not read
from the studio. The last tests open the pinned pokecrystal through a real `Session` and a
headless app, with one of the reader's answers replaced; they are skipped by name when the
tree is absent.

Each test marked `expected_failure` must fail on its own assertion (a name that is not built
yet is asserted, not imported), and a test that passes while still marked fails the file.

    PYTHONDONTWRITEBYTECODE=1 python tests/test_reader_schemas.py
    PYTHONDONTWRITEBYTECODE=1 python tests/test_reader_schemas.py --runxfail
"""

from __future__ import annotations

import asyncio
import dataclasses
import importlib
import importlib.util
import sys
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from pret_toolkit.shared import paths  # noqa: E402
from pret_toolkit.shared.coords import Tile  # noqa: E402
from crystal_studio_sdk.contract import (Blocks, Diagnostic, Entity,  # noqa: E402
                                         EntityKind, EntitySchema, FieldName, FieldType,
                                         MapConst, MapLabel, Ref, Severity, SourceText,
                                         Unreadable)
from crystal_studio_sdk.contract.schema import Field  # noqa: E402
from crystal_studio import reader  # noqa: E402
from crystal_studio.model import MapData, MapRef  # noqa: E402
from crystal_studio.session import Session  # noqa: E402
from crystal_studio.tables import Tab  # noqa: E402

TestFn = Callable[[], None]
#: A tab's rows, each as its cells.
Cells = list[list[str]]
#: A kind's title, the word its "Add new…" row uses and the note above its table.
Wording = tuple[str, str, str]

_EXPECTED_FAILURES: dict[str, str] = {}

MAP_LABEL: MapLabel = MapLabel("TownA")
MAP_CONST: MapConst = MapConst("TOWN_A")
TREE_FOLDER = "pokecrystal"
ADAPTER = "vanilla"

WILD_NOTE = ("read-only — wild records are fixed-size and read by position; "
             "a short one shifts every map below it. Edit data/wild/*.asm by hand.")
ROOF_NOTE = ("read-only — a roof belongs to the whole map group, not to this map. "
             "Editing it here would repaint every town in the group.")
UNREADABLE_NOTE = ("this map's events do not parse, so nothing on it can be "
                   "listed or edited. Its shape is still real.")

#: Every kind a tree may list, in the order the record reader lists them.
WORDING: dict[EntityKind, Wording] = {
    EntityKind.MAP: ("Attributes", "", ""),
    EntityKind.NPC: ("NPCs", "NPC", ""),
    EntityKind.TRAINER: ("Trainers", "trainer", ""),
    EntityKind.PROP: ("Objects", "object", ""),
    EntityKind.WARP: ("Warps", "warp", ""),
    EntityKind.SIGN: ("Signposts", "signpost", ""),
    EntityKind.TRIGGER: ("Triggers", "trigger", ""),
    EntityKind.CONNECTION: ("Connections", "connection", ""),
    EntityKind.ROOF: ("Roof", "", ROOF_NOTE),
    EntityKind.WILD_SLOT: ("Wild", "", WILD_NOTE),
}

#: The kinds standing on a tile, with the letter of each, the one that shows on a shared
#: tile first.
LETTERS_BY_PRIORITY: tuple[tuple[EntityKind, str], ...] = (
    (EntityKind.TRAINER, "T"), (EntityKind.NPC, "N"), (EntityKind.PROP, "I"),
    (EntityKind.SIGN, "S"), (EntityKind.TRIGGER, "X"), (EntityKind.WARP, "W"))
POSITIONED: tuple[EntityKind, ...] = tuple(kind for kind, _ in LETTERS_BY_PRIORITY)
READ_ONLY: tuple[EntityKind, ...] = (EntityKind.ROOF, EntityKind.WILD_SLOT)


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


# --------------------------------------------------------------------------- the fake

def build_field(name: str, label: str, *, required: bool = True) -> Field:
    field_name: FieldName = FieldName(name)
    return Field(field_name, label, FieldType.TEXT, required)


def build_schema(kind: EntityKind, *fields: Field, has_position: bool | None = None,
                 editable: bool | None = None) -> EntitySchema:
    """The schema of a kind, placed and editable as the record reader's is unless said."""
    placed: bool = kind in POSITIONED if has_position is None else has_position
    writable: bool = kind not in READ_ONLY if editable is None else editable
    return EntitySchema(kind, fields or (build_field("number", "#"),), placed, writable)


def build_entity(kind: EntityKind, key: str = "0", warning: str = "",
                 **values: str) -> Entity:
    named: dict[FieldName, SourceText] = {FieldName(n): SourceText(v)
                                          for n, v in values.items()}
    ref: Ref = Ref(str(kind), key)
    return Entity(kind, ref, named, warning=warning)


def build_blocks() -> Blocks:
    return Blocks(blocks=bytes(range(6)), height=2, width=3, swatches=(), label=MAP_LABEL)


@dataclass
class FakeReads:
    """A mounted tree of one map that answers only what schemas and entities ask."""
    schemas: tuple[EntitySchema, ...]
    entities: dict[EntityKind, list[Entity]] = field(
        default_factory=dict[EntityKind, list[Entity]])
    #: Why a kind's entries cannot be read.
    refusals: dict[EntityKind, str] = field(default_factory=dict[EntityKind, str])
    blocks_refusal: str = ""

    def __getattr__(self, name: str) -> object:
        if name.startswith("__"):
            raise AttributeError(name)
        raise AssertionError(f"the studio asked the reader for `{name}`")

    def list_maps(self) -> dict[MapLabel, MapConst]:
        return {MAP_LABEL: MAP_CONST}

    def list_schemas(self) -> tuple[EntitySchema, ...]:
        return self.schemas

    def list_entities(self, map: MapLabel, kind: EntityKind) -> list[Entity]:
        need_equal(map, MAP_LABEL, "the map `list_entities` was asked")
        need(kind in [s.kind for s in self.schemas],
             f"the studio asked for {kind}, which the tree does not list")
        if kind in self.refusals:
            raise Unreadable(self.refusals[kind])
        return self.entities.get(kind, [])

    def read_blocks(self, map: MapLabel) -> Blocks:
        need_equal(map, MAP_LABEL, "the map `read_blocks` was asked")
        if self.blocks_refusal:
            raise Unreadable(self.blocks_refusal)
        return build_blocks()


def build_every_kind() -> FakeReads:
    """All ten kinds, one entry each."""
    schemas: tuple[EntitySchema, ...] = tuple(build_schema(kind) for kind in WORDING)
    entities: dict[EntityKind, list[Entity]] = {
        kind: [build_entity(kind, number="0")] for kind in WORDING}
    return FakeReads(schemas, entities)


def read_fake_map(fake: FakeReads) -> MapData:
    read_map: Callable[[object, str], MapData] = getattr(reader, "read_map")
    return read_map(fake, MAP_LABEL)


def list_tab_names(data: MapData) -> list[str]:
    return [tab.name for tab in data.tabs]


def find_tab(data: MapData, name: str) -> Tab:
    tab: Tab | None = data.tab(name)
    assert tab is not None, f"there is no {name} tab, only {list_tab_names(data)}"
    return tab


def list_columns(tab: Tab) -> list[str]:
    return tab.table[0]


def list_cells(tab: Tab) -> Cells:
    return [row.cells for row in tab.table[1]]


def list_refs(tab: Tab) -> list[Ref | None]:
    return [row.ref for row in tab.table[1]]


def read_marks(data: MapData) -> dict[tuple[int, int], str]:
    assert data.geometry is not None, f"no geometry: {data.error}"
    return {(tile.y, tile.x): letter for tile, letter in data.geometry.marks.items()}


# --------------------------------------------------------------------------- the questions

@expected_failure("a map is read through the catalog, schemas, entities and blocks alone")
def test_a_map_is_read_from_a_reader_of_entities_alone() -> None:
    fake: FakeReads = build_every_kind()
    data: MapData = read_fake_map(fake)
    need_equal((data.label, data.const, data.error), (MAP_LABEL, MAP_CONST, None),
               "the map's label, id and error")
    assert data.geometry is not None, "no geometry"
    blocks: Blocks = build_blocks()
    need_equal((data.geometry.label, data.geometry.blocks, data.geometry.height,
                data.geometry.width, data.geometry.swatches),
               (MAP_LABEL, blocks.blocks, blocks.height, blocks.width, blocks.swatches),
               "the geometry")


@expected_failure("the tabs are the schemas the tree lists, in its order, and the columns "
                  "are their fields' labels")
def test_tabs_and_columns_come_from_the_schemas() -> None:
    fields: tuple[Field, ...] = (build_field("x", "column x"), build_field("hue", "colour"),
                                 build_field("y", "row y"))
    fake: FakeReads = FakeReads(
        (build_schema(EntityKind.WARP, *fields), build_schema(EntityKind.NPC, fields[1])),
        {EntityKind.WARP: [build_entity(EntityKind.WARP, x="4", hue="teal", y="5")],
         EntityKind.NPC: [build_entity(EntityKind.NPC, hue="red")]})
    data: MapData = read_fake_map(fake)
    names: list[str] = list_tab_names(data)
    need_equal(names, ["Warps", "NPCs"], "the tabs")
    warps: Tab = find_tab(data, "Warps")
    need_equal((list_columns(warps), list_cells(warps)),
               (["column x", "colour", "row y"], [["4", "teal", "5"]]), "the Warps table")
    npcs: Tab = find_tab(data, "NPCs")
    need_equal((list_columns(npcs), list_cells(npcs)), (["colour"], [["red"]]),
               "the NPCs table")


# --------------------------------------------------------------------------- the wording

@expected_failure("each kind's tab has its title, its Add new word and its note")
def test_each_kind_has_its_title_add_word_and_note() -> None:
    fake: FakeReads = build_every_kind()
    data: MapData = read_fake_map(fake)
    found: list[Wording] = [(tab.name, tab.adds, tab.note) for tab in data.tabs]
    need_equal(found, list(WORDING.values()), "the wording of the tabs")


@expected_failure("a tab's title is the one in the kind table")
def test_changing_a_title_in_the_kind_table_changes_the_tab() -> None:
    package: str = "crystal_studio.kinds"
    need(importlib.util.find_spec(package) is not None, f"{package} is not built yet")
    kinds: ModuleType = importlib.import_module(package)
    tables: list[dict[object, Any]] = [
        cast("dict[object, Any]", value) for name, value in vars(kinds).items()
        if not name.startswith("__") and isinstance(value, dict) and EntityKind.NPC in value]
    need(len(tables) == 1, f"{package} holds {len(tables)} tables keyed by kind, not one")
    table: dict[object, Any] = tables[0]
    row: Any = table[EntityKind.NPC]
    titled: list[str] = [name for name in dir(row) if not name.startswith("_")
                         and isinstance(getattr(row, name), str)
                         and getattr(row, name) == "NPCs"]
    need(len(titled) == 1, f"the NPC row {row!r} does not hold its title once")
    changes: dict[str, str] = {titled[0]: "Folk"}
    retitled: Any = (row._replace(**changes) if hasattr(row, "_replace")
                     else dataclasses.replace(row, **changes))
    table[EntityKind.NPC] = retitled
    try:
        npc: EntitySchema = build_schema(EntityKind.NPC)
        fake: FakeReads = FakeReads((npc,))
        data: MapData = read_fake_map(fake)
    finally:
        table[EntityKind.NPC] = row
    names: list[str] = list_tab_names(data)
    need_equal(names, ["Folk"], "the tabs under the changed title")


@expected_failure("only the roof has no tab when the map has no entry of it")
def test_an_empty_kind_keeps_its_tab_unless_it_is_the_roof() -> None:
    target: Field = build_field("to_map", "to map")
    computed: Field = build_field("coord", "coord", required=False)
    schemas: tuple[EntitySchema, ...] = tuple(
        build_schema(kind, target, computed) for kind in WORDING)
    fake: FakeReads = FakeReads(schemas)
    data: MapData = read_fake_map(fake)
    expected: list[str] = [title for kind, (title, _, _) in WORDING.items()
                           if kind is not EntityKind.ROOF]
    names: list[str] = list_tab_names(data)
    need_equal(names, expected, "the tabs of a map with no entry")
    connections: Tab = find_tab(data, "Connections")
    no_rows: Cells = []
    need_equal((list_columns(connections), list_cells(connections), connections.adds),
               (["to map"], no_rows, "connection"), "the empty Connections tab")


# --------------------------------------------------------------------------- empty values

@expected_failure("an empty required value is a dash and keeps its column, an empty "
                  "optional one is blank, and an optional field with no value is no column")
def test_empty_values_are_drawn_by_what_the_field_requires() -> None:
    fields: tuple[Field, ...] = (
        build_field("number", "#"),
        build_field("says", "says"),
        build_field("hint", "hint", required=False),
        build_field("unused", "unused", required=False))
    schema: EntitySchema = build_schema(EntityKind.NPC, *fields)
    fake: FakeReads = FakeReads((schema,), {EntityKind.NPC: [
        build_entity(EntityKind.NPC, number="0", says="", hint="a"),
        build_entity(EntityKind.NPC, number="1", says="", hint="", unused=""),
        build_entity(EntityKind.NPC, number="2", says="")]})
    data: MapData = read_fake_map(fake)
    tab: Tab = find_tab(data, "NPCs")
    columns: list[str] = list_columns(tab)
    need_equal(columns, ["#", "says", "hint"], "the columns")
    cells: Cells = list_cells(tab)
    need_equal(cells, [["0", "—", "a"], ["1", "—", ""], ["2", "—", ""]],
               "the rows")


@expected_failure("in a field and value table a required field keeps its row and an "
                  "optional one has a row only when it has a value")
def test_a_field_and_value_table_has_a_row_for_each_required_field() -> None:
    fields: tuple[Field, ...] = (
        build_field("label", "Label"),
        build_field("music", "Music"),
        build_field("block", "Section: block data", required=False),
        build_field("script", "Section: script", required=False),
        build_field("header", "Section: secondary header", required=False))
    schema: EntitySchema = build_schema(EntityKind.MAP, *fields)
    entity: Entity = build_entity(EntityKind.MAP, label="TownA", music="", script="bank 1",
                                  header="")
    fake: FakeReads = FakeReads((schema,), {EntityKind.MAP: [entity]})
    data: MapData = read_fake_map(fake)
    tab: Tab = find_tab(data, "Attributes")
    columns: list[str] = list_columns(tab)
    need_equal(columns, ["field", "value"], "the columns")
    cells: Cells = list_cells(tab)
    need_equal(cells,
               [["Label", "TownA"], ["Music", "—"], ["Section: script", "bank 1"]],
               "the rows")
    refs: list[Ref | None] = list_refs(tab)
    need_equal(refs, [entity.ref] * 3, "the rows' refs")
    need_equal([row.tile for row in tab.table[1]], [None] * 3, "the rows' tiles")


@expected_failure("table and time are blank when they and the fields grouped before them "
                  "repeat the row above, or when they are empty")
def test_grouped_columns_are_blank_where_they_repeat_the_row_above() -> None:
    fields: tuple[Field, ...] = (
        build_field("table", "table"),
        build_field("time", "time"),
        build_field("number", "#"),
        build_field("species", "species"),
        build_field("form", "form", required=False))
    schema: EntitySchema = build_schema(EntityKind.WILD_SLOT, *fields)
    slots: list[tuple[str, str, str, str]] = [
        ("grass", "day", "1", "A"), ("grass", "day", "2", "A"), ("grass", "nite", "1", "A"),
        ("water", "nite", "1", "B"), ("water", "nite", "2", ""), ("rod", "", "1", "C")]
    entities: list[Entity] = [
        build_entity(EntityKind.WILD_SLOT, table=table, time=time, number=number,
                     species=species)
        for table, time, number, species in slots]
    fake: FakeReads = FakeReads((schema,), {EntityKind.WILD_SLOT: entities})
    data: MapData = read_fake_map(fake)
    tab: Tab = find_tab(data, "Wild")
    columns: list[str] = list_columns(tab)
    need_equal(columns, ["table", "time", "#", "species"], "the columns")
    cells: Cells = list_cells(tab)
    need_equal(cells, [
        ["grass", "day", "1", "A"], ["", "", "2", "A"], ["", "nite", "1", "A"],
        ["water", "nite", "1", "B"], ["", "", "2", "—"], ["rod", "", "1", "C"]],
        "the rows")


# --------------------------------------------------------------------------- the rows

@expected_failure("a warning marks the first cell of its row alone")
def test_a_warning_marks_the_first_cell_of_its_row() -> None:
    fields: tuple[Field, ...] = (
        build_field("number", "#"),
        build_field("sprite", "sprite"))
    schema: EntitySchema = build_schema(EntityKind.NPC, *fields)
    fake: FakeReads = FakeReads((schema,), {EntityKind.NPC: [
        build_entity(EntityKind.NPC, number="0", sprite="LASS"),
        build_entity(EntityKind.NPC, "1", "past the count byte", number="1",
                     sprite="LASS")]})
    data: MapData = read_fake_map(fake)
    tab: Tab = find_tab(data, "NPCs")
    cells: Cells = list_cells(tab)
    need_equal(cells, [["0", "LASS"], ["1 ⚠", "LASS"]], "the rows")


@expected_failure("a row of an editable kind carries its entity's ref, and a kind that "
                  "cannot be written has neither refs nor an add row")
def test_a_read_only_kind_offers_nothing_to_act_on() -> None:
    placed: tuple[Field, ...] = (build_field("y", "y"), build_field("x", "x"))
    npcs: list[Entity] = [build_entity(EntityKind.NPC, "a", y="1", x="2"),
                          build_entity(EntityKind.NPC, "b", y="3", x="4")]
    props: list[Entity] = [build_entity(EntityKind.PROP, y="5", x="6")]
    roof: list[Entity] = [build_entity(EntityKind.ROOF, number="7")]
    fake: FakeReads = FakeReads(
        (build_schema(EntityKind.NPC, *placed),
         build_schema(EntityKind.PROP, *placed, editable=False),
         build_schema(EntityKind.ROOF)),
        {EntityKind.NPC: npcs, EntityKind.PROP: props, EntityKind.ROOF: roof})
    data: MapData = read_fake_map(fake)
    editable: Tab = find_tab(data, "NPCs")
    need_equal((list_refs(editable), editable.adds), ([e.ref for e in npcs], "NPC"),
               "the refs and add word of an editable kind")
    read_only: Tab = find_tab(data, "Objects")
    need_equal((list_refs(read_only), read_only.adds), ([None], ""),
               "the refs and add word of a kind made read-only")
    roofs: Tab = find_tab(data, "Roof")
    refs: list[Ref | None] = list_refs(roofs)
    need_equal(refs, [None], "the refs of the roof")


@expected_failure("a row of a kind with a position stands on its y and x, and its letter "
                  "is drawn there")
def test_only_a_kind_with_a_position_stands_on_a_tile() -> None:
    placed: tuple[Field, ...] = (build_field("y", "y"), build_field("x", "x"))
    fake: FakeReads = FakeReads(
        (build_schema(EntityKind.NPC, *placed),
         build_schema(EntityKind.CONNECTION, *placed)),
        {EntityKind.NPC: [build_entity(EntityKind.NPC, y="7", x="9")],
         EntityKind.CONNECTION: [build_entity(EntityKind.CONNECTION, y="1", x="2")]})
    data: MapData = read_fake_map(fake)
    need_equal([row.tile for row in find_tab(data, "NPCs").table[1]], [Tile(y=7, x=9)],
               "the tile of the NPC")
    need_equal([row.tile for row in find_tab(data, "Connections").table[1]], [None],
               "the tile of the connection")
    marks: dict[tuple[int, int], str] = read_marks(data)
    need_equal(marks, {(7, 9): "N"}, "the marks")


@expected_failure("an entity whose y or x is not a number keeps its row, has no tile and "
                  "draws no mark")
def test_coordinates_that_are_not_numbers_stand_nowhere() -> None:
    fields: tuple[Field, ...] = (
        build_field("y", "y"),
        build_field("x", "x"))
    schema: EntitySchema = build_schema(EntityKind.NPC, *fields)
    fake: FakeReads = FakeReads((schema,), {EntityKind.NPC: [
        build_entity(EntityKind.NPC, "a", y="", x="3"),
        build_entity(EntityKind.NPC, "b", y="1", x="MAP_EDGE - 1"),
        build_entity(EntityKind.NPC, "c", y="2", x="2")]})
    data: MapData = read_fake_map(fake)
    tab: Tab = find_tab(data, "NPCs")
    cells: Cells = list_cells(tab)
    need_equal(cells, [["—", "3"], ["1", "MAP_EDGE - 1"], ["2", "2"]],
               "the rows")
    need_equal([row.tile for row in tab.table[1]], [None, None, Tile(y=2, x=2)],
               "the tiles")
    marks: dict[tuple[int, int], str] = read_marks(data)
    need_equal(marks, {(2, 2): "N"}, "the marks")


@expected_failure("on a shared tile the letter is the trainer's, then the NPC's, the "
                  "prop's, the sign's, the trigger's and the warp's")
def test_the_letter_on_a_shared_tile_follows_the_kinds_order() -> None:
    placed: tuple[Field, ...] = (build_field("y", "y"), build_field("x", "x"))
    for winner in range(len(LETTERS_BY_PRIORITY)):
        present: tuple[tuple[EntityKind, str], ...] = LETTERS_BY_PRIORITY[winner:]
        kinds: list[EntityKind] = [kind for kind, _ in present]
        entities: dict[EntityKind, list[Entity]] = {
            kind: [build_entity(kind, y="2", x="3")] for kind in kinds}
        # Listed in both orders: the order of the tabs does not choose the letter.
        for listed in (kinds, kinds[::-1]):
            schemas: tuple[EntitySchema, ...] = tuple(
                build_schema(kind, *placed) for kind in listed)
            fake: FakeReads = FakeReads(schemas, entities)
            data: MapData = read_fake_map(fake)
            marks: dict[tuple[int, int], str] = read_marks(data)
            need_equal(marks, {(2, 3): present[0][1]},
                       f"the mark of {[str(k) for k in listed]} on one tile")


# --------------------------------------------------------------------------- refusals

@expected_failure("kinds that cannot be read give one Unreadable tab where the first "
                  "would have been, the reason as the error, and no marks")
def test_kinds_that_cannot_be_read_give_one_tab_saying_why() -> None:
    fake: FakeReads = build_every_kind()
    fake.refusals = {kind: f"the {kind} list does not parse" for kind in POSITIONED}
    # The NPCs are the first kind with a position that the tree lists.
    why: str = fake.refusals[EntityKind.NPC]
    data: MapData = read_fake_map(fake)
    names: list[str] = list_tab_names(data)
    need_equal(names, ["Attributes", "Unreadable", "Connections", "Roof", "Wild"],
               "the tabs")
    tab: Tab = find_tab(data, "Unreadable")
    need_equal((list_columns(tab), list_cells(tab), list_refs(tab), tab.adds, tab.note),
               (["why"], [[why]], [None], "", UNREADABLE_NOTE), "the Unreadable tab")
    need_equal(data.error, why, "the error")
    marks: dict[tuple[int, int], str] = read_marks(data)
    need_equal(marks, {}, "the marks")


@expected_failure("one kind that cannot be read leaves the others listed and draws none "
                  "of their marks")
def test_one_kind_that_cannot_be_read_leaves_the_others_listed() -> None:
    placed: tuple[Field, ...] = (build_field("y", "y"), build_field("x", "x"))
    kinds: tuple[EntityKind, ...] = (EntityKind.NPC, EntityKind.WARP, EntityKind.SIGN)
    fake: FakeReads = FakeReads(
        tuple(build_schema(kind, *placed) for kind in kinds),
        {kind: [build_entity(kind, y="2", x="3")] for kind in kinds},
        {EntityKind.WARP: "bad warp"})
    data: MapData = read_fake_map(fake)
    names: list[str] = list_tab_names(data)
    need_equal(names, ["NPCs", "Unreadable", "Signposts"], "the tabs")
    need_equal(data.error, "bad warp", "the error")
    marks: dict[tuple[int, int], str] = read_marks(data)
    need_equal(marks, {}, "the marks")


@expected_failure("blocks that cannot be read leave the tabs and no geometry")
def test_blocks_that_cannot_be_read_still_give_the_tabs() -> None:
    fake: FakeReads = build_every_kind()
    fake.blocks_refusal = "TownA.blk does not exist."
    data: MapData = read_fake_map(fake)
    need_equal((data.geometry, data.error), (None, "TownA.blk does not exist."),
               "the geometry and the error")
    names: list[str] = list_tab_names(data)
    need_equal(names, [title for title, _, _ in WORDING.values()], "the tabs")


# --------------------------------------------------------------------------- the session

def find_tree() -> Path:
    root: Path = paths.find_checkout(TREE_FOLDER)
    if not root.exists():
        raise TreeUnavailable(
            f"{root} is missing: {paths.explain_missing_checkout(TREE_FOLDER)}")
    return root


def open_session() -> Session:
    root: Path = find_tree()
    return Session(root, adapter=ADAPTER)


def replace_answer(reads: object, question: str, answer: object) -> None:
    """Make the mounted reader answer one question with `answer`."""
    setattr(reads, question, lambda: answer)


@expected_failure("the map list and a label's id come from the reader's list of maps")
def test_the_map_list_is_what_the_reader_lists() -> None:
    session: Session = open_session()
    replace_answer(session.hack.reads, "list_maps",
                   {MapLabel("MadeUp"): MapConst("MADE_UP")})
    found: list[MapRef] = session.maps
    need(found == [MapRef("MADE_UP", "MadeUp")],
         f"the session lists {len(found)} maps, not the one map the reader lists")
    need_equal(session.const_of("MadeUp"), "MADE_UP", "the id of the listed map")


@expected_failure("a finding names its map when the reader lists it")
def test_a_finding_names_a_map_the_reader_lists() -> None:
    session: Session = open_session()
    replace_answer(session.hack.reads, "list_maps",
                   {MapLabel("MadeUp"): MapConst("MADE_UP")})
    found: Diagnostic = Diagnostic("made-up", Severity.ERROR, "maps/MadeUp.asm", 1, "no")
    replace_answer(session, "lint", [found])
    need_equal([f.map_label for f in session.findings()], ["MadeUp"],
               "the map of the finding")


@expected_failure("the session hands out the schemas the reader lists")
def test_the_session_hands_out_the_readers_schemas() -> None:
    session: Session = open_session()
    schemas: tuple[EntitySchema, ...] = (build_schema(EntityKind.WARP),
                                         build_schema(EntityKind.NPC))
    replace_answer(session.hack.reads, "list_schemas", schemas)
    need(hasattr(Session, "schemas"), "Session.schemas is not built yet")
    need_equal(getattr(session, "schemas"), schemas, "the session's schemas")


@expected_failure("the session no longer asks whether a map parses")
def test_the_session_offers_no_parses() -> None:
    need(not hasattr(Session, "parses"), "Session.parses is still there")


@expected_failure("the app mounts one pane for each schema, in their order, with the "
                  "Unreadable pane after the connections, and selects within them")
def test_the_panes_are_the_schemas_the_session_hands_out() -> None:
    from textual.widgets import TabPane

    from crystal_studio.app import Studio
    from crystal_studio.tabs import MapTabs

    root: Path = find_tree()
    app: Studio = Studio(root, adapter=ADAPTER)
    reads: Any = app.session.hack.reads
    listed: tuple[EntitySchema, ...] = reads.list_schemas()
    by_kind: dict[EntityKind, EntitySchema] = {s.kind: s for s in listed}
    kinds: tuple[EntityKind, ...] = (EntityKind.WARP, EntityKind.CONNECTION, EntityKind.NPC)
    replace_answer(reads, "list_schemas",
                   tuple(by_kind[kind] for kind in kinds))

    async def drive_app() -> tuple[list[str | None], Ref | None, Ref]:
        async with app.run_test(size=(160, 50)) as pilot:
            await pilot.pause()
            workers: Any = app.workers
            await workers.wait_for_complete()
            await pilot.pause()
            tabs: MapTabs = app.query_one(MapTabs)
            panes: list[str | None] = [pane.id for pane in tabs.query(TabPane)]
            data: MapData = app.session.load("NewBarkTown")
            tabs.show(data.tabs)
            await pilot.pause()
            wanted: Ref | None = find_tab(data, "NPCs").table[1][0].ref
            assert wanted is not None, "the first NPC carries no ref"
            tabs.select(wanted)
            await pilot.pause()
            selected: Ref | None = tabs.ref
            await app.action_quit()
            return panes, selected, wanted

    driven: Coroutine[Any, Any, tuple[list[str | None], Ref | None, Ref]] = drive_app()
    panes, selected, wanted = asyncio.run(driven)
    need_equal(panes, ["pane-warps", "pane-connections", "pane-unreadable", "pane-npcs"],
               "the panes")
    need_equal(selected, wanted, "the selected row's ref")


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
