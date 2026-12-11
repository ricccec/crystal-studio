#!/usr/bin/env python3
"""What `vanilla/` may and may not hold about polished.

`vanilla/` is the base adapter; polished extends it. Two things follow, and each
is asserted here by reading the package's modules as the interpreter finds them
(never by a path relative to the checkout):

* no module under `vanilla/` imports anything from `polished/`, so the base
  can be read, tested and moved without the derived hack;
* no top-level name in a `vanilla/` module is polished's (a `polished` or
  `_polished` prefix, whatever the case), and `vanilla/polisheditem.py` does not exist.

The base reader's questions are answered through hooks, methods a derived reader
overrides, and the derived hack's reader is a subclass of the base one. Each of
these is asserted over a scratch copy of the pinned pokecrystal tree (the pinned
tree itself is only read), with a test-only subclass that overrides a hook.

The base writer is built the same way: facts a derived hack changes (the folder
the map files live in, the anchor an event block opens on, the warp grammar, the
constant sets) are read-only properties a subclass overrides, and every write
follows them. Each is asserted over scratch trees with a test-only subclass,
and the derived hack's writer is a subclass of the base one.

The family linter is asserted the same way: a context subclass that overrides
the file list, the width reader or the place a map's file lives, over scratch
trees that hold the pinned engine files.

The family player's facts (the ROM names, the environment `make` runs in and
the way a save is loaded) are hooks too: a player subclass overrides them over a
scratch Makefile tree, `make` is replaced by a recorder for the length of one
call, and no game tree is ever built. A hook that is not built yet is an
expected failure: it prints its offenders, and the suite fails the moment one
of them passes."""

from __future__ import annotations

import ast
import importlib
import importlib.machinery
import importlib.util
import inspect
import pkgutil
import re
import shutil
import sys
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from types import ModuleType
from typing import Any, cast

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))

from pret_toolkit.asmedit import regions  # noqa: E402
from pret_toolkit.asmedit.mapresize import Standing  # noqa: E402
from pret_toolkit.asmedit.warpdel import WarpGrammar  # noqa: E402
from pret_toolkit.shared import caches, make, paths  # noqa: E402
from pret_toolkit.shared.constants import ConstSet, read_set  # noqa: E402
import crystal_studio_api as contract  # noqa: E402
import crystal_studio_hacks  # noqa: E402
from crystal_studio_hacks.polished import actions as polished_actions  # noqa: E402
from crystal_studio_hacks.polished import claim as polished_claim  # noqa: E402
from crystal_studio_hacks.polished import lint as polished_lint  # noqa: E402
from crystal_studio_hacks.polished import metrics as polished_metrics  # noqa: E402
from crystal_studio_hacks.polished import play as polished_play  # noqa: E402
from crystal_studio_hacks.polished import read as polished_read  # noqa: E402
from crystal_studio_hacks.polished import write as polished_write  # noqa: E402
from crystal_studio_hacks.vanilla import actions as vanilla_actions  # noqa: E402
from crystal_studio_hacks.vanilla import newmap as vanilla_newmap  # noqa: E402
from crystal_studio_hacks.vanilla import play as vanilla_play  # noqa: E402
from crystal_studio_hacks.vanilla import resize as vanilla_resize  # noqa: E402
from crystal_studio_hacks.vanilla import catalog, events, metrics  # noqa: E402
from crystal_studio_hacks.vanilla import read as vanilla_read  # noqa: E402
from crystal_studio_hacks.vanilla import removal  # noqa: E402
from crystal_studio_hacks.vanilla import lint as vanilla_lint  # noqa: E402
from crystal_studio_hacks.vanilla.lint.context import FamilyLintContext  # noqa: E402
from crystal_studio_hacks.vanilla.entry import Entry  # noqa: E402
from crystal_studio_hacks.vanilla.shapes import ObjectShape  # noqa: E402
from crystal_studio_hacks.vanilla import savefile as vanilla_savefile  # noqa: E402
from crystal_studio_hacks.vanilla import write as vanilla_write  # noqa: E402

BASE_PACKAGE = "crystal_studio_hacks.vanilla"
DERIVED_PACKAGE = "crystal_studio_hacks.polished"
POLISHED_PREFIXES = ("polished", "_polished")
MOVED_MODULE = "polisheditem.py"
MIN_BASE_MODULES = 10
STOCK_FOLDER = "maps"
RENAMED_FOLDER = "rooms"
ATTRIBUTES_FILE = "data/maps/attributes.asm"
SCRATCH_LABELS = ("NewBarkTown", "PlayersHouse1F")
SPEECH_BOX = "speech"
MEASURED_TEXT = "Hello."
CALLER_METHODS = ("maps", "parses", "connections", "tables", "texts",
                  "sketch", "wild", "roof")
CHANGED_BORDER = "$07"

# the writer's scratch trees
LABEL = "NewBarkTown"
CONST = "NEW_BARK_TOWN"
BLOCKS_FOLDER = "blocks"
BLOCKS_INDEX = "data/maps/blocks.asm"
HEAD_ANCHOR = "_MapScriptHeader"
TAIL_ANCHOR = "_MapEvents"
FIRST_OBJECT: tuple[str, int] = ("object", 0)
FIRST_WARP: tuple[str, int] = ("warp", 0)
WARP_LED_TO_BY_A_DOOR: tuple[str, int] = ("warp", 1)
MOVED_X = "7"
ADDED_X = "2"
ADDED_Y = "2"
ADDED_ITEM = "POTION"
REWORDED_TAIL = "\nMore."
STARTERS_KIND = "starters"
STARTERS_FILE = "constants/starter_constants.asm"
STARTER_NAMES = ["STARTER_ONE", "STARTER_TWO"]
STARTERS_SET: ConstSet = ConstSet(STARTERS_FILE, "STARTER_")
MAX_FAILURE_WIDTH = 110
SCRATCH_TREE_PATH: re.Pattern[str] = re.compile(r"\S*/tmp[a-z0-9_]{8}/[^/\s']*/")

# the resize and new-map dialects
ROOMS_BLOCK_SUFFIX = "_Rooms"
STOCK_BLOCK_SUFFIX = "_Blocks"
GRID_EXTENSION = ".blk"
GRID_LABEL = "Foo"
ROWS_SHIFTED = 1
COLUMNS_SHIFTED = 0

# the family linter's hooks
TOO_WIDE_LINE = "1234567890123456789"
WIDENED_TOKEN = "H"
WIDENED_TILES = 40
MISSING_ENGINE_FILE = "constants/not-built-yet.asm"
TEXT_WIDTH_CODE = "text-width"
LINT_LABELS: dict[str, str] = {CONST: LABEL}
OTHER_CONST = "SOMEWHERE_ELSE"

# the player's hooks
STOCK_ROMS: tuple[str, ...] = ("stock.gbc", "stock-alt.gbc")
CUSTOM_ROMS: tuple[str, ...] = ("custom.gbc", "custom-alt.gbc")
STOCK_BUILD_ENVIRONMENT: dict[str, str] = {"RGBDS": ""}
CUSTOM_BUILD_ENVIRONMENT: dict[str, str] = {"RGBDS": "/opt/rgbds-custom"}
CALLER_BUILD_ENVIRONMENT: dict[str, str] = {"RGBDS": "/opt/rgbds-caller"}
MAP_CONSTANTS_FILE = "constants/map_constants.asm"
SCRATCH_MAKEFILE = "roms := \\\n\tstock.gbc \\\n\tstock-alt.gbc\n"
SCRATCH_SAVE_BYTES = b"not a save"
SCRATCH_JOBS = 1


class Tally:
    failed = 0
    still_expected_to_fail = 0


def check(label: str, cond: bool, detail: str = "") -> None:
    print(f"  [{'OK  ' if cond else 'FAIL'}] {label}{f' — {detail}' if detail else ''}")
    if not cond:
        Tally.failed += 1


def expect_failure(label: str, offences: list[str]) -> None:
    """A strict expected failure: red while `offences` is not empty, and a
    failure of the suite the moment it is empty."""
    if offences:
        Tally.still_expected_to_fail += 1
        print(f"  [XFAIL] {label} — {len(offences)} offender(s)")
        for offence in offences:
            print(f"            {offence}")
        return
    Tally.failed += 1
    print(f"  [FAIL ] {label} — XPASS: nothing offends any more; replace the "
          f"expected failure by a plain check()")


