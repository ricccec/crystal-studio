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
"""

from __future__ import annotations

import ast
import importlib.machinery
import importlib.util
import shutil
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))

from pret_toolkit.shared import caches, paths  # noqa: E402
import crystal_studio_api as contract  # noqa: E402
from crystal_studio_hacks.polished import read as polished_read  # noqa: E402
from crystal_studio_hacks.vanilla import catalog, events, metrics  # noqa: E402
from crystal_studio_hacks.vanilla import read as vanilla_read  # noqa: E402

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
        stock_root: Path = copy_scratch_tree(pinned, Path(scratch) / "stock", STOCK_FOLDER)
        rooms_root: Path = copy_scratch_tree(pinned, Path(scratch) / "rooms", RENAMED_FOLDER)
        stock: vanilla_read.Reader = vanilla_read.Reader(stock_root)
        rooms: RoomsReader = RoomsReader(rooms_root)
        const_of: dict[str, str] = {label: const for label, const in stock.maps().items()
                                    if label in SCRATCH_LABELS}
        check("the stock reader reads warps on the stock layout",
              all(stock.tables(label).warps for label in SCRATCH_LABELS))
        check("the stock reader finds the scratch maps' files",
              all(stock.parses(const_of[label]) for label in SCRATCH_LABELS))
        offences: list[str] = find_disagreements(stock, rooms, const_of)
        expect_failure("a reader that overrides map_folder reads, parses and finds texts "
                       "under the folder it names", offences)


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
    expect_failure("tables asks read_map_tables for the map's events", tables_missed)
    expect_failure("maps asks read_attributes for the catalog", maps_missed)
    expect_failure("attributes asks read_attributes for the map's border",
                   attributes_missed)
    expect_failure("measure asks load_text_metrics for the tree's metrics", measure_missed)


def test_polished_readers_derive_from_vanilla_readers() -> None:
    reader_offences: list[str] = [] if issubclass(
        polished_read.Reader, vanilla_read.Reader) else [
        "polished.read.Reader does not subclass vanilla's Reader"]
    measuring_offences: list[str] = [] if issubclass(
        polished_read.MeasuringReader, vanilla_read.MeasuringReader) else [
        "polished.read.MeasuringReader does not subclass vanilla's MeasuringReader"]
    expect_failure("polished's Reader is a vanilla Reader", reader_offences)
    expect_failure("polished's MeasuringReader is a vanilla MeasuringReader",
                   measuring_offences)


def test_polished_reader_copies_no_caller_method() -> None:
    copied: list[str] = [f"polished.read.Reader defines {name}"
                         for name in CALLER_METHODS if name in vars(polished_read.Reader)]
    expect_failure("polished's Reader overrides hooks and `attributes`, "
                   "and holds no copy of a caller method", copied)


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


def main() -> int:
    test_scan_reaches_the_base_package()
    test_base_does_not_import_polished()
    test_base_holds_no_polished_name()
    test_reader_follows_a_renamed_map_folder()
    test_every_question_reaches_its_hook()
    test_polished_readers_derive_from_vanilla_readers()
    test_polished_reader_copies_no_caller_method()
    test_catalog_is_read_again_after_the_caches_clear()
    print()
    if Tally.failed:
        print(f"{Tally.failed} check(s) FAILED")
        return 1
    print("all checks passed")
    return 0


if __name__ == "__main__":
    exit_code: int = main()
    sys.exit(exit_code)
