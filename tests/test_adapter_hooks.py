#!/usr/bin/env python3
"""What `vanilla/` may and may not hold about polished.

`vanilla/` is the base adapter; polished extends it. Two things follow, and each
is asserted here by reading the package's modules as the interpreter finds them
(never by a path relative to the checkout):

* no module under `vanilla/` imports anything from `polished/`, so the base
  can be read, tested and moved without the derived hack;
* no top-level name in a `vanilla/` module is polished's (a `polished` or
  `_polished` prefix, whatever the case), and `vanilla/polisheditem.py` does not exist.

Both are strict expected failures until polished's side has left `vanilla/`:
while the scan finds offenders the line prints `XFAIL` and names each; the day it
finds none the line prints `XPASS` and counts as a failure, so the marker has to
be replaced by a plain check in the same change.
"""

from __future__ import annotations

import ast
import importlib.machinery
import importlib.util
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))

BASE_PACKAGE = "crystal_studio_hacks.vanilla"
DERIVED_PACKAGE = "crystal_studio_hacks.polished"
POLISHED_PREFIXES = ("polished", "_polished")
MOVED_MODULE = "polisheditem.py"
MIN_BASE_MODULES = 10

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
    expect_failure("no module under vanilla/ imports from polished/", offences)


def test_base_holds_no_polished_name() -> None:
    leftovers: list[str] = find_polished_leftovers()
    expect_failure("no vanilla/ module holds a polished name or the polished item module",
                   leftovers)


def main() -> int:
    test_scan_reaches_the_base_package()
    test_base_does_not_import_polished()
    test_base_holds_no_polished_name()
    print()
    if Tally.still_expected_to_fail:
        print(f"{Tally.still_expected_to_fail} expected failure(s) still open (xfail), "
              f"not counted as failures")
    if Tally.failed:
        print(f"{Tally.failed} check(s) FAILED")
        return 1
    print("all checks passed")
    return 0


if __name__ == "__main__":
    exit_code: int = main()
    sys.exit(exit_code)