def base_package_folders() -> list[Path]:
    spec: importlib.machinery.ModuleSpec | None = importlib.util.find_spec(BASE_PACKAGE)
    assert spec is not None, f"{BASE_PACKAGE} is not importable"
    assert spec.submodule_search_locations is not None, f"{BASE_PACKAGE} is not a package"
    locations: list[str] = list(spec.submodule_search_locations)
    return [Path(folder) for folder in locations]


def base_modules() -> list[Path]:
    modules: list[Path] = []
    for folder in base_package_folders():
        modules.extend(sorted(folder.rglob("*.py")))
    return modules


def dotted_package_of(module: Path, folder: Path) -> str:
    """The package a module's relative imports start from."""
    relative_parts = module.relative_to(folder).parent.parts
    return ".".join((BASE_PACKAGE, *relative_parts))


def imported_modules(node: ast.Import | ast.ImportFrom, package: str) -> list[str]:
    """Absolute dotted names a statement imports, relative imports resolved."""
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    anchor_parts: list[str] = package.split(".")
    if node.level:
        anchor_parts = anchor_parts[: len(anchor_parts) - (node.level - 1)]
        base = ".".join([*anchor_parts, *([node.module] if node.module else [])])
    else:
        base = node.module or ""
    return [base, *(f"{base}.{alias.name}" for alias in node.names)]


def is_derived(dotted: str) -> bool:
    return dotted == DERIVED_PACKAGE or dotted.startswith(DERIVED_PACKAGE + ".")


def find_imports_of_polished() -> list[str]:
    found: list[str] = []
    for folder in base_package_folders():
        for module in sorted(folder.rglob("*.py")):
            package: str = dotted_package_of(module, folder)
            tree: ast.Module = ast.parse(module.read_text(encoding="utf-8"),
                                         filename=str(module))
            for node in ast.walk(tree):
                if not isinstance(node, (ast.Import, ast.ImportFrom)):
                    continue
                if any(is_derived(name) for name in imported_modules(node, package)):
                    found.append(f"{module.relative_to(folder)}:{node.lineno}")
    return found


