#!/usr/bin/env python3
"""The IDE over an adapter's forms: what it opens, shows, asks again and submits.

The IDE is driven headless over a made-up adapter, mounted through `hack_path` like any
other. Its forms are scripted, so each test says what a form answers and reads what the
screen did with it, and which intents the IDE opened. The last tests open the object form
of the pinned pokecrystal; nothing there is written.

    PYTHONDONTWRITEBYTECODE=1 python tests/test_form_screen.py
"""

from __future__ import annotations

import asyncio
import sys
import tempfile
import types
from collections.abc import AsyncGenerator, Callable, Coroutine
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from textual.pilot import Pilot  # noqa: E402
from textual.widgets import (Button, DataTable, Input, OptionList, Static,  # noqa: E402
                             TabbedContent)

from pret_toolkit.shared import paths  # noqa: E402
from pret_toolkit.shared.edits import Edit  # noqa: E402
from crystal_studio_sdk.contract import (ActionError, AddEntity, Blocks,  # noqa: E402
                                         DeleteEntity, EditEntity, Entity, EntityKind,
                                         EntitySchema, FieldName, FieldType, Hack,
                                         Intent, MapConst, MapLabel, ParsedTree, Ref,
                                         Refused, ResizeMap, Result, SourceText,
                                         TextPreview)
from crystal_studio_sdk.contract.schema import Field  # noqa: E402
from crystal_studio.app import Studio  # noqa: E402
from crystal_studio.combo import Combo  # noqa: E402
from crystal_studio.screens import Confirm, Form, Picker  # noqa: E402
from crystal_studio.screens.speech import Dialogue  # noqa: E402
from crystal_studio.session import Session  # noqa: E402
from crystal_studio.tabs import MapTabs  # noqa: E402

TestFn = Callable[[], None]
Values = dict[str, str]
#: A screen driven by a test: the app and what presses its keys.
Driven = tuple[Studio, Pilot[Any]]

ADAPTER_NAME = "made_up"
#: The module the adapter's claim asks for the hack of the running test.
TREE_MODULE = "made_up_tree"
CLAIM = f'''\
def claims(root):
    return True


def build_hack(root, files):
    import {TREE_MODULE}
    return {TREE_MODULE}.build_hack(root, files)
'''

TOWN: MapLabel = MapLabel("Town")
TOWN_FILE = "maps/Town.asm"
TOWN_TEXT = "Town:\n"
SENTENCE = "this tree will not do that here"
NPC_REF: Ref = Ref("npc", "first")
SIZE = (120, 45)
PAUSE = 0.2
LOAD_ROUNDS = 200