def top_level_names(tree: ast.Module) -> list[str]:
    names: list[str] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.append(node.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                names.extend(n.id for n in ast.walk(target) if isinstance(n, ast.Name))
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.append(node.target.id)
    return names


def is_polished_name(name: str) -> bool:
    return name.lower().startswith(POLISHED_PREFIXES)


def find_polished_leftovers() -> list[str]:
    found: list[str] = []
    for folder in base_package_folders():
        for module in sorted(folder.rglob("*.py")):
            tree: ast.Module = ast.parse(module.read_text(encoding="utf-8"),
                                         filename=str(module))
            for name in top_level_names(tree):
                if is_polished_name(name):
                    found.append(f"{module.relative_to(folder)}: {name}")
        if (folder / MOVED_MODULE).exists():
            found.append(f"{MOVED_MODULE}: the module itself still exists")
    return found


def test_scan_reaches_the_base_package() -> None:
    modules: list[Path] = base_modules()
    check("the scan sees the base package's modules",
          len(modules) >= MIN_BASE_MODULES, f"{len(modules)} found")
    check("the scan sees a module in a sub-folder",
          any(m.parent.name == "lint" for m in modules))


def test_base_does_not_import_polished() -> None:
    offences: list[str] = find_imports_of_polished()
    check("no module under vanilla/ imports from polished/", not offences,
          ", ".join(offences))


def test_base_holds_no_polished_name() -> None:
    leftovers: list[str] = find_polished_leftovers()
    check("no vanilla/ module holds a polished name or the polished item module",
          not leftovers, ", ".join(leftovers))


# -- the reader's hooks ------------------------------------------------------ #

class RoomsReader(vanilla_read.Reader):
    """A reader of a tree whose map files live under `rooms/`."""

    map_folder = RENAMED_FOLDER


class _Recording:
    """Overrides the hooks that name what the reader asks of the tree, and
    answers each as the stock reader does, after noting it was asked."""

    root: Path

    def __init__(self, root: Path) -> None:
        self.root = root
        self.calls: list[str] = []

    def read_map_tables(self, path: Path) -> contract.MapTables:
        self.calls.append("read_map_tables")
        return events.tables(path)

    def read_attributes(self) -> dict[str, catalog.Attr]:
        self.calls.append("read_attributes")
        return catalog.attrs(self.root)

    def load_text_metrics(self) -> metrics.Metrics:
        self.calls.append("load_text_metrics")
        return metrics.load(self.root)


class CountingReader(_Recording, vanilla_read.Reader):
    """The stock reader, recording each hook it is asked through."""


class CountingMeasuringReader(_Recording, vanilla_read.MeasuringReader):
    """The measuring reader, recording each hook it is asked through."""


def find_pinned_pokecrystal() -> Path:
    root: Path = paths.find_checkout("pokecrystal")
    if not (root / ATTRIBUTES_FILE).exists():
        raise SystemExit(f"FAIL no pokecrystal checkout at {root}: "
                         f"{paths.explain_missing_checkout('pokecrystal')}")
    return root


def copy_scratch_tree(pinned: Path, into: Path, folder: str) -> Path:
    """The catalog file and the scratch maps' files, under `folder`."""
    (into / "data/maps").mkdir(parents=True)
    (into / folder).mkdir()
    shutil.copy(pinned / ATTRIBUTES_FILE, into / ATTRIBUTES_FILE)
    for label in SCRATCH_LABELS:
        shutil.copy(pinned / f"{STOCK_FOLDER}/{label}.asm", into / f"{folder}/{label}.asm")
    return into


def outcome_of(ask: Callable[[], Any]) -> Any:
    """What a question answers, or the refusal it raises, so that a reader
    looking in the wrong folder differs from the stock one by an assertion."""
    try:
        return ask()
    except contract.Unreadable as refusal:
        return f"refused: {refusal}"


def find_disagreements(stock: Any, other: Any, const_of: dict[str, str]) -> list[str]:
    """Every question on every scratch map where `other` differs from `stock`."""
    found: list[str] = []
    for label in SCRATCH_LABELS:
        const: str = const_of[label]
        questions: dict[str, Callable[[Any], Any]] = {
            "parses": lambda r, c=const: r.parses(c),
            "tables": lambda r, n=label: r.tables(n),
            "texts": lambda r, n=label: r.texts(n),
        }
        for name, ask in questions.items():
            if outcome_of(lambda: ask(other)) != outcome_of(lambda: ask(stock)):
                found.append(f"{label}: {name} differs from the stock reader's")
    return found


def test_reader_follows_a_renamed_map_folder() -> None:
    pinned: Path = find_pinned_pokecrystal()
    with tempfile.TemporaryDirectory() as scratch:
        stock_root: Path = copy_scratch_tree(pinned, Path(scratch) / "stock-tree", STOCK_FOLDER)
        rooms_root: Path = copy_scratch_tree(pinned, Path(scratch) / "rooms-tree", RENAMED_FOLDER)
        stock: vanilla_read.Reader = vanilla_read.Reader(stock_root)
        rooms: RoomsReader = RoomsReader(rooms_root)
        const_of: dict[str, str] = {label: const for label, const in stock.maps().items()
                                    if label in SCRATCH_LABELS}
        check("the stock reader reads warps on the stock layout",
              all(stock.tables(label).warps for label in SCRATCH_LABELS))
        check("the stock reader finds the scratch maps' files",
              all(stock.parses(const_of[label]) for label in SCRATCH_LABELS))
        offences: list[str] = find_disagreements(stock, rooms, const_of)
        check("a reader that overrides map_folder reads, parses and finds texts "
              "under the folder it names", not offences, ", ".join(offences))


def read_hook_calls_of(reader: _Recording, ask: Callable[[], Any]) -> list[str]:
    reader.calls.clear()
    ask()
    return list(reader.calls)


def find_unreached_hook(hook: str, reader: _Recording, ask: Callable[[], Any]) -> list[str]:
    calls: list[str] = read_hook_calls_of(reader, ask)
    return [] if hook in calls else [f"{hook} was not called (calls: {calls})"]


def test_every_question_reaches_its_hook() -> None:
    pinned: Path = find_pinned_pokecrystal()
    label, const = SCRATCH_LABELS[0], "NEW_BARK_TOWN"
    plain: CountingReader = CountingReader(pinned)
    measuring: CountingMeasuringReader = CountingMeasuringReader(pinned)
    tables_missed: list[str] = find_unreached_hook(
        "read_map_tables", plain, lambda: plain.tables(label))
    maps_missed: list[str] = find_unreached_hook("read_attributes", plain, plain.maps)
    attributes_missed: list[str] = find_unreached_hook(
        "read_attributes", plain, lambda: plain.attributes(label, const))
    measure_missed: list[str] = find_unreached_hook(
        "load_text_metrics", measuring,
        lambda: measuring.measure(MEASURED_TEXT, SPEECH_BOX))
    check("tables asks read_map_tables for the map's events",
          not tables_missed, ", ".join(tables_missed))
    check("maps asks read_attributes for the catalog",
          not maps_missed, ", ".join(maps_missed))
    check("attributes asks read_attributes for the map's border",
          not attributes_missed, ", ".join(attributes_missed))
    check("measure asks load_text_metrics for the tree's metrics",
          not measure_missed, ", ".join(measure_missed))


def test_polished_readers_derive_from_vanilla_readers() -> None:
    reader_offences: list[str] = [] if issubclass(
        polished_read.Reader, vanilla_read.Reader) else [
        "polished.read.Reader does not subclass vanilla's Reader"]
    measuring_offences: list[str] = [] if issubclass(
        polished_read.MeasuringReader, vanilla_read.MeasuringReader) else [
        "polished.read.MeasuringReader does not subclass vanilla's MeasuringReader"]
    check("polished's Reader is a vanilla Reader",
          not reader_offences, ", ".join(reader_offences))
    check("polished's MeasuringReader is a vanilla MeasuringReader",
          not measuring_offences, ", ".join(measuring_offences))


def test_polished_reader_copies_no_caller_method() -> None:
    copied: list[str] = [f"polished.read.Reader defines {name}"
                         for name in CALLER_METHODS if name in vars(polished_read.Reader)]
    check("polished's Reader overrides hooks and holds no copy of a caller method",
          not copied, ", ".join(copied))


def test_catalog_is_read_again_after_the_caches_clear() -> None:
    with tempfile.TemporaryDirectory() as scratch:
        root: Path = Path(scratch)
        (root / "data/maps").mkdir(parents=True)
        catalog_file: Path = root / ATTRIBUTES_FILE
        catalog_file.write_text("\tmap_attributes NewBarkTown, NEW_BARK_TOWN, $05\n")
        before: str = catalog.attrs(root)["NewBarkTown"].border
        catalog_file.write_text(
            f"\tmap_attributes NewBarkTown, NEW_BARK_TOWN, {CHANGED_BORDER}\n")
        caches.clear()
        after: str = catalog.attrs(root)["NewBarkTown"].border
        check("the catalog the reader read before is the one on disk then", before == "$05")
        check("the catalog is read again once the caches are cleared",
              after == CHANGED_BORDER, f"read {after!r}")


# -- the writer's hooks ------------------------------------------------------ #

ActionFactory = Callable[..., contract.Action]


class RoomsWriter(vanilla_write.Writer):
    """A writer of a tree whose map files live under `rooms/`."""

    @property
    def map_folder(self) -> str:
        return RENAMED_FOLDER


class HeadWriter(vanilla_write.Writer):
    """A writer of a tree whose event block opens the map file."""

    @property
    def event_anchor(self) -> str:
        return HEAD_ANCHOR


class GrammarWriter(vanilla_write.Writer):
    """A writer of a tree that has no way to spell a door to nowhere."""

    @property
    def warp_grammar(self) -> WarpGrammar:
        return WarpGrammar(macros=removal.WARPS.macros, dead_door=None)


class SetsWriter(vanilla_write.Writer):
    """A writer of a tree whose only constant set is the starters."""

    @property
    def choice_sets(self) -> dict[str, ConstSet]:
        return {STARTERS_KIND: STARTERS_SET}


@dataclass(frozen=True)
class Attempt:
    """What an action did when it ran: the files it changed with their new text,
    or the sentence it failed with."""
    failure: str
    edits: tuple[tuple[str, str], ...]

    @property
    def paths(self) -> list[str]:
        return [path for path, _ in self.edits]


def describe_failure(failure: Exception) -> str:
    first_line: str = str(failure).split("\n")[0]
    said: str = f"{type(failure).__name__}: {first_line}"
    shown: str = SCRATCH_TREE_PATH.sub("<tree>/", said)
    return shown[:MAX_FAILURE_WIDTH]


def attempt(ask: Callable[[], contract.Result]) -> Attempt:
    """Run `ask`, turning whatever it raises into a value, so that a writer
    looking in the wrong place differs from the right one by an assertion."""
    try:
        result: contract.Result = ask()
    except Exception as failure:
        return Attempt(describe_failure(failure), ())
    changed: tuple[tuple[str, str], ...] = tuple(
        (edit.path, edit.new_text) for edit in result.edits if edit.changed)
    return Attempt("", changed)


def find_pinned_polishedcrystal() -> Path:
    root: Path = paths.find_checkout("polishedcrystal")
    if not (root / ATTRIBUTES_FILE).exists():
        raise SystemExit(f"FAIL no polishedcrystal checkout at {root}: "
                         f"{paths.explain_missing_checkout('polishedcrystal')}")
    return root


def copy_writer_tree(pinned: Path, into: Path, folder: str) -> Path:
    """What every write to the scratch maps reads: the catalog, the constants,
    one block grid indexed outside the map folder, and the maps' files."""
    (into / "data/maps").mkdir(parents=True)
    (into / folder).mkdir()
    (into / BLOCKS_FOLDER).mkdir()
    shutil.copytree(pinned / "constants", into / "constants")
    shutil.copy(pinned / ATTRIBUTES_FILE, into / ATTRIBUTES_FILE)
    index: str = f'{LABEL}_Blocks:\n\tINCBIN "{BLOCKS_FOLDER}/{LABEL}.blk"\n'
    (into / BLOCKS_INDEX).write_text(index)
    grid: Path = pinned / f"{STOCK_FOLDER}/{LABEL}.blk"
    shutil.copy(grid, into / BLOCKS_FOLDER / grid.name)
    for label in SCRATCH_LABELS:
        shutil.copy(pinned / f"{STOCK_FOLDER}/{label}.asm", into / f"{folder}/{label}.asm")
    return into


def copy_polished_tree(pinned: Path, into: Path) -> Path:
    (into / "data/maps").mkdir(parents=True)
    (into / STOCK_FOLDER).mkdir()
    shutil.copy(pinned / ATTRIBUTES_FILE, into / ATTRIBUTES_FILE)
    for label in SCRATCH_LABELS:
        shutil.copy(pinned / f"{STOCK_FOLDER}/{label}.asm",
                    into / f"{STOCK_FOLDER}/{label}.asm")
    return into


def write_starters_file(root: Path) -> None:
    names: str = "".join(f"\tconst {name}\n" for name in STARTER_NAMES)
    (root / STARTERS_FILE).write_text(f"\tconst_def\n{names}")


# the operations a writer answers, each one run on the scratch map

def edit_object_row(writer: vanilla_write.Writer, root: Path) -> contract.Result:
    row: contract.Ref = contract.Ref("npc", FIRST_OBJECT)
    answer: tuple[type, dict[str, str], dict[str, str]] = writer.editor(
        LABEL, CONST, row, [])
    edit: ActionFactory = cast(ActionFactory, answer[0])
    values: dict[str, str] = {**answer[1], "x": MOVED_X}
    action: contract.Action = edit(CONST, **values)
    return action.run(root)


def delete_object_row(writer: vanilla_write.Writer, root: Path) -> contract.Result:
    row: contract.Ref = contract.Ref("npc", FIRST_OBJECT)
    action: contract.Action = writer.deletion(LABEL, CONST, row)
    return action.run(root)


def delete_warp_row(writer: vanilla_write.Writer, root: Path,
                    handle: tuple[str, int] = FIRST_WARP) -> contract.Result:
    row: contract.Ref = contract.Ref("warp", handle)
    action: contract.Action = writer.deletion(LABEL, CONST, row)
    return action.run(root)


def add_object(writer: vanilla_write.Writer, root: Path) -> contract.Result:
    offered: tuple[Any, ...] = cast(tuple[Any, ...], cast(Any, writer).adders("object"))
    add: ActionFactory = cast(ActionFactory, offered[0])
    action: contract.Action = add(CONST, x=ADDED_X, y=ADDED_Y, item=ADDED_ITEM,
                                  quantity="1")
    return action.run(root)


def reword_text(writer: vanilla_write.Writer, root: Path,
                block: contract.TextRef) -> contract.Result:
    reword: ActionFactory = cast(ActionFactory, writer.form("reword"))
    action: contract.Action = reword(CONST, label=block.label, at=str(block.lineno),
                                     text=block.prose + REWORDED_TAIL)
    return action.run(root)


def resize_map(writer: vanilla_write.Writer, root: Path) -> contract.Result:
    resize: ActionFactory = cast(ActionFactory, writer.form("resize"))
    action: contract.Action = resize(CONST, edge="top", mode="grow", blocks="1")
    return action.run(root)


def first_text_of_scratch_map(pinned: Path) -> contract.TextRef:
    texts: list[contract.TextRef] = vanilla_read.Reader(pinned).texts(LABEL)
    return texts[0]


def run_map_file_operations(writer: vanilla_write.Writer, root: Path,
                            block: contract.TextRef) -> dict[str, Attempt]:
    operations: dict[str, Callable[[], contract.Result]] = {
        "editor of an object row": lambda: edit_object_row(writer, root),
        "deletion of an object entry": lambda: delete_object_row(writer, root),
        "deletion of a warp": lambda: delete_warp_row(writer, root),
        "an object adder": lambda: add_object(writer, root),
        "the reword form": lambda: reword_text(writer, root, block),
        "the resize form": lambda: resize_map(writer, root),
    }
    return {name: attempt(ask) for name, ask in operations.items()}


def find_misplaced_edits(name: str, ran: Attempt, folder: str) -> list[str]:
    """Where `ran` was meant to edit the scratch map and did not."""
    if ran.failure:
        return [f"{name}: {ran.failure}"]
    wanted: str = f"{folder}/{LABEL}.asm"
    found: list[str] = []
    if wanted not in ran.paths:
        found.append(f"{name}: edited {ran.paths}, not {wanted}")
    if folder != STOCK_FOLDER:
        found.extend(f"{name}: edited {path}, in the stock folder"
                     for path in ran.paths if path.startswith(f"{STOCK_FOLDER}/"))
    return found


def find_map_file_offences(writer: vanilla_write.Writer, root: Path, folder: str,
                           block: contract.TextRef) -> list[str]:
    ran: dict[str, Attempt] = run_map_file_operations(writer, root, block)
    found: list[str] = []
    for name, outcome in ran.items():
        misplaced: list[str] = find_misplaced_edits(name, outcome, folder)
        found.extend(misplaced)
    stock_folder: Path = root / STOCK_FOLDER
    if folder != STOCK_FOLDER and stock_folder.exists():
        found.append(f"{STOCK_FOLDER}/ exists in the scratch tree after the runs")
    return found


def test_writer_follows_a_renamed_map_folder() -> None:
    pinned: Path = find_pinned_pokecrystal()
    block: contract.TextRef = first_text_of_scratch_map(pinned)
    with tempfile.TemporaryDirectory() as scratch:
        stock_root: Path = copy_writer_tree(pinned, Path(scratch) / "stock-tree", STOCK_FOLDER)
        rooms_root: Path = copy_writer_tree(pinned, Path(scratch) / "rooms-tree", RENAMED_FOLDER)
        stock: vanilla_write.Writer = vanilla_write.Writer(stock_root)
        rooms: RoomsWriter = RoomsWriter(rooms_root)
        stock_offences: list[str] = find_map_file_offences(stock, stock_root,
                                                           STOCK_FOLDER, block)
        rooms_offences: list[str] = find_map_file_offences(rooms, rooms_root,
                                                           RENAMED_FOLDER, block)
    check("the stock writer edits the file under maps/ for each of the six "
          "operations on the scratch tree", not stock_offences,
          ", ".join(stock_offences))
    check("a writer that overrides map_folder edits the file under the "
          "folder it names, for each of the six operations, and leaves "
          "maps/ absent", not rooms_offences,
          ", ".join(rooms_offences))


# -- the event anchor ------------------------------------------------------- #

def find_differences(name: str, reference: Attempt, other: Attempt) -> list[str]:
    if other.failure:
        return [f"{name}: {other.failure}"]
    if other.edits != reference.edits:
        return [f"{name}: edited {other.paths}, not what polished's writer edits "
                f"({reference.paths}), or with other text"]
    return []


def test_writer_follows_an_overridden_event_anchor() -> None:
    pinned: Path = find_pinned_polishedcrystal()
    with tempfile.TemporaryDirectory() as scratch:
        root: Path = copy_polished_tree(pinned, Path(scratch) / "polished-tree")
        polished: vanilla_write.Writer = cast(
            vanilla_write.Writer, polished_claim.build(root).writes)
        head: HeadWriter = HeadWriter(root)
        stock: vanilla_write.Writer = vanilla_write.Writer(root)
        reference_object: Attempt = attempt(lambda: delete_object_row(polished, root))
        reference_warp: Attempt = attempt(lambda: delete_warp_row(polished, root))
        stock_object: Attempt = attempt(lambda: delete_object_row(stock, root))
        head_object: Attempt = attempt(lambda: delete_object_row(head, root))
        head_warp: Attempt = attempt(lambda: delete_warp_row(head, root))
    check("polished's writer deletes an object entry and a warp on the scratch tree",
          not reference_object.failure and not reference_warp.failure
          and bool(reference_object.edits) and bool(reference_warp.edits),
          f"{reference_object.failure} {reference_warp.failure}")
    check("a writer that opens the event block at the tail refuses the polished file",
          bool(stock_object.failure), f"{stock_object.edits}")
    offences: list[str] = [
        *find_differences("deletion of an object entry", reference_object, head_object),
        *find_differences("deletion of a warp", reference_warp, head_warp)]
    check("a writer that overrides event_anchor edits a polished tree as "
          "polished's writer does", not offences,
          ", ".join(offences))


# -- the warp grammar and the constant sets --------------------------------- #

def test_writer_follows_an_overridden_warp_grammar() -> None:
    pinned: Path = find_pinned_pokecrystal()
    with tempfile.TemporaryDirectory() as scratch:
        root: Path = copy_writer_tree(pinned, Path(scratch) / "scratch-tree", STOCK_FOLDER)
        stock: vanilla_write.Writer = vanilla_write.Writer(root)
        strict: GrammarWriter = GrammarWriter(root)
        allowed: Attempt = attempt(
            lambda: delete_warp_row(stock, root, WARP_LED_TO_BY_A_DOOR))
        asked: Attempt = attempt(
            lambda: delete_warp_row(strict, root, WARP_LED_TO_BY_A_DOOR))
    check("the stock grammar lets a warp that doors lead to go, sending them nowhere",
          not allowed.failure and bool(allowed.edits), allowed.failure)
    offences: list[str] = []
    if not asked.failure.startswith("ActionError"):
        offences.append(f"the deletion {asked.failure or 'ran and edited ' + str(asked.paths)}"
                        f" instead of refusing with an ActionError")
    check("a writer that overrides warp_grammar refuses what its grammar "
          "has no way to spell", not offences,
          ", ".join(offences))


def find_unfollowed_sets(writer: vanilla_write.Writer, root: Path) -> list[str]:
    found: list[str] = []
    offered: list[str] = writer.choices(STARTERS_KIND, ())
    if offered != STARTER_NAMES:
        found.append(f"choices({STARTERS_KIND!r}) answered {offered}, "
                     f"not {STARTER_NAMES}")
    read_set.cache_clear()
    writer.warm()
    misses_after_warm: int = read_set.cache_info().misses
    read_set(root, STARTERS_SET)
    if read_set.cache_info().misses != misses_after_warm:
        found.append("warm did not read the writer's own starters set")
    writer.forget()
    left: int = read_set.cache_info().currsize
    if left:
        found.append(f"forget left {left} set(s) cached")
    return found


def test_writer_follows_overridden_choice_sets() -> None:
    pinned: Path = find_pinned_pokecrystal()
    with tempfile.TemporaryDirectory() as scratch:
        root: Path = copy_writer_tree(pinned, Path(scratch) / "scratch-tree", STOCK_FOLDER)
        write_starters_file(root)
        stock: vanilla_write.Writer = vanilla_write.Writer(root)
        sets: SetsWriter = SetsWriter(root)
        stock_items: list[str] = stock.choices(contract.ITEMS, ())
        stock_starters: list[str] = stock.choices(STARTERS_KIND, ())
        offences: list[str] = find_unfollowed_sets(sets, root)
    check("the stock writer offers the tree's items and knows no starters",
          bool(stock_items) and stock_starters == [],
          f"{len(stock_items)} items, starters {stock_starters}")
    check("a writer that overrides choice_sets answers choices, warm and "
          "forget from its own sets", not offences,
          ", ".join(offences))


# -- polished's writer ------------------------------------------------------ #

def writer_class_of_polished() -> type | None:
    found: object = getattr(polished_write, "Writer", None)
    return found if isinstance(found, type) else None


def find_writer_constructions(source: str) -> list[ast.Call]:
    tree: ast.Module = ast.parse(source)
    return [node for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name) and node.func.id == "Writer"]


def test_polished_writer_derives_from_vanilla_writer() -> None:
    derived: type | None = writer_class_of_polished()
    offences: list[str] = []
    if derived is None:
        offences.append("polished.write has no Writer")
    elif not issubclass(derived, vanilla_write.Writer):
        offences.append("polished.write.Writer does not subclass vanilla's Writer")
    check("polished's Writer is a vanilla Writer", not offences,
          ", ".join(offences))


def test_polished_claim_builds_its_writer_from_the_root_alone() -> None:
    pinned: Path = find_pinned_polishedcrystal()
    source: str = inspect.getsource(polished_claim.build)
    constructions: list[ast.Call] = find_writer_constructions(source)
    offences: list[str] = []
    if not constructions:
        offences.append("claim.build constructs no Writer")
    for call in constructions:
        if len(call.args) != 1 or call.keywords:
            offences.append(f"claim.build:{call.lineno}: Writer(...) takes "
                            f"{len(call.args)} positional and {len(call.keywords)} "
                            f"keyword argument(s), not the root alone")
    derived: type | None = writer_class_of_polished()
    mounted: object = polished_claim.build(pinned).writes
    if derived is None or type(mounted) is not derived:
        offences.append(f"the mounted writer is a {type(mounted).__name__}, "
                        f"not polished.write.Writer")
    check("claim.build mounts polished.write.Writer, built from the root "
          "alone", not offences,
          ", ".join(offences))