def need(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def need_equal(actual: object, expected: object, what: str) -> None:
    need(actual == expected, f"{what} is {actual!r}, not {expected!r}")


def need_intents() -> None:
    need(hasattr(Session, "open_form"), "Session.open_form is not built yet")


# --------------------------------------------------------------------------- the made-up tree

def build_field(name: str, field_type: FieldType = FieldType.TEXT, *, default: str = "",
                note: str = "", help: str = "", box: str = "speech") -> Field:
    field_name: FieldName = FieldName(name)
    return Field(field_name, name, field_type, required=False, default=default,
                 note=note, help=help, box=box)


def list_no_fields(values: Values) -> tuple[Field, ...]:
    return ()


def offer_nothing(name: str, typed: str, values: Values) -> list[str]:
    return []


def suggest_nothing(changed: str, values: Values) -> Values:
    return {}


@dataclass
class Scripted:
    """A form that answers as its test says, and keeps what was submitted."""
    fields: Callable[[Values], tuple[Field, ...]] = list_no_fields
    choices: Callable[[str, str, Values], list[str]] = offer_nothing
    suggestions: Callable[[str, Values], Values] = suggest_nothing
    initial: Values = field(default_factory=dict[str, str])
    title: str = "A made-up form"
    sketches: bool = False
    #: Why the edits cannot be computed. "": they can.
    unbuildable: str = ""
    submitted: list[Values] = field(default_factory=list[Values])

    @property
    def initial_values(self) -> dict[FieldName, SourceText]:
        return {FieldName(n): SourceText(v) for n, v in self.initial.items()}

    def list_fields(self, current_values: Values) -> tuple[Field, ...]:
        return self.fields(dict(current_values))

    def list_choices(self, field: str, typed: str,
                     current_values: Values) -> list[SourceText]:
        offered: list[str] = self.choices(field, typed, dict(current_values))
        return [SourceText(choice) for choice in offered]

    def suggest_values(self, changed_field: str,
                       current_values: Values) -> dict[FieldName, SourceText]:
        suggested: Values = self.suggestions(changed_field, dict(current_values))
        return {FieldName(n): SourceText(v) for n, v in suggested.items()}

    def submit(self, current_values: Values) -> MadeUpAction:
        self.submitted.append(dict(current_values))
        return MadeUpAction(self.unbuildable)


@dataclass
class MadeUpAction:
    unbuildable: str

    def describe_change(self) -> str:
        return "a made-up change"

    def compute_edits(self, tree: ParsedTree) -> Result:
        if self.unbuildable:
            raise ActionError(self.unbuildable)
        edit: Edit = Edit(TOWN_FILE, True, "rewrite", new_text=TOWN_TEXT + "; new\n",
                          base=TOWN_TEXT)
        return Result("a made-up change", [edit])


def build_npc_schema(deletable: bool) -> EntitySchema:
    fields: tuple[Field, ...] = (build_field("y", FieldType.INT),
                                 build_field("x", FieldType.INT))
    return EntitySchema(EntityKind.NPC, fields, has_position=True, deletable=deletable)


def build_text_schema() -> EntitySchema:
    fields: tuple[Field, ...] = (build_field("label", FieldType.FIXED),
                                 build_field("text", FieldType.LINES))
    return EntitySchema(EntityKind.TEXT, fields, has_position=False, deletable=False)


def build_blocks() -> Blocks:
    black = (0, 0, 0)
    return Blocks(blocks=bytes(16), height=4, width=4,
                  swatches=((black, black, black, black),), label=TOWN)


@dataclass
class MadeUpTree:
    """The hack of one test: one map, one NPC, and the form every intent opens."""
    form: Scripted = field(default_factory=Scripted)
    refusal: str = ""
    deletable: bool = True
    writable: bool = True
    texts: list[Entity] = field(default_factory=list[Entity])
    #: Why a change cannot be drawn. "": it can.
    undrawable: str = ""
    opened: list[Intent] = field(default_factory=list[Intent])
    measured_boxes: list[str] = field(default_factory=list[str])

    def build_hack(self, root: Path, files: ParsedTree) -> Hack:
        # Both roles are played only as far as these tests reach.
        made_up: Any = self
        writes: Any = made_up if self.writable else None
        return Hack(ADAPTER_NAME, made_up, writes=writes, measures=True)

    # -- the reader -----------------------------------------------------------
    def list_maps(self) -> dict[MapLabel, MapConst]:
        return {TOWN: MapConst("TOWN")}

    def list_schemas(self) -> tuple[EntitySchema, ...]:
        schemas: tuple[EntitySchema, ...] = (build_npc_schema(self.deletable),)
        return schemas + ((build_text_schema(),) if self.texts else ())

    def list_entities(self, map: MapLabel, kind: EntityKind) -> list[Entity]:
        if kind == EntityKind.TEXT:
            return self.texts
        values: dict[FieldName, SourceText] = {FieldName("y"): SourceText("1"),
                                               FieldName("x"): SourceText("1")}
        return [Entity(EntityKind.NPC, NPC_REF, values)]

    def read_blocks(self, map: MapLabel) -> Blocks:
        return build_blocks()

    def measure(self, text: str, box: str = "speech") -> TextPreview:
        self.measured_boxes.append(box)
        return TextPreview(box, 18, [])

    def sketch(self, action: object) -> Blocks:
        if self.undrawable:
            raise ActionError(self.undrawable)
        return build_blocks()

    # -- the writer -----------------------------------------------------------
    def open_form(self, intent: Intent) -> Scripted:
        self.opened.append(intent)
        if self.refusal:
            raise Refused(self.refusal)
        return self.form

    def warm(self) -> None:
        pass

    def forget(self) -> None:
        pass


# --------------------------------------------------------------------------- driving it

async def wait_for_map(app: Studio, pilot: Pilot[Any]) -> None:
    loading: Any = app
    for _ in range(LOAD_ROUNDS):
        await pilot.pause(0.02)
        if loading._data is not None:
            await pilot.pause(PAUSE)
            return
    raise AssertionError("no map ever loaded")


@asynccontextmanager
async def open_studio(tree: MadeUpTree) -> AsyncGenerator[Driven]:
    with tempfile.TemporaryDirectory() as scratch:
        adapter_dir: Path = Path(scratch) / ADAPTER_NAME
        adapter_dir.mkdir()
        (adapter_dir / "claim.py").write_text(CLAIM)
        root: Path = Path(scratch) / "tree"
        (root / "maps").mkdir(parents=True)
        (root / TOWN_FILE).write_text(TOWN_TEXT)
        module: types.ModuleType = types.ModuleType(TREE_MODULE)
        setattr(module, "build_hack", tree.build_hack)
        sys.modules[TREE_MODULE] = module
        app: Studio = Studio(root, adapter_dir, adapter=ADAPTER_NAME)
        async with app.run_test(size=SIZE) as pilot:
            await wait_for_map(app, pilot)
            yield app, pilot


async def highlight_row(app: Studio, pilot: Pilot[Any], tab: str, row: int) -> None:
    """Stand on a row of a tab; a negative row counts from the foot."""
    panes: TabbedContent = app.query_one(MapTabs).query_one(TabbedContent)
    panes.active = f"pane-{tab}"
    await pilot.pause(PAUSE)
    pane: Any = panes.get_pane(f"pane-{tab}")
    table: DataTable[Any] = pane.query_one(DataTable)
    table.focus()
    await pilot.pause(PAUSE)
    table.move_cursor(row=row % table.row_count)
    await pilot.pause(PAUSE)


async def press(pilot: Pilot[Any], key: str) -> None:
    await pilot.press(key)
    await pilot.pause(PAUSE)


async def open_add_form(app: Studio, pilot: Pilot[Any], tab: str = "npcs") -> Any:
    await highlight_row(app, pilot, tab, -1)
    await press(pilot, "enter")
    need(isinstance(app.screen, Form), f"the add row of {tab} opened {app.screen!r}")
    return app.screen


def find_box(screen: Any, name: str) -> Input:
    found: Any = screen.query(f"#field-{name}")
    need(len(found) == 1, f"there is no box for {name}")
    return found.first()


def find_pick_box(screen: Any, name: str) -> Combo:
    box: Input = find_box(screen, name)
    need(isinstance(box, Combo), f"{name} has a {type(box).__name__}, not a pick list")
    assert isinstance(box, Combo)
    return box


async def type_into(screen: Any, pilot: Pilot[Any], name: str, value: str) -> None:
    box: Input = find_box(screen, name)
    box.focus()
    await pilot.pause(PAUSE)
    box.value = value
    await pilot.pause(PAUSE)


async def submit(screen: Any, app: Studio, pilot: Pilot[Any]) -> None:
    screen.action_submit()
    await pilot.pause(PAUSE)
    need(isinstance(app.screen, Confirm),
         f"submitting showed {app.screen!r}: {screen.error}")


def list_shown_lines(screen: Any) -> list[str]:
    """Every line of words the screen shows, boxes aside."""
    shown: Any = screen.query(Static)
    return [str(line.render()) for line in shown if line.display]


def list_notices(app: Studio) -> list[str]:
    notified: Any = app
    return [str(notice.message) for notice in notified._notifications]


def is_offered(app: Studio, action: str) -> bool | None:
    keys: Any = app
    return keys.check_action(action, ())


def list_shown(box: Combo, typed: str = "") -> list[str]:
    listing: Any = box
    return cast("list[str]", listing.matches(typed))


def drive(steps: Coroutine[Any, Any, None]) -> None:
    asyncio.run(steps)


# --------------------------------------------------------------------------- what a gesture opens

def test_each_gesture_opens_its_intent() -> None:
    need_intents()
    tree: MadeUpTree = MadeUpTree()

    async def steps() -> None:
        async with open_studio(tree) as (app, pilot):
            await open_add_form(app, pilot)
            await press(pilot, "escape")
            await highlight_row(app, pilot, "npcs", 0)
            await press(pilot, "e")
            await press(pilot, "escape")
            await press(pilot, "d")
            await press(pilot, "escape")
            await press(pilot, "s")
            await press(pilot, "escape")
            await press(pilot, "a")
            need_equal(tree.opened, [
                AddEntity(TOWN, EntityKind.NPC), EditEntity(TOWN, NPC_REF),
                DeleteEntity(TOWN, NPC_REF), ResizeMap(TOWN),
                AddEntity(TOWN, EntityKind.MAP)], "the intents opened")

    drive(steps())


def test_the_map_keys_are_offered_without_opening_a_form() -> None:
    need_intents()
    tree: MadeUpTree = MadeUpTree(refusal=SENTENCE)

    async def steps() -> None:
        async with open_studio(tree) as (app, _):
            offered: list[bool | None] = [is_offered(app, "add_map"),
                                          is_offered(app, "resize")]
            need_equal(offered, [True, True], "a and s on a tree with writes")
            need_equal(tree.opened, [], "the forms built to draw the footer")

    drive(steps())


def test_a_read_only_tree_offers_no_map_keys() -> None:
    need_intents()
    tree: MadeUpTree = MadeUpTree(writable=False)

    async def steps() -> None:
        async with open_studio(tree) as (app, _):
            offered: list[bool | None] = [is_offered(app, "add_map"),
                                          is_offered(app, "resize")]
            need_equal(offered, [None, None], "a and s on a read-only tree")

    drive(steps())


def test_a_row_of_a_kind_that_cannot_be_deleted_offers_no_delete() -> None:
    need_intents()
    tree: MadeUpTree = MadeUpTree(deletable=False)

    async def steps() -> None:
        async with open_studio(tree) as (app, pilot):
            await highlight_row(app, pilot, "npcs", 0)
            need_equal(is_offered(app, "edit"), True, "e on the row")
            need_equal(is_offered(app, "delete"), None, "d on the row")
            await press(pilot, "d")
            need_equal(tree.opened, [], "what d opened")

    drive(steps())


def check_refusal_is_shown(row: int, key: str) -> None:
    need_intents()
    tree: MadeUpTree = MadeUpTree(refusal=SENTENCE)

    async def steps() -> None:
        async with open_studio(tree) as (app, pilot):
            await highlight_row(app, pilot, "npcs", row)
            await press(pilot, key)
            need(SENTENCE in list_notices(app), f"the notices are {list_notices(app)}")
            need(len(app.screen_stack) == 1, f"a refused {key} opened {app.screen!r}")

    drive(steps())


def test_a_refused_add_shows_the_adapters_sentence() -> None:
    check_refusal_is_shown(-1, "enter")


def test_a_refused_edit_shows_the_adapters_sentence() -> None:
    check_refusal_is_shown(0, "e")


def test_a_refused_delete_shows_the_adapters_sentence() -> None:
    check_refusal_is_shown(0, "d")


def test_a_refused_new_map_shows_the_adapters_sentence() -> None:
    check_refusal_is_shown(0, "a")


def test_a_refused_resize_shows_the_adapters_sentence() -> None:
    check_refusal_is_shown(0, "s")


def test_a_delete_submits_the_opening_values_and_shows_the_change() -> None:
    need_intents()
    tree: MadeUpTree = MadeUpTree(Scripted(initial={"token": "7"}))

    async def steps() -> None:
        async with open_studio(tree) as (app, pilot):
            await highlight_row(app, pilot, "npcs", 0)
            await press(pilot, "d")
            need(isinstance(app.screen, Confirm), f"d showed {app.screen!r}")
            need_equal(tree.form.submitted, [{"token": "7"}], "what was submitted")
            need_equal((app.session.root / TOWN_FILE).read_text(), TOWN_TEXT,
                       "the file before agreeing")

    drive(steps())


def test_a_delete_that_cannot_be_computed_says_why() -> None:
    need_intents()
    tree: MadeUpTree = MadeUpTree(Scripted(unbuildable=SENTENCE))

    async def steps() -> None:
        async with open_studio(tree) as (app, pilot):
            await highlight_row(app, pilot, "npcs", 0)
            await press(pilot, "d")
            need(SENTENCE in list_notices(app), f"the notices are {list_notices(app)}")

    drive(steps())


def test_picking_a_text_edits_it() -> None:
    need_intents()
    ref: Ref = Ref("text", ("TownSign", "TownSign", 3))
    values: dict[FieldName, SourceText] = {
        FieldName("label"): SourceText("TownSign"),
        FieldName("text"): SourceText("\n\n" + "a" * 40 + "bcd\nmore")}
    tree: MadeUpTree = MadeUpTree(texts=[Entity(EntityKind.TEXT, ref, values)])

    async def steps() -> None:
        async with open_studio(tree) as (app, pilot):
            await press(pilot, "t")
            need(isinstance(app.screen, Picker), f"t showed {app.screen!r}")
            rows: OptionList = app.screen.query_one(OptionList)
            shown: str = str(rows.get_option_at_index(0).prompt)
            need_equal(shown, "TownSign  " + "a" * 40, "the row")
            await press(pilot, "enter")
            need_equal(tree.opened, [EditEntity(TOWN, ref)], "the intents opened")
            need(isinstance(app.screen, Form), f"the pick showed {app.screen!r}")

    drive(steps())


# --------------------------------------------------------------------------- what a form shows and submits

def list_name_kind_and_label(values: Values) -> tuple[Field, ...]:
    return (build_field("name"), build_field("kind", FieldType.CHOICE, default="ball"),
            build_field("label", FieldType.FIXED))


def test_opening_values_are_submitted_whether_or_not_a_box_shows_them() -> None:
    need_intents()
    initial: Values = {"name": "Ann", "label": "TownSign", "at": "12"}
    tree: MadeUpTree = MadeUpTree(Scripted(list_name_kind_and_label, initial=initial))

    async def steps() -> None:
        async with open_studio(tree) as (app, pilot):
            screen: Any = await open_add_form(app, pilot)
            need_equal(find_box(screen, "name").value, "Ann", "the name box")
            need_equal(len(screen.query("#field-label")), 0, "boxes for the fixed field")
            await submit(screen, app, pilot)
            sent: Values = tree.form.submitted[-1]
            need_equal({n: sent.get(n) for n in initial}, initial, "what was submitted")

    drive(steps())


def test_a_field_that_cannot_be_typed_in_shows_its_value() -> None:
    need_intents()
    form: Scripted = Scripted(list_name_kind_and_label, initial={"label": "TownSign"})

    async def steps() -> None:
        async with open_studio(MadeUpTree(form)) as (app, pilot):
            screen: Any = await open_add_form(app, pilot)
            lines: list[str] = list_shown_lines(screen)
            need(any("TownSign" in line for line in lines), f"the form shows {lines}")

    drive(steps())


def test_a_fields_help_line_is_shown() -> None:
    need_intents()
    form: Scripted = Scripted(
        lambda _: (build_field("name", help="as the sign spells it"),))

    async def steps() -> None:
        async with open_studio(MadeUpTree(form)) as (app, pilot):
            screen: Any = await open_add_form(app, pilot)
            lines: list[str] = list_shown_lines(screen)
            need("as the sign spells it" in lines, f"the form shows {lines}")

    drive(steps())


def test_an_untouched_box_submits_its_default() -> None:
    need_intents()
    tree: MadeUpTree = MadeUpTree(Scripted(list_name_kind_and_label))

    async def steps() -> None:
        async with open_studio(tree) as (app, pilot):
            screen: Any = await open_add_form(app, pilot)
            await submit(screen, app, pilot)
            need_equal(tree.form.submitted[-1].get("kind"), "ball", "the kind submitted")

    drive(steps())


def test_the_title_and_the_preview_map_button_are_the_forms() -> None:
    need_intents()

    async def steps(sketches: bool) -> None:
        form: Scripted = Scripted(title="Plant a tree", sketches=sketches)
        async with open_studio(MadeUpTree(form)) as (app, pilot):
            screen: Any = await open_add_form(app, pilot)
            title: str = str(screen.query_one("#form-title", Static).render())
            need_equal(title, "Plant a tree", "the title")
            buttons: list[str | None] = [b.id for b in screen.query(Button)]
            need_equal("draw" in buttons, sketches, "whether there is a draw button")

    for sketches in (True, False):
        drive(steps(sketches))


def test_a_draft_comes_back_over_the_opening_values() -> None:
    need_intents()
    form: Scripted = Scripted(lambda _: (build_field("name"),), sketches=True,
                              initial={"name": "opening", "at": "12"})
    tree: MadeUpTree = MadeUpTree(form)

    async def steps() -> None:
        async with open_studio(tree) as (app, pilot):
            await press(pilot, "a")
            screen: Any = app.screen
            need(isinstance(screen, Form), f"a showed {screen!r}")
            await type_into(screen, pilot, "name", "typed")
            screen.action_draw()
            await pilot.pause(PAUSE)
            need(len(app.screen_stack) == 1, f"drawing left {app.screen!r} up")
            await press(pilot, "a")
            reopened: Any = app.screen
            need_equal(find_box(reopened, "name").value, "typed", "the name box")
            await submit(reopened, app, pilot)
            sent: Values = tree.form.submitted[-1]
            need_equal((sent.get("name"), sent.get("at")), ("typed", "12"),
                       "what was submitted")

    drive(steps())


def test_a_drawing_that_is_refused_says_why_and_keeps_the_form() -> None:
    need_intents()
    form: Scripted = Scripted(lambda _: (build_field("name"),), sketches=True)
    tree: MadeUpTree = MadeUpTree(form, undrawable=SENTENCE)

    async def steps() -> None:
        async with open_studio(tree) as (app, pilot):
            screen: Any = await open_add_form(app, pilot)
            screen.action_draw()
            await pilot.pause(PAUSE)
            need(app.screen is screen, f"the form left for {app.screen!r}")
            need_equal(screen.error, SENTENCE, "the error")
            need(SENTENCE in list_shown_lines(screen), "the sentence is not shown")

    drive(steps())


def test_a_submit_that_cannot_be_computed_keeps_the_form() -> None:
    need_intents()
    form: Scripted = Scripted(lambda _: (build_field("name"),), unbuildable=SENTENCE)

    async def steps() -> None:
        async with open_studio(MadeUpTree(form)) as (app, pilot):
            screen: Any = await open_add_form(app, pilot)
            await type_into(screen, pilot, "name", "typed")
            screen.action_submit()
            await pilot.pause(PAUSE)
            need(app.screen is screen, f"the form left for {app.screen!r}")
            need_equal(screen.error, SENTENCE, "the error")
            need_equal(find_box(screen, "name").value, "typed", "the name box")

    drive(steps())


def test_dialogue_is_measured_against_the_fields_box() -> None:
    need_intents()
    form: Scripted = Scripted(
        lambda _: (build_field("text", FieldType.LINES, box="sign"),),
        initial={"text": "TOWN"})
    tree: MadeUpTree = MadeUpTree(form)

    async def steps() -> None:
        async with open_studio(tree) as (app, pilot):
            screen: Any = await open_add_form(app, pilot)
            need_equal(screen.query_one("#field-text", Dialogue).text, "TOWN", "the words")
            need(bool(tree.measured_boxes), "nothing was measured")
            need_equal(set(tree.measured_boxes), {"sign"}, "the boxes measured against")

    drive(steps())


# --------------------------------------------------------------------------- suggestions

def list_kind_item_and_count(values: Values) -> tuple[Field, ...]:
    return (build_field("kind"), build_field("item", default="POTION"),
            build_field("count"))


def suggest_berries(changed: str, values: Values) -> Values:
    return {"item": "BERRY", "count": "2"} if changed == "kind" else {}


def test_a_suggestion_fills_only_the_boxes_you_have_not_typed_in() -> None:
    need_intents()
    form: Scripted = Scripted(list_kind_item_and_count, suggestions=suggest_berries)
    tree: MadeUpTree = MadeUpTree(form)

    async def steps() -> None:
        async with open_studio(tree) as (app, pilot):
            screen: Any = await open_add_form(app, pilot)
            await type_into(screen, pilot, "count", "9")
            await type_into(screen, pilot, "kind", "tree")
            shown: tuple[str, str] = (find_box(screen, "item").value,
                                      find_box(screen, "count").value)
            need_equal(shown, ("BERRY", "9"), "the item and count boxes")
            await submit(screen, app, pilot)
            sent: Values = tree.form.submitted[-1]
            need_equal((sent.get("item"), sent.get("count")), ("BERRY", "9"),
                       "what was submitted")

    drive(steps())


def test_a_suggestion_replaces_an_opening_value_you_have_not_typed_over() -> None:
    need_intents()
    form: Scripted = Scripted(list_kind_item_and_count, suggestions=suggest_berries,
                              initial={"item": "POTION", "count": "1"})
    tree: MadeUpTree = MadeUpTree(form)

    async def steps() -> None:
        async with open_studio(tree) as (app, pilot):
            screen: Any = await open_add_form(app, pilot)
            await type_into(screen, pilot, "kind", "tree")
            shown: tuple[str, str] = (find_box(screen, "item").value,
                                      find_box(screen, "count").value)
            need_equal(shown, ("BERRY", "2"), "the item and count boxes")
            await submit(screen, app, pilot)
            sent: Values = tree.form.submitted[-1]
            need_equal((sent.get("item"), sent.get("count")), ("BERRY", "2"),
                       "what was submitted")

    drive(steps())


def list_fruit_of_a_tree(values: Values) -> tuple[Field, ...]:
    fruit: tuple[Field, ...] = (build_field("fruit"),) if values.get("kind") == "tree" else ()
    return (build_field("kind"), *fruit)


def test_a_suggestion_reaches_a_box_that_was_not_there_yet() -> None:
    need_intents()
    form: Scripted = Scripted(
        list_fruit_of_a_tree,
        suggestions=lambda changed, _: {"fruit": "BERRY"} if changed == "kind" else {})

    async def steps() -> None:
        async with open_studio(MadeUpTree(form)) as (app, pilot):
            screen: Any = await open_add_form(app, pilot)
            await type_into(screen, pilot, "kind", "tree")
            need_equal(find_box(screen, "fruit").value, "BERRY", "the fruit box")

    drive(steps())


# --------------------------------------------------------------------------- pick lists

def test_a_pick_list_is_asked_again_when_it_opens() -> None:
    need_intents()
    on_offer: list[str] = ["ALPHA"]
    def offer_on_offer(name: str, typed: str, values: Values) -> list[str]:
        return list(on_offer)

    form: Scripted = Scripted(lambda _: (build_field("item", FieldType.CHOICE),),
                              choices=offer_on_offer)

    async def steps() -> None:
        async with open_studio(MadeUpTree(form)) as (app, pilot):
            screen: Any = await open_add_form(app, pilot)
            box: Combo = find_pick_box(screen, "item")
            box.focus()
            await pilot.pause(PAUSE)
            await press(pilot, "down")
            need_equal(list_shown(box), ["ALPHA"], "the first offer")
            await press(pilot, "escape")
            on_offer[:] = ["BETA"]
            await press(pilot, "down")
            await press(pilot, "enter")
            need_equal(box.value, "BETA", "what the reopened list gave")

    drive(steps())


def test_a_pick_list_is_asked_with_what_is_typed() -> None:
    need_intents()
    form: Scripted = Scripted(lambda _: (build_field("item", FieldType.CHOICE),),
                              choices=lambda name, typed, values: [f"{typed}_NEW"])

    async def steps() -> None:
        async with open_studio(MadeUpTree(form)) as (app, pilot):
            screen: Any = await open_add_form(app, pilot)
            box: Combo = find_pick_box(screen, "item")
            await type_into(screen, pilot, "item", "ab")
            need_equal(list_shown(box, box.value), ["ab_NEW"], "the offer")

    drive(steps())


def list_class_and_party(values: Values) -> tuple[Field, ...]:
    return (build_field("cls"), build_field("party", FieldType.CHOICE))


def offer_parties(name: str, typed: str, values: Values) -> list[str]:
    return ["1"] if values.get("cls") == "LASS" else []


def test_a_pick_field_keeps_its_list_while_it_offers_nothing() -> None:
    need_intents()
    form: Scripted = Scripted(list_class_and_party, choices=offer_parties)

    async def steps() -> None:
        async with open_studio(MadeUpTree(form)) as (app, pilot):
            screen: Any = await open_add_form(app, pilot)
            party: Combo = find_pick_box(screen, "party")
            need_equal(party.placeholder, "", "the placeholder")
            need_equal(list_shown(party), [], "the offer")
            await type_into(screen, pilot, "cls", "LASS")
            need_equal(list_shown(find_pick_box(screen, "party")), ["1"],
                       "the offer once there is a class")

    drive(steps())


# --------------------------------------------------------------------------- a form that changes

def test_no_list_is_asked_for_a_field_that_left() -> None:
    need_intents()
    asked: list[str] = []

    def list_by_kind(values: Values) -> tuple[Field, ...]:
        if values.get("kind") == "tree":
            return (build_field("kind"), build_field("fruit", FieldType.CHOICE))
        return (build_field("kind"), build_field("item", FieldType.CHOICE))

    def offer(name: str, typed: str, values: Values) -> list[str]:
        asked.append(name)
        return [name.upper()]

    form: Scripted = Scripted(list_by_kind, choices=offer)

    async def steps() -> None:
        async with open_studio(MadeUpTree(form)) as (app, pilot):
            screen: Any = await open_add_form(app, pilot)
            item: Combo = find_pick_box(screen, "item")
            item.focus()
            await pilot.pause(PAUSE)
            await press(pilot, "down")
            await press(pilot, "escape")
            kind: Input = find_box(screen, "kind")
            kind.focus()
            await pilot.pause(PAUSE)
            asked.clear()
            kind.value = "tree"
            await pilot.pause(PAUSE)
            need_equal(len(screen.query("#field-item")), 0, "item boxes left")
            need_equal(list_shown(find_pick_box(screen, "fruit")), ["FRUIT"], "the offer")
            need_equal(set(asked), {"fruit"}, "the fields asked for after the change")

    drive(steps())


def list_noted_sprite(values: Values) -> tuple[Field, ...]:
    note: str = "worn by nobody" if values.get("cls") == "SKIER" else ""
    return (build_field("cls"), build_field("sprite", note=note))


def test_a_change_that_keeps_the_fields_updates_the_notes_in_place() -> None:
    need_intents()
    form: Scripted = Scripted(list_noted_sprite)

    async def steps() -> None:
        async with open_studio(MadeUpTree(form)) as (app, pilot):
            screen: Any = await open_add_form(app, pilot)
            sprite: Input = find_box(screen, "sprite")
            need_equal(len(screen.query("#note-sprite")), 1, "note lines")
            line: Static = screen.query_one("#note-sprite", Static)
            need(not line.display, "an empty note takes a line")
            await type_into(screen, pilot, "cls", "SKIER")
            need(find_box(screen, "sprite") is sprite, "the sprite box was rebuilt")
            need_equal((line.display, str(line.render())), (True, "worn by nobody"),
                       "the note")
            need(app.focused is find_box(screen, "cls"), f"the focus is on {app.focused!r}")
            await type_into(screen, pilot, "cls", "LASS")
            need(not line.display, "the note stayed once it was empty")

    drive(steps())


def list_noted_fruit_of_no_kind(values: Values) -> tuple[Field, ...]:
    """An emptied box reports no change when it is built again, so nothing but the
    rebuild itself shows the note."""
    fruit: tuple[Field, ...] = ((build_field("fruit", note="grows back"),)
                                if values.get("kind") == "" else ())
    return (build_field("kind"), *fruit)


def test_a_field_that_a_change_brings_in_comes_with_its_note() -> None:
    need_intents()
    form: Scripted = Scripted(list_noted_fruit_of_no_kind, initial={"kind": "ball"})

    async def steps() -> None:
        async with open_studio(MadeUpTree(form)) as (app, pilot):
            screen: Any = await open_add_form(app, pilot)
            await type_into(screen, pilot, "kind", "")
            need_equal(len(screen.query("#note-fruit")), 1, "note lines")
            line: Static = screen.query_one("#note-fruit", Static)
            need_equal((line.display, str(line.render())), (True, "grows back"),
                       "the note")

    drive(steps())


def list_kind_and_words(values: Values) -> tuple[Field, ...]:
    return (build_field("kind"), build_field("words", FieldType.LINES))


def suggest_words(changed: str, values: Values) -> Values:
    return {"words": "SAID"} if changed == "kind" else {}


def test_a_suggestion_reaches_a_dialogue_box() -> None:
    need_intents()
    form: Scripted = Scripted(list_kind_and_words, suggestions=suggest_words)

    tree: MadeUpTree = MadeUpTree(form)

    async def steps() -> None:
        async with open_studio(tree) as (app, pilot):
            screen: Any = await open_add_form(app, pilot)
            await type_into(screen, pilot, "kind", "x")
            words: Dialogue = screen.query_one("#field-words", Dialogue)
            need_equal(words.text, "SAID", "the words")

    scenario: Coroutine[Any, Any, None] = steps()
    drive(scenario)


def test_a_suggestion_never_replaces_typed_dialogue() -> None:
    need_intents()
    form: Scripted = Scripted(list_kind_and_words, suggestions=suggest_words)

    tree: MadeUpTree = MadeUpTree(form)

    async def steps() -> None:
        async with open_studio(tree) as (app, pilot):
            screen: Any = await open_add_form(app, pilot)
            words: Dialogue = screen.query_one("#field-words", Dialogue)
            words.focus()
            await pilot.pause(PAUSE)
            words.text = "MINE"
            await pilot.pause(PAUSE)
            await type_into(screen, pilot, "kind", "x")
            need_equal(words.text, "MINE", "the words")

    scenario: Coroutine[Any, Any, None] = steps()
    drive(scenario)


def list_fruit_of_no_kind(values: Values) -> tuple[Field, ...]:
    """An emptied box reports no change when it is built again, so a suggestion
    reaches the fruit box only if it was kept until there was one."""
    fruit: tuple[Field, ...] = ((build_field("fruit"),)
                                if values.get("kind") == "" else ())
    return (build_field("kind"), *fruit)


def test_a_suggestion_is_kept_for_a_box_that_is_built_after_it() -> None:
    need_intents()
    form: Scripted = Scripted(
        list_fruit_of_no_kind, initial={"kind": "ball"},
        suggestions=lambda changed, _: {"fruit": "BERRY"} if changed == "kind" else {})

    tree: MadeUpTree = MadeUpTree(form)

    async def steps() -> None:
        async with open_studio(tree) as (app, pilot):
            screen: Any = await open_add_form(app, pilot)
            await type_into(screen, pilot, "kind", "")
            need_equal(find_box(screen, "fruit").value, "BERRY", "the fruit box")

    scenario: Coroutine[Any, Any, None] = steps()
    drive(scenario)


def list_fruit_noted_by_its_default(values: Values) -> tuple[Field, ...]:
    note: str = "grows back" if values.get("fruit") == "BERRY" else ""
    fruit: tuple[Field, ...] = ((build_field("fruit", default="BERRY", note=note),)
                                if values.get("kind") == "" else ())
    return (build_field("kind"), *fruit)


def test_a_field_that_a_change_brings_in_is_described_over_its_own_value() -> None:
    need_intents()
    form: Scripted = Scripted(list_fruit_noted_by_its_default,
                              initial={"kind": "ball"})

    tree: MadeUpTree = MadeUpTree(form)

    async def steps() -> None:
        async with open_studio(tree) as (app, pilot):
            screen: Any = await open_add_form(app, pilot)
            await type_into(screen, pilot, "kind", "")
            line: Static = screen.query_one("#note-fruit", Static)
            need_equal(str(line.render()), "grows back", "the note")

    scenario: Coroutine[Any, Any, None] = steps()
    drive(scenario)


def list_item_unless_a_tree(values: Values) -> tuple[Field, ...]:
    item: tuple[Field, ...] = ((build_field("item", FieldType.CHOICE),)
                               if values.get("kind") != "tree" else ())
    return (build_field("kind"), *item)


def suggest_an_item(changed: str, values: Values) -> Values:
    return {"item": "BERRY"} if changed == "kind" else {}


def test_a_box_that_a_suggestion_filled_and_then_left_asks_for_nothing() -> None:
    need_intents()
    asked: list[tuple[str, str]] = []

    def offer(name: str, typed: str, values: Values) -> list[str]:
        asked.append((name, values.get("kind", "")))
        return ["POTION"]

    form: Scripted = Scripted(list_item_unless_a_tree, choices=offer,
                              suggestions=suggest_an_item)

    tree: MadeUpTree = MadeUpTree(form)

    async def steps() -> None:
        async with open_studio(tree) as (app, pilot):
            screen: Any = await open_add_form(app, pilot)
            await type_into(screen, pilot, "kind", "tree")
            need_equal(len(screen.query("#field-item")), 0, "item boxes left")
            need(("item", "tree") not in asked, f"the lists asked for are {asked}")

    scenario: Coroutine[Any, Any, None] = steps()
    drive(scenario)


def test_the_grey_completion_ignores_the_case_of_what_is_typed() -> None:
    need_intents()

    def list_one_pick(values: Values) -> tuple[Field, ...]:
        return (build_field("item", FieldType.CHOICE),)

    def offer(name: str, typed: str, values: Values) -> list[str]:
        return ["POTION"]

    form: Scripted = Scripted(list_one_pick, choices=offer)

    tree: MadeUpTree = MadeUpTree(form)

    async def steps() -> None:
        async with open_studio(tree) as (app, pilot):
            screen: Any = await open_add_form(app, pilot)
            item: Combo = find_pick_box(screen, "item")
            await type_into(screen, pilot, "item", "Pot")
            item.cursor_position = len(item.value)
            await press(pilot, "right")
            need_equal(item.value, "POTION", "the box once the completion is taken")

    scenario: Coroutine[Any, Any, None] = steps()
    drive(scenario)


# --------------------------------------------------------------------------- the object form

def find_pokecrystal() -> Path:
    root: Path = paths.find_checkout("pokecrystal")
    if not (root / "main.asm").is_file():
        raise FileNotFoundError(f"no pokecrystal checkout at {root}")
    return root


@asynccontextmanager
async def open_object_form() -> AsyncGenerator[tuple[Studio, Pilot[Any], Any]]:
    root: Path = find_pokecrystal()
    need_intents()
    app: Studio = Studio(root, adapter="vanilla")
    async with app.run_test(size=SIZE) as pilot:
        await wait_for_map(app, pilot)
        screen: Any = await open_add_form(app, pilot, "objects")
        yield app, pilot, screen


def test_adding_an_object_opens_one_form_with_a_kind_box() -> None:
    async def steps() -> None:
        async with open_object_form() as (app, pilot, screen):
            need_equal(find_pick_box(screen, "kind").value, "itemball", "the kind box")
            await type_into(screen, pilot, "y", "8")
            await type_into(screen, pilot, "x", "8")
            await submit(screen, app, pilot)

    drive(steps())


def test_an_untyped_item_follows_the_kind_of_object() -> None:
    async def steps() -> None:
        async with open_object_form() as (_, pilot, screen):
            need_equal(find_box(screen, "item").value, "POTION", "a ball's item")
            await type_into(screen, pilot, "kind", "fruittree")
            need_equal(find_box(screen, "item").value, "BERRY", "a fruit tree's item")

    drive(steps())


# --------------------------------------------------------------------------- runner

def collect_tests() -> list[tuple[str, TestFn]]:
    """Every module-level `test_*` function in definition order."""
    return [(name, cast("TestFn", fn)) for name, fn in list(globals().items())
            if name.startswith("test_") and callable(fn)]


def main() -> int:
    unexpected: int = 0
    for name, fn in collect_tests():
        try:
            fn()
        except AssertionError as exc:
            print(f"  FAIL {name}: {exc}")
            unexpected += 1
            continue
        except Exception as exc:
            print(f"  FAIL {name}: {type(exc).__name__}: {exc}")
            unexpected += 1
            continue
        print(f"  ok   {name}")
    print(f"\n{'FAILURES: ' + str(unexpected) if unexpected else 'all ok'}")
    return 1 if unexpected else 0


if __name__ == "__main__":
    exit_code: int = main()
    sys.exit(exit_code)