# -- the stamp is per instance ---------------------------------------------- #

def test_stamped_forms_do_not_leak_between_writers() -> None:
    pinned: Path = find_pinned_pokecrystal()
    with tempfile.TemporaryDirectory() as scratch:
        stock_root: Path = copy_writer_tree(pinned, Path(scratch) / "stock-tree", STOCK_FOLDER)
        rooms_root: Path = copy_writer_tree(pinned, Path(scratch) / "rooms-tree", RENAMED_FOLDER)
        stock: vanilla_write.Writer = vanilla_write.Writer(stock_root)
        rooms: RoomsWriter = RoomsWriter(rooms_root)
        stock_before: Attempt = attempt(lambda: add_object(stock, stock_root))
        rooms_run: Attempt = attempt(lambda: add_object(rooms, rooms_root))
        stock_after: Attempt = attempt(lambda: add_object(stock, stock_root))
    shared: object = getattr(vanilla_actions.VANILLA_ADDERS["object"][0],
                             "map_folder", STOCK_FOLDER)
    offences: list[str] = [
        *find_misplaced_edits("the writer with map_folder overridden", rooms_run,
                              RENAMED_FOLDER),
        *find_misplaced_edits("the stock writer, built first", stock_before,
                              STOCK_FOLDER),
        *find_misplaced_edits("the stock writer, after the other had run", stock_after,
                              STOCK_FOLDER)]
    if shared != STOCK_FOLDER:
        offences.append(f"the stock adders now carry map_folder {shared!r}")
    check("a writer that overrides map_folder and one that does not stay "
          "independent", not offences,
          ", ".join(offences))

# -- the resize dialect ------------------------------------------------------ #

class RoomsResize(vanilla_resize.FamilyResize):
    """A resize dialect of a tree whose map files live under `rooms/` and whose
    event block opens the map file."""

    def locate_map_file(self, label: str) -> Path:
        return Path(RENAMED_FOLDER) / f"{label}.asm"

    @property
    def event_anchor(self) -> str:
        return HEAD_ANCHOR


@dataclass(frozen=True)
class ResizeObservation:
    """What a resize dialect answers about the scratch map: who stands on it,
    and the edit that moves everything one row down."""
    failure: str
    standing: tuple[Standing, ...]
    moved: int
    edit_path: str
    edit_text: str


def observe_resize(dialect: vanilla_resize.FamilyResize, root: Path) -> ResizeObservation:
    try:
        standing: tuple[Standing, ...] = tuple(dialect.standing(root, LABEL))
        edit, moved = dialect.shift(root, CONST, ROWS_SHIFTED, COLUMNS_SHIFTED)
    except Exception as failure:
        return ResizeObservation(describe_failure(failure), (), 0, "", "")
    return ResizeObservation("", standing, moved, edit.path, edit.new_text)


def find_resize_differences(reference: ResizeObservation, other: ResizeObservation,
                            edited_path: str) -> list[str]:
    if other.failure:
        return [other.failure]
    found: list[str] = []
    if other.standing != reference.standing:
        found.append(f"standing answered {len(other.standing)} thing(s), not the "
                     f"{len(reference.standing)} the same map holds")
    if other.edit_path != edited_path:
        found.append(f"shift edited {other.edit_path!r}, not {edited_path!r}")
    if other.edit_text != reference.edit_text:
        found.append("shift wrote other text than polished's resize does")
    return found


def test_resize_follows_overridden_hooks() -> None:
    polished_pinned: Path = find_pinned_polishedcrystal()
    crystal_pinned: Path = find_pinned_pokecrystal()
    with tempfile.TemporaryDirectory() as scratch:
        stock_root: Path = copy_polished_tree(polished_pinned, Path(scratch) / "stock-tree")
        rooms_root: Path = copy_polished_tree(polished_pinned, Path(scratch) / "rooms-tree")
        (rooms_root / STOCK_FOLDER).rename(rooms_root / RENAMED_FOLDER)
        vanilla_root: Path = copy_writer_tree(crystal_pinned, Path(scratch) / "vanilla-tree",
                                              STOCK_FOLDER)
        polished_writer: vanilla_write.Writer = cast(
            vanilla_write.Writer, polished_claim.build(stock_root).writes)
        reference: ResizeObservation = observe_resize(
            polished_writer.resize_dialect, stock_root)
        stock: ResizeObservation = observe_resize(vanilla_resize.FamilyResize(), vanilla_root)
        rooms: ResizeObservation = observe_resize(RoomsResize(), rooms_root)
    check("polished's resize dialect lists what stands on the scratch map and shifts it",
          not reference.failure and bool(reference.standing) and reference.moved > 0,
          f"{reference.failure} {len(reference.standing)} standing, {reference.moved} moved")
    check("the stock resize dialect lists what stands on the stock scratch map and shifts it",
          not stock.failure and bool(stock.standing) and stock.moved > 0,
          f"{stock.failure} {len(stock.standing)} standing, {stock.moved} moved")
    offences: list[str] = find_resize_differences(
        reference, rooms, f"{RENAMED_FOLDER}/{LABEL}.asm")
    check("a resize dialect that overrides locate_map_file and event_anchor "
          "shifts and lists standing from the file and anchor it names",
          not offences, ", ".join(offences))


# -- the new-map dialect ----------------------------------------------------- #

class RoomsNewMap(vanilla_newmap.FamilyNewMap):
    """A new-map dialect of a tree whose map files and grids live under `rooms/`
    and whose block labels end in `_Rooms`."""

    @property
    def map_folder(self) -> str:
        return RENAMED_FOLDER

    @property
    def block_label_suffix(self) -> str:
        return ROOMS_BLOCK_SUFFIX


def find_newmap_offences(dialect: vanilla_newmap.FamilyNewMap, folder: str,
                         suffix: str, root: Path) -> list[str]:
    grid: str = f"{folder}/{LABEL}{GRID_EXTENSION}"
    found: list[str] = []
    named: str = dialect.blk_name(LABEL, Path(f"{LABEL}{GRID_EXTENSION}"))
    if named != grid:
        found.append(f"blk_name answered {named!r}, not {grid!r}")
    included: list[str] = dialect.script_entry(LABEL)
    wanted_include: list[str] = [f'INCLUDE "{folder}/{LABEL}.asm"']
    if included != wanted_include:
        found.append(f"script_entry answered {included}, not {wanted_include}")
    indexed: list[str] = dialect.blocks_entry(LABEL, grid)
    wanted_index: list[str] = [f"{LABEL}{suffix}:", f'\tINCBIN "{grid}"']
    if indexed != wanted_index:
        found.append(f"blocks_entry answered {indexed}, not {wanted_index}")
    drawn: list[str] | None = vanilla_newmap.offers(root, dialect, contract.BLOCKS)
    wanted_grid: str = str((root / folder / f"{GRID_LABEL}{GRID_EXTENSION}").resolve())
    if drawn is None or wanted_grid not in drawn:
        found.append(f"offers did not list the grid under {folder}/")
    return found


def write_scratch_grid(root: Path, folder: str) -> None:
    (root / folder).mkdir(parents=True)
    (root / folder / f"{GRID_LABEL}{GRID_EXTENSION}").write_bytes(b"\x01")


def test_newmap_follows_overridden_hooks() -> None:
    with tempfile.TemporaryDirectory() as scratch:
        stock_root: Path = Path(scratch) / "stock-tree"
        rooms_root: Path = Path(scratch) / "rooms-tree"
        write_scratch_grid(stock_root, STOCK_FOLDER)
        write_scratch_grid(rooms_root, RENAMED_FOLDER)
        stock_offences: list[str] = find_newmap_offences(
            vanilla_newmap.VANILLA, STOCK_FOLDER, STOCK_BLOCK_SUFFIX, stock_root)
        rooms: RoomsNewMap = RoomsNewMap()
        rooms_offences: list[str] = find_newmap_offences(
            rooms, RENAMED_FOLDER, ROOMS_BLOCK_SUFFIX, rooms_root)
    check("the stock new-map dialect spells blk_name, script_entry and blocks_entry "
          "under maps/ and offers the grids found there", not stock_offences,
          ", ".join(stock_offences))
    check("a new-map dialect that overrides map_folder and block_label_suffix "
          "spells its names and seeks its grids by them", not rooms_offences,
          ", ".join(rooms_offences))


# -- the dialects are built from nothing, and polished's are subclasses ------ #

def find_constructor_parameters(dialect_class: type) -> list[str]:
    names: list[str] = list(inspect.signature(dialect_class).parameters)
    return [f"{dialect_class.__name__}({', '.join(names)}) takes arguments"] if names else []


def find_instances_not_subclassed(writer: vanilla_write.Writer) -> list[str]:
    resize: object = writer.resize_dialect
    newmap_dialect: object = writer.newmap_dialect
    found: list[str] = []
    if type(resize) is vanilla_resize.FamilyResize:
        found.append("polished's resize is a bare FamilyResize built with arguments")
    if type(newmap_dialect) is vanilla_newmap.FamilyNewMap:
        found.append("polished's new-map dialect is a bare FamilyNewMap built with arguments")
    return found


def test_dialects_take_no_arguments_and_polished_subclasses_them() -> None:
    polished_pinned: Path = find_pinned_polishedcrystal()
    crystal_pinned: Path = find_pinned_pokecrystal()
    polished_writer: vanilla_write.Writer = cast(
        vanilla_write.Writer, polished_claim.build(polished_pinned).writes)
    vanilla_writer: vanilla_write.Writer = vanilla_write.Writer(crystal_pinned)
    polished_dialects: list[object] = [polished_writer.resize_dialect,
                                       polished_writer.newmap_dialect]
    vanilla_dialects: list[object] = [vanilla_writer.resize_dialect,
                                      vanilla_writer.newmap_dialect]
    check("polished's mounted dialects are vanilla's dialects",
          isinstance(polished_dialects[0], vanilla_resize.FamilyResize)
          and isinstance(polished_dialects[1], vanilla_newmap.FamilyNewMap))
    check("vanilla's mounted dialects are vanilla's dialects",
          isinstance(vanilla_dialects[0], vanilla_resize.FamilyResize)
          and isinstance(vanilla_dialects[1], vanilla_newmap.FamilyNewMap))
    built_with: list[str] = [*find_constructor_parameters(vanilla_resize.FamilyResize),
                             *find_constructor_parameters(vanilla_newmap.FamilyNewMap)]
    check("FamilyResize and FamilyNewMap are built from nothing", not built_with,
          ", ".join(built_with))
    not_subclassed: list[str] = find_instances_not_subclassed(polished_writer)
    check("polished's resize and new-map dialects are instances of "
          "subclasses of vanilla's", not not_subclassed, ", ".join(not_subclassed))


# -- the head anchor reaches the adders -------------------------------------- #

class HeadObjectWriter(HeadWriter):
    """A writer of a tree whose event block opens the map file and whose
    objects are polished's, so that only the anchor is left to follow."""

    @property
    def object_shape(self) -> ObjectShape:
        return polished_actions.POLISHED_OBJECT

    @property
    def block_layout(self) -> regions.Layout:
        return polished_actions.POLISHED_LAYOUT

    @property
    def extra_adders(self) -> dict[str, tuple[type[Entry], ...]]:
        return polished_actions.POLISHED_EXTRA


def test_adders_follow_an_overridden_event_anchor() -> None:
    pinned: Path = find_pinned_polishedcrystal()
    with tempfile.TemporaryDirectory() as scratch:
        root: Path = copy_polished_tree(pinned, Path(scratch) / "polished-tree")
        shutil.copytree(pinned / "constants", root / "constants")
        polished: vanilla_write.Writer = cast(
            vanilla_write.Writer, polished_claim.build(root).writes)
        head: HeadObjectWriter = HeadObjectWriter(root)
        reference: Attempt = attempt(lambda: add_object(polished, root))
        head_run: Attempt = attempt(lambda: add_object(head, root))
    check("polished's writer adds an object to the scratch map",
          not reference.failure and bool(reference.edits), reference.failure)
    offences: list[str] = find_differences("adding an object", reference, head_run)
    check("a writer that overrides event_anchor adds an object to a polished tree "
          "as polished's writer does", not offences, ", ".join(offences))


# -- one default anchor ----------------------------------------------------- #

def find_sites_of_tail_anchor() -> tuple[list[str], list[str]]:
    """Every string constant equal to the tail anchor in the hacks' modules,
    read through the import. A template or a docstring holds it inside a longer
    string and an f-string is built, so neither is a default."""
    package_path: list[str] = list(crystal_studio_hacks.__path__)
    prefix: str = crystal_studio_hacks.__name__ + "."
    sites: list[str] = []
    scanned: list[str] = []
    for info in pkgutil.walk_packages(package_path, prefix=prefix):
        scanned.append(info.name)
        module: ModuleType = importlib.import_module(info.name)
        source: str = inspect.getsource(module)
        tree: ast.Module = ast.parse(source)
        built: set[int] = {id(part) for node in ast.walk(tree)
                           if isinstance(node, ast.JoinedStr)
                           for part in ast.walk(node)}
        sites.extend(f"{info.name}:{node.lineno}" for node in ast.walk(tree)
                     if isinstance(node, ast.Constant) and node.value == TAIL_ANCHOR
                     and id(node) not in built)
    return sites, scanned


def test_the_tail_anchor_is_spelled_once() -> None:
    sites, scanned = find_sites_of_tail_anchor()
    check("the scan reads the modules of both adapters",
          f"{BASE_PACKAGE}.eventblock" in scanned and f"{DERIVED_PACKAGE}.events" in scanned,
          f"{len(scanned)} modules")
    offences: list[str] = sites if len(sites) != 1 else []
    check(f"{TAIL_ANCHOR!r} is spelled once in the hacks' code, outside "
          f"templates and docs", not offences,
          ", ".join(offences))


# -- the family linter follows its hooks ------------------------------------ #

class WidenedLintContext(FamilyLintContext):
    """A linter whose width reader prints `WIDENED_TOKEN` as many tiles, so a
    line the stock widths fit is one this reader overflows."""

    def load_text_metrics(self) -> metrics.Metrics:
        stock: metrics.Metrics = metrics.load(self.root)
        widths: dict[str, int] = {**stock.width, WIDENED_TOKEN: WIDENED_TILES}
        return replace(stock, width=widths)


class MissingEngineLintContext(FamilyLintContext):
    """A linter whose text engine names a file that is not on disk."""

    @property
    def engine_files(self) -> tuple[str, ...]:
        return (MISSING_ENGINE_FILE,)


class RoomsLintContext(FamilyLintContext):
    """A linter of a tree whose map files live under another folder."""

    def locate_map_file(self, label: str) -> Path:
        return Path(RENAMED_FOLDER) / f"{label}.asm"


def write_lint_map(root: Path, folder: str, line: str) -> None:
    (root / folder).mkdir(exist_ok=True)
    text: str = f'{LABEL}Text:\n\ttext "{line}"\n\tdone\n'
    (root / folder / f"{LABEL}.asm").write_text(text)


def write_lint_tree(pinned: Path, into: Path, folder: str, line: str) -> Path:
    """The engine files the linter measures against, the catalog, and one map
    file under `folder` holding one line of dialogue."""
    shutil.copytree(pinned / "constants", into / "constants")
    (into / "home").mkdir()
    shutil.copy(pinned / "home/text.asm", into / "home/text.asm")
    (into / "data/maps").mkdir(parents=True)
    shutil.copy(pinned / ATTRIBUTES_FILE, into / ATTRIBUTES_FILE)
    write_lint_map(into, folder, line)
    return into


def test_lint_reads_the_widths_its_hook_returns() -> None:
    pinned: Path = find_pinned_pokecrystal()
    with tempfile.TemporaryDirectory() as scratch:
        root: Path = write_lint_tree(pinned, Path(scratch) / "tree", STOCK_FOLDER, MEASURED_TEXT)
        stock_found: list[contract.Diagnostic] = vanilla_lint.build(root).lint()
        stock_width: int | None = metrics.load(root).width.get(WIDENED_TOKEN)
        widened: FamilyLintContext = WidenedLintContext(root, LINT_LABELS)
        found: list[contract.Diagnostic] = widened.lint()
    check("the stock widths fit a short line and give it no findings",
          not stock_found and stock_width is None,
          f"{len(stock_found)} finding(s), {WIDENED_TOKEN!r} width {stock_width}")
    check("a linter that overrides load_text_metrics measures with the widths it returns",
          [d.code for d in found] == [TEXT_WIDTH_CODE],
          f"{len(found)} finding(s) of {MEASURED_TEXT!r} with {WIDENED_TOKEN!r} as "
          f"{WIDENED_TILES} tiles")


def test_lint_is_silent_when_its_engine_files_are_missing() -> None:
    pinned: Path = find_pinned_pokecrystal()
    with tempfile.TemporaryDirectory() as scratch:
        root: Path = write_lint_tree(pinned, Path(scratch) / "tree", STOCK_FOLDER, TOO_WIDE_LINE)
        stock_found: list[contract.Diagnostic] = vanilla_lint.build(root).lint()
        missing: FamilyLintContext = MissingEngineLintContext(root, LINT_LABELS)
        found: list[contract.Diagnostic] = missing.lint()
    check("the stock linter reports the overflow of a line one tile too wide",
          [d.code for d in stock_found] == [TEXT_WIDTH_CODE],
          ", ".join(d.code for d in stock_found))
    check("a linter that overrides engine_files returns nothing while any file it "
          "names is unreadable", not found,
          f"{len(found)} finding(s) with {MISSING_ENGINE_FILE} not on disk")


def find_lint_flow_offences(context: FamilyLintContext, root: Path, folder: str) -> list[str]:
    """Lint a too-wide line, ask who it concerns, fix it on disk and tell the
    context which file changed; every step must name the file under `folder`."""
    file_path: str = f"{folder}/{LABEL}.asm"
    found: list[str] = []
    expected: dict[str, Path] = {CONST: root / file_path}
    if context.map_files != expected:
        found.append(f"map_files is {context.map_files}, not {expected}")
    diagnostics: list[contract.Diagnostic] = context.lint()
    if [d.path for d in diagnostics] != [file_path]:
        found.append(f"lint() findings sit in {[d.path for d in diagnostics]}, "
                     f"not [{file_path!r}]")
        return found
    if not context.mentions(diagnostics[0], CONST):
        found.append(f"mentions() denies the finding in {file_path} is about {CONST}")
    if context.mentions(diagnostics[0], OTHER_CONST):
        found.append(f"mentions() says the finding in {file_path} is about {OTHER_CONST}")
    write_lint_map(root, folder, MEASURED_TEXT)
    context.invalidate([file_path])
    stale: list[contract.Diagnostic] = context.lint()
    if stale:
        found.append(f"lint() still reports {len(stale)} finding(s) after "
                     f"invalidate([{file_path!r}]) and a fix on disk")
    return found


def test_lint_follows_an_overridden_map_file_location() -> None:
    pinned: Path = find_pinned_pokecrystal()
    with tempfile.TemporaryDirectory() as scratch:
        stock_root: Path = write_lint_tree(
            pinned, Path(scratch) / "stock-tree", STOCK_FOLDER, TOO_WIDE_LINE)
        rooms_root: Path = write_lint_tree(
            pinned, Path(scratch) / "rooms-tree", RENAMED_FOLDER, TOO_WIDE_LINE)
        stock_offences: list[str] = find_lint_flow_offences(
            vanilla_lint.build(stock_root), stock_root, STOCK_FOLDER)
        rooms: FamilyLintContext = RoomsLintContext(rooms_root, LINT_LABELS)
        rooms_offences: list[str] = find_lint_flow_offences(rooms, rooms_root, RENAMED_FOLDER)
    check("the stock linter finds, places, attributes and forgets a map's finding "
          "under maps/", not stock_offences, ", ".join(stock_offences))
    check("a linter that overrides locate_map_file reads, reports, attributes "
          "and invalidates a map's file where it says", not rooms_offences,
          ", ".join(rooms_offences))


def test_polished_lint_is_a_subclass_of_the_family_linter() -> None:
    pinned: Path = find_pinned_polishedcrystal()
    polished: FamilyLintContext = polished_lint.build(pinned)
    vanilla: FamilyLintContext = vanilla_lint.build(find_pinned_pokecrystal())
    check("polished's linter is a family linter",
          FamilyLintContext in type(polished).__mro__)
    check("polished's linter measures with polished's own widths",
          polished.metrics is polished_metrics.load(pinned))
    check("vanilla's linter is a family linter",
          FamilyLintContext in type(vanilla).__mro__)
    check("polished's linter is an instance of a subclass of the family linter, "
          "not the base itself", type(polished) is not FamilyLintContext)


# -- the player follows its hooks ------------------------------------------- #

class SaveHookReached(Exception):
    """Raised by a player's save loader so a test sees the loader was called."""

    def __init__(self, path: Path) -> None:
        super().__init__(str(path))
        self.path: Path = path


class CustomRomsPlayer(vanilla_play.Player):
    """A player whose tree builds ROMs the Makefile does not list."""

    @property
    def rom_names(self) -> tuple[str, ...]:
        return CUSTOM_ROMS


class CustomEnvironmentPlayer(vanilla_play.Player):
    """A player whose tree is built with a toolchain of its own."""

    @property
    def build_environment(self) -> Mapping[str, str]:
        return CUSTOM_BUILD_ENVIRONMENT


class CustomSavePlayer(vanilla_play.Player):
    """A player whose tree keeps its save in a layout of its own."""

    def load_save(self, path: Path) -> vanilla_savefile.Save:
        raise SaveHookReached(path)


def write_player_tree(root: Path, const: str, pinned: Path) -> Path:
    """A scratch tree: a Makefile listing `STOCK_ROMS`, the pinned map constants,
    and a stock ROM, symbol file and save of junk bytes."""
    (root / "constants").mkdir(parents=True)
    shutil.copy(pinned / MAP_CONSTANTS_FILE, root / MAP_CONSTANTS_FILE)
    (root / "Makefile").write_text(SCRATCH_MAKEFILE)
    stock: Path = root / STOCK_ROMS[0]
    stock.write_bytes(b"")
    stock.with_suffix(".sym").write_text("")
    stock.with_suffix(".sav").write_bytes(SCRATCH_SAVE_BYTES)
    return root


def ask_default_target(player: vanilla_play.Player) -> str:
    """What the player resolves a missing target to."""
    resolve: Callable[[str | None], str] = getattr(player, "_target")
    return resolve(None)


def record_build_environment(player: vanilla_play.Player,
                             caller_environment: Mapping[str, str] | None) -> Mapping[str, str]:
    """The environment `make` is run in by a build, with `make.run_make` replaced
    by a recorder for the length of the call."""
    seen: list[Mapping[str, str]] = []

    def record(root: Path, target: str, log: Callable[[str], None], *,
               jobs: int, env: Mapping[str, str]) -> bool:
        seen.append(env)
        return True

    original: Callable[..., bool] = make.run_make
    setattr(make, "run_make", record)
    try:
        player.build(print, jobs=SCRATCH_JOBS, env=caller_environment)
    finally:
        setattr(make, "run_make", original)
    return seen[0]


def ask_save_loader_path(player: vanilla_play.Player, const: str) -> Path | None:
    """The path a boot hands the save loader, or None when the loader was never
    asked."""
    try:
        player.boot(const, 0, 0)
    except SaveHookReached as reached:
        return reached.path
    except contract.PlayError:
        return None
    return None


def find_wrong_names(player: vanilla_play.Player, names: tuple[str, ...]) -> list[str]:
    found: list[str] = []
    offered: tuple[str, ...] = player.targets()
    if offered != names:
        found.append(f"targets() offers {offered}, not {names}")
    return found


def test_player_targets_follow_its_rom_names() -> None:
    pinned: Path = find_pinned_pokecrystal()
    with tempfile.TemporaryDirectory() as scratch:
        root: Path = write_player_tree(Path(scratch) / "tree", CONST, pinned)
        stock: vanilla_play.Player = vanilla_play.Player(root)
        custom: CustomRomsPlayer = CustomRomsPlayer(root)
        stock_offences: list[str] = find_wrong_names(stock, STOCK_ROMS)
        custom_offences: list[str] = find_wrong_names(custom, CUSTOM_ROMS)
    check("the stock player offers the ROMs its Makefile lists", not stock_offences,
          ", ".join(stock_offences))
    expect_failure("a player that overrides rom_names offers those names as its targets",
                   custom_offences)


def test_player_default_target_follows_its_rom_names() -> None:
    pinned: Path = find_pinned_pokecrystal()
    with tempfile.TemporaryDirectory() as scratch:
        root: Path = write_player_tree(Path(scratch) / "tree", CONST, pinned)
        stock_default: str = ask_default_target(vanilla_play.Player(root))
        custom_default: str = ask_default_target(CustomRomsPlayer(root))
    check("the stock player's default target is the first ROM its Makefile lists",
          stock_default == STOCK_ROMS[0], stock_default)
    offences: list[str] = []
    if custom_default != CUSTOM_ROMS[0]:
        offences.append(f"the default target is {custom_default!r}, not the first "
                        f"overridden name {CUSTOM_ROMS[0]!r}")
    expect_failure("a player that overrides rom_names takes the first of them as its "
                   "default target", offences)


def test_player_build_follows_its_build_environment() -> None:
    pinned: Path = find_pinned_pokecrystal()
    with tempfile.TemporaryDirectory() as scratch:
        root: Path = write_player_tree(Path(scratch) / "tree", CONST, pinned)
        stock_seen: Mapping[str, str] = record_build_environment(
            vanilla_play.Player(root), None)
        caller_seen: Mapping[str, str] = record_build_environment(
            CustomEnvironmentPlayer(root), CALLER_BUILD_ENVIRONMENT)
        custom_seen: Mapping[str, str] = record_build_environment(
            CustomEnvironmentPlayer(root), None)
    check("the stock player runs make with the toolchain cleared",
          dict(stock_seen) == STOCK_BUILD_ENVIRONMENT, str(dict(stock_seen)))
    check("an environment the caller passes wins over the player's own",
          dict(caller_seen) == CALLER_BUILD_ENVIRONMENT, str(dict(caller_seen)))
    offences: list[str] = []
    if dict(custom_seen) != CUSTOM_BUILD_ENVIRONMENT:
        offences.append(f"make ran with {dict(custom_seen)}, not the overridden "
                        f"{CUSTOM_BUILD_ENVIRONMENT}")
    expect_failure("a player that overrides build_environment runs make in it when "
                   "the caller names none", offences)


def test_player_boot_loads_its_save_through_its_hook() -> None:
    pinned: Path = find_pinned_pokecrystal()
    with tempfile.TemporaryDirectory() as scratch:
        root: Path = write_player_tree(Path(scratch) / "tree", CONST, pinned)
        template: Path = (root / STOCK_ROMS[0]).with_suffix(".sav")
        stock_refusal: Exception | None = None
        try:
            vanilla_play.Player(root).boot(CONST, 0, 0)
        except contract.PlayError as refused:
            stock_refusal = refused
        loaded: Path | None = ask_save_loader_path(CustomSavePlayer(root), CONST)
    check("the stock player refuses a save that is not one", stock_refusal is not None)
    offences: list[str] = []
    if loaded != template:
        offences.append(f"boot handed the player's load_save {loaded}, not {template}")
    expect_failure("a player that overrides load_save loads the template save through it",
                   offences)


def test_polished_player_is_a_subclass_of_the_vanilla_player() -> None:
    offences: list[str] = []
    if not issubclass(polished_play.Player, vanilla_play.Player):
        offences.append("polished's Player is its own class, not a subclass of vanilla's")
    expect_failure("polished's player derives from vanilla's", offences)


def main() -> int:
    test_scan_reaches_the_base_package()
    test_base_does_not_import_polished()
    test_base_holds_no_polished_name()
    test_reader_follows_a_renamed_map_folder()
    test_every_question_reaches_its_hook()
    test_polished_readers_derive_from_vanilla_readers()
    test_polished_reader_copies_no_caller_method()
    test_catalog_is_read_again_after_the_caches_clear()
    test_writer_follows_a_renamed_map_folder()
    test_writer_follows_an_overridden_event_anchor()
    test_writer_follows_an_overridden_warp_grammar()
    test_writer_follows_overridden_choice_sets()
    test_polished_writer_derives_from_vanilla_writer()
    test_polished_claim_builds_its_writer_from_the_root_alone()
    test_stamped_forms_do_not_leak_between_writers()
    test_resize_follows_overridden_hooks()
    test_newmap_follows_overridden_hooks()
    test_dialects_take_no_arguments_and_polished_subclasses_them()
    test_adders_follow_an_overridden_event_anchor()
    test_the_tail_anchor_is_spelled_once()
    test_lint_reads_the_widths_its_hook_returns()
    test_lint_is_silent_when_its_engine_files_are_missing()
    test_lint_follows_an_overridden_map_file_location()
    test_polished_lint_is_a_subclass_of_the_family_linter()
    test_player_targets_follow_its_rom_names()
    test_player_default_target_follows_its_rom_names()
    test_player_build_follows_its_build_environment()
    test_player_boot_loads_its_save_through_its_hook()
    test_polished_player_is_a_subclass_of_the_vanilla_player()
    print()
    if Tally.still_expected_to_fail:
        print(f"{Tally.still_expected_to_fail} expected failure(s)")
    if Tally.failed:
        print(f"{Tally.failed} check(s) FAILED")
        return 1
    print("all checks passed")
    return 0


if __name__ == "__main__":
    exit_code: int = main()
    sys.exit(exit_code)
