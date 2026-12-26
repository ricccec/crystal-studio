#!/usr/bin/env python3
"""Tests for the claims: the first listed map must hold its anchor in place.

Vanilla claims a tree when the last top-level label of the first map file that
`data/maps/maps.asm` lists is `<Label>_MapEvents`; polished, when the first
top-level label of that file is `<Label>_MapScriptHeader`. The scratch trees
here hold the two files `claims()` reads, copied from the pinned pokecrystal or
polishedcrystal checkout; the checkouts themselves are never written.

A test marked `expected_failure` must fail on its own assertion, and fails the
file if it passes while still marked.

    python tests/test_claims.py
    python tests/test_claims.py --runxfail   # markers ignored
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from pret_toolkit.shared import paths  # noqa: E402
from pret_toolkit.shared.mapindex import first_listed_map  # noqa: E402
from crystal_studio_sdk.contract.mount import Claims, NearMiss, find_claims  # noqa: E402
from crystal_studio_sdk.contract import Hack, LoadedTree, ParsedTree, ReadOnlyTree  # noqa: E402
from crystal_studio_hacks.maplabels import top_level_labels  # noqa: E402
from crystal_studio_hacks.polished import claim as polished_claim  # noqa: E402
from crystal_studio_hacks.vanilla import claim as vanilla_claim  # noqa: E402


class _Tally:
    failed: int = 0


TALLY = _Tally()

_EXPECTED_FAILURES: dict[str, str] = {}
ClaimTest = Callable[[Path, Path], None]


def expected_failure(reason: str) -> Callable[[ClaimTest], ClaimTest]:
    def register(test: ClaimTest) -> ClaimTest:
        _EXPECTED_FAILURES[test.__name__] = reason
        return test
    return register

PINNED_VANILLA_MAP_COUNT = 388
PINNED_POLISHED_MAP_COUNT = 607
ANCHOR = "_MapEvents"
HEADER_ANCHOR = "_MapScriptHeader"
LABEL_AT_COLUMN_ZERO = re.compile(r"^\w+::?", re.MULTILINE)


def check(label: str, cond: bool, detail: str = "") -> None:
    print(f"  [{'OK  ' if cond else 'FAIL'}] {label}{f' — {detail}' if detail else ''}")
    if not cond:
        TALLY.failed += 1


def _pinned_pokecrystal() -> Path:
    root: Path = paths.find_checkout("pokecrystal")
    if not (root / "data/maps/maps.asm").exists():
        raise SystemExit(f"FAIL no pokecrystal checkout at {root}: "
                         f"{paths.explain_missing_checkout('pokecrystal')}")
    return root


def _pinned_polishedcrystal() -> Path:
    root: Path = paths.find_checkout("polishedcrystal")
    if not (root / "data/maps/maps.asm").exists():
        raise SystemExit(f"FAIL no polishedcrystal checkout at {root}: "
                         f"{paths.explain_missing_checkout('polishedcrystal')}")
    return root


def _vanilla_claims(root: Path) -> object:
    answer: object = vanilla_claim.claims(root)
    return answer


def _polished_claims(root: Path) -> object:
    answer: object = polished_claim.claims(root)
    return answer


def _is_claim(answer: object, name: str) -> bool:
    """A yes: the plain `True`, or the built hack of that name."""
    return answer is True or (isinstance(answer, Hack) and answer.name == name)


def _reason_of(answer: object) -> str:
    return answer.reason if isinstance(answer, NearMiss) else ""


def _scratch_copy(pinned: Path, into: Path) -> tuple[Path, str]:
    """`maps.asm` and the first listed map's file, copied under `into`."""
    listed: tuple[str, str] | None = first_listed_map(pinned)
    assert listed is not None, f"{pinned} lists no map"
    label = listed[0]
    (into / "data/maps").mkdir(parents=True)
    (into / "maps").mkdir()
    shutil.copy(pinned / "data/maps/maps.asm", into / "data/maps/maps.asm")
    shutil.copy(pinned / f"maps/{label}.asm", into / f"maps/{label}.asm")
    return into, label


def _write_map(root: Path, label: str, text: str) -> None:
    (root / f"maps/{label}.asm").write_text(text, encoding="utf-8")


def _chunks(text: str) -> list[str]:
    """The text cut before each column-0 label; the first chunk is whatever
    precedes the first label (possibly empty)."""
    starts: list[int] = [m.start() for m in LABEL_AT_COLUMN_ZERO.finditer(text)]
    bounds: list[int] = [0, *starts, len(text)]
    return [text[a:b] for a, b in zip(bounds, bounds[1:])]


def _label_of(chunk: str) -> str:
    found = LABEL_AT_COLUMN_ZERO.match(chunk)
    assert found is not None, f"no label opens {chunk[:40]!r}"
    return found.group(0).rstrip(":")


def _anchor_moved_to_middle(text: str, label: str) -> tuple[str, str]:
    """The map text with the `_MapEvents` chunk moved to the middle, and the
    label that now follows it."""
    chunks: list[str] = _chunks(text)
    body: list[str] = chunks[1:]
    anchor_index = [_label_of(c) for c in body].index(f"{label}{ANCHOR}")
    anchor = body.pop(anchor_index)
    middle = len(body) // 2
    body.insert(middle, anchor)
    return chunks[0] + "".join(body), _label_of(body[middle + 1])


def _header_moved_to_middle(text: str, label: str) -> tuple[str, str]:
    """The map text with the `_MapScriptHeader` chunk moved to the middle, and
    the label that now precedes it."""
    chunks: list[str] = _chunks(text)
    body: list[str] = chunks[1:]
    header_index = [_label_of(c) for c in body].index(f"{label}{HEADER_ANCHOR}")
    header = body.pop(header_index)
    middle = len(body) // 2
    body.insert(middle, header)
    return chunks[0] + "".join(body), _label_of(body[middle - 1])


def _prism_shaped_tree(into: Path) -> Path:
    """No `data/maps/maps.asm`; one map file with each adapter's anchor in the
    position the other adapter wants."""
    (into / "maps").mkdir(parents=True)
    sample = (f"Sample{HEADER_ANCHOR}:\n\tdb 0\n\n"
              f"Sample{ANCHOR}:\n\tdb 0\n")
    (into / "maps/Sample.asm").write_text(sample, encoding="utf-8")
    return into


def test_anchor_moved_into_the_middle_is_refused(pinned: Path) -> None:
    with tempfile.TemporaryDirectory() as d:
        root, label = _scratch_copy(pinned, Path(d))
        moved, following = _anchor_moved_to_middle(
            (root / f"maps/{label}.asm").read_text(encoding="utf-8"), label)
        _write_map(root, label, moved)
        answer = _vanilla_claims(root)
        check("1. an anchor with labels after it is a near-miss",
              isinstance(answer, NearMiss),
              f"answered {type(answer).__name__}, label after the anchor: {following}")


def test_near_miss_names_the_case(pinned: Path) -> None:
    with tempfile.TemporaryDirectory() as d:
        root, label = _scratch_copy(pinned, Path(d))
        original = (root / f"maps/{label}.asm").read_text(encoding="utf-8")

        moved, following = _anchor_moved_to_middle(original, label)
        _write_map(root, label, moved)
        want = f"{label}{ANCHOR}: is followed by {following}:, so it does not close maps/{label}.asm"
        reason = _reason_of(_vanilla_claims(root))
        check("2a. the reason names the label that follows the anchor",
              want in reason, f"reason: {reason!r}")

        renamed = original.replace(f"\n{label}{ANCHOR}:", f"\n{label}Renamed:")
        assert renamed != original, "the anchor line was not found to rename"
        _write_map(root, label, renamed)
        want = f"maps/{label}.asm has no {label}{ANCHOR}: label"
        reason = _reason_of(_vanilla_claims(root))
        check("2b. the reason says the anchor label is missing",
              want in reason, f"reason: {reason!r}")

        _write_map(root, label, "\tdb 0\n; no labels here\n")
        want = f"maps/{label}.asm has no labels"
        reason = _reason_of(_vanilla_claims(root))
        check("2c. the reason says the file has no labels",
              want in reason, f"reason: {reason!r}")


def test_pinned_pokecrystal_is_claimed(pinned: Path) -> None:
    answer = _vanilla_claims(pinned)
    check("3. the pinned pokecrystal tree is claimed by vanilla",
          _is_claim(answer, "vanilla"),
          f"answered {answer!r}"[:200])


def test_polished_does_not_claim_pokecrystal(pinned: Path) -> None:
    answer = _polished_claims(pinned)
    check("4. polished's claim on the pinned pokecrystal tree is a near-miss",
          isinstance(answer, NearMiss), f"answered {type(answer).__name__}")


def test_prism_shaped_tree_is_not_claimed() -> None:
    suffix = "data/maps/maps.asm lists none to read"
    with tempfile.TemporaryDirectory() as d:
        tree = _prism_shaped_tree(Path(d) / "prism_shaped")
        reason = _reason_of(_vanilla_claims(tree))
        check("5a. a tree with no maps.asm is a near-miss saying none is listed",
              reason.endswith(suffix), f"reason: {reason!r}")
        empty = Path(d) / "empty"
        empty.mkdir()
        reason = _reason_of(_vanilla_claims(empty))
        check("5b. an empty directory is the same near-miss",
              reason.endswith(suffix), f"reason: {reason!r}")


def test_trailing_material_after_the_anchor_body_is_fine(pinned: Path) -> None:
    with tempfile.TemporaryDirectory() as d:
        root, label = _scratch_copy(pinned, Path(d))
        text = (root / f"maps/{label}.asm").read_text(encoding="utf-8")
        _write_map(root, label, text + "\n.Local:\n\tdb 0\n; trailing comment\n\n")
        answer = _vanilla_claims(root)
        check("6. a .local label and comments after the anchor's body still claim",
              _is_claim(answer, "vanilla"), f"answered {_reason_of(answer)!r}")


def test_every_pokecrystal_map_ends_with_its_anchor(pinned: Path) -> None:
    files = sorted((pinned / "maps").glob("*.asm"))
    check(f"7a. the census sees {PINNED_VANILLA_MAP_COUNT} map files",
          len(files) == PINNED_VANILLA_MAP_COUNT, f"saw {len(files)}")
    wrong = [f.stem for f in files
             if top_level_labels(f.read_text(encoding="utf-8"))[-1:] != [f"{f.stem}{ANCHOR}"]]
    check("7b. every map's last top-level label is its own anchor",
          not wrong, f"{len(wrong)} differ: {wrong[:3]}")


def test_another_maps_anchor_at_the_tail_is_refused(pinned: Path) -> None:
    with tempfile.TemporaryDirectory() as d:
        root, label = _scratch_copy(pinned, Path(d))
        text = (root / f"maps/{label}.asm").read_text(encoding="utf-8")
        renamed = text.replace(f"\n{label}{ANCHOR}:", f"\nOther{ANCHOR}:")
        assert renamed != text, "the anchor line was not found to rename"
        _write_map(root, label, renamed)
        answer = _vanilla_claims(root)
        check("8. another map's anchor at the tail is a near-miss",
              isinstance(answer, NearMiss), f"answered {type(answer).__name__}")


def test_top_level_labels_reads_column_zero_labels_only() -> None:
    text = ("DEF PRICE EQU 100\n"
            "First:\n\tdb 0\n"
            "\tIndented:\n"
            "  Spaced:\n"
            ".local\n"
            ".Local:\n"
            "Second::\n"
            "Third: ; a comment after the colon\n"
            "; Commented:\n")
    got: list[str] = top_level_labels(text)
    check("9a. indented, .local, DEF and comment lines are ignored; `::` and a "
                        "trailing comment are accepted",
                        got == ["First", "Second", "Third"], f"got {got}")
    check("9b. an empty string has no labels", top_level_labels("") == [],
                        f"got {top_level_labels('')}")


def _polished_reason(root: Path) -> str:
    answer: object = _polished_claims(root)
    reason: str = _reason_of(answer)
    return reason


def _map_text(root: Path, label: str) -> str:
    text: str = (root / f"maps/{label}.asm").read_text(encoding="utf-8")
    return text


def _header_line_renamed(text: str, label: str, to: str) -> str:
    renamed: str = re.sub(rf"^{label}{HEADER_ANCHOR}:", f"{to}:", text,
                          count=1, flags=re.MULTILINE)
    assert renamed != text, "the header line was not found to rename"
    return renamed


def test_polished_header_moved_into_the_middle_is_refused(pinned: Path) -> None:
    with tempfile.TemporaryDirectory() as d:
        scratch: Path = Path(d)
        copied: tuple[Path, str] = _scratch_copy(pinned, scratch)
        root, label = copied
        original: str = _map_text(root, label)
        moved: tuple[str, str] = _header_moved_to_middle(original, label)
        moved_text, preceding = moved
        _write_map(root, label, moved_text)
        answer: object = _polished_claims(root)
        check("P1. a header with labels before it is a near-miss",
              isinstance(answer, NearMiss),
              f"answered {type(answer).__name__}, label before the header: {preceding}")


def test_polished_near_miss_names_the_case(pinned: Path) -> None:
    with tempfile.TemporaryDirectory() as d:
        scratch: Path = Path(d)
        copied: tuple[Path, str] = _scratch_copy(pinned, scratch)
        root, label = copied
        original: str = _map_text(root, label)

        moved: tuple[str, str] = _header_moved_to_middle(original, label)
        moved_text, preceding = moved
        _write_map(root, label, moved_text)
        want = (f"{label}{HEADER_ANCHOR}: is preceded by {preceding}:, "
                f"so it does not open maps/{label}.asm")
        reason: str = _polished_reason(root)
        check("P2a. the reason names the label that precedes the header",
              want in reason, f"reason: {reason!r}")

        renamed: str = _header_line_renamed(original, label, f"{label}Renamed")
        _write_map(root, label, renamed)
        want = f"maps/{label}.asm has no {label}{HEADER_ANCHOR}: label"
        reason = _polished_reason(root)
        check("P2b. the reason says the header label is missing",
              want in reason, f"reason: {reason!r}")

        _write_map(root, label, "\tdb 0\n; no labels here\n")
        want = f"maps/{label}.asm has no labels"
        reason = _polished_reason(root)
        check("P2c. the reason says the file has no labels",
              want in reason, f"reason: {reason!r}")


def test_pinned_polishedcrystal_is_claimed(pinned: Path) -> None:
    answer: object = _polished_claims(pinned)
    check("P3. the pinned polishedcrystal tree is claimed by polished",
          _is_claim(answer, "polished"),
          f"answered {answer!r}"[:200])


def test_vanilla_does_not_claim_polishedcrystal(pinned: Path) -> None:
    answer: object = _vanilla_claims(pinned)
    check("P4. vanilla's claim on the pinned polishedcrystal tree is a near-miss",
          isinstance(answer, NearMiss), f"answered {type(answer).__name__}")


def test_prism_shaped_tree_is_not_claimed_by_polished() -> None:
    suffix = "data/maps/maps.asm lists none to read"
    with tempfile.TemporaryDirectory() as d:
        scratch: Path = Path(d)
        tree: Path = _prism_shaped_tree(scratch / "prism_shaped")
        reason: str = _polished_reason(tree)
        check("P5a. a tree with no maps.asm is a near-miss saying none is listed",
              reason.endswith(suffix), f"reason: {reason!r}")
        empty: Path = scratch / "empty"
        empty.mkdir()
        reason = _polished_reason(empty)
        check("P5b. an empty directory is the same near-miss",
              reason.endswith(suffix), f"reason: {reason!r}")
        claims: Claims = find_claims(tree)
        claimed: list[str] = sorted(claims.claimed)
        missed: list[str] = sorted(miss.hack for miss in claims.missed)
        check("P5c. neither vanilla nor polished claims the Prism-shaped tree",
              "vanilla" not in claimed and "polished" not in claimed,
              f"claimed by {claimed}")
        check("P5d. each of them answers with a near-miss",
              "vanilla" in missed and "polished" in missed, f"near-misses from {missed}")


def test_defs_before_the_header_are_fine(pinned: Path) -> None:
    with tempfile.TemporaryDirectory() as d:
        scratch: Path = Path(d)
        copied: tuple[Path, str] = _scratch_copy(pinned, scratch)
        root, label = copied
        text: str = _map_text(root, label)
        _write_map(root, label, "DEF TOWNA_PRICE EQU 100\n\n" + text)
        answer: object = _polished_claims(root)
        check("P6. DEF lines before the header still claim",
              _is_claim(answer, "polished"), f"answered {_reason_of(answer)!r}")


def _first_label_differs(file: Path) -> bool:
    text: str = file.read_text(encoding="utf-8")
    labels: list[str] = top_level_labels(text)
    return labels[:1] != [f"{file.stem}{HEADER_ANCHOR}"]


def test_every_polishedcrystal_map_opens_with_its_header(pinned: Path) -> None:
    files: list[Path] = sorted((pinned / "maps").glob("*.asm"))
    check(f"P7a. the census sees {PINNED_POLISHED_MAP_COUNT} map files",
          len(files) == PINNED_POLISHED_MAP_COUNT, f"saw {len(files)}")
    wrong: list[str] = [f.stem for f in files if _first_label_differs(f)]
    check("P7b. every map's first top-level label is its own header",
          not wrong, f"{len(wrong)} differ: {wrong[:3]}")


def test_another_maps_header_at_the_head_is_refused(pinned: Path) -> None:
    with tempfile.TemporaryDirectory() as d:
        scratch: Path = Path(d)
        copied: tuple[Path, str] = _scratch_copy(pinned, scratch)
        root, label = copied
        text: str = _map_text(root, label)
        renamed: str = _header_line_renamed(text, label, f"Other{HEADER_ANCHOR}")
        _write_map(root, label, renamed)
        answer: object = _polished_claims(root)
        check("P8. another map's header at the head is a near-miss",
              isinstance(answer, NearMiss), f"answered {type(answer).__name__}")


# -- recognising is not building ----------------------------------------------- #

#: What an adapter is built of, which recognising a tree has no use for.
BUILT_PARTS = ("read", "write", "lint", "play")
IMPORT_PROBE = """\
import importlib, sys
from pathlib import Path
sys.path[:0] = sys.argv[3:]
importlib.import_module(sys.argv[1]).claims(Path(sys.argv[2]))
print(" ".join(sorted(sys.modules)))
"""


def _modules_loaded_by_claiming(claim: ModuleType, root: Path) -> set[str]:
    """The modules of a fresh interpreter after it asked `claim` about `root`."""
    src: str = str(Path(__file__).resolve().parent.parent / "src")
    command: list[str] = [sys.executable, "-B", "-c", IMPORT_PROBE, claim.__name__, str(root), src]
    ran: subprocess.CompletedProcess[str] = subprocess.run(
        command, capture_output=True, text=True, check=True)
    return set(ran.stdout.split())


@expected_failure("a claimed tree is answered with a plain yes")
def test_a_claimed_tree_is_answered_with_a_plain_yes(vanilla: Path, polished: Path) -> None:
    answers: list[object] = [_vanilla_claims(vanilla), _polished_claims(polished)]
    assert all(answer is True for answer in answers), (
        f"claims answered {[type(answer).__name__ for answer in answers]}, not True twice")


@expected_failure("recognising a tree loads nothing the adapter is built of")
def test_recognising_a_tree_loads_nothing_the_adapter_is_built_of(
        vanilla: Path, polished: Path) -> None:
    subjects: list[tuple[ModuleType, Path]] = [(vanilla_claim, vanilla), (polished_claim, polished)]
    for claim, root in subjects:
        package: str = claim.__name__.rsplit(".", 1)[0]
        loaded: set[str] = _modules_loaded_by_claiming(claim, root)
        built: list[str] = [part for part in BUILT_PARTS if f"{package}.{part}" in loaded]
        assert not built, f"{claim.__name__}.claims loaded {built} of {package}"


@expected_failure("build_hack builds the adapter from the root and a view of the files")
def test_build_hack_builds_the_adapter_of_a_claimed_tree(vanilla: Path, polished: Path) -> None:
    subjects: list[tuple[str, ModuleType, Path]] = [
        ("vanilla", vanilla_claim, vanilla), ("polished", polished_claim, polished)]
    for name, claim, root in subjects:
        assert hasattr(claim, "build_hack"), f"{claim.__name__}.build_hack is not built yet"
        build_hack: Callable[[Path, ParsedTree], Hack] = getattr(claim, "build_hack")
        copy: LoadedTree = LoadedTree(root)
        files: ReadOnlyTree = ReadOnlyTree(copy)
        hack: Hack = build_hack(root, files)
        assert hack.name == name and hack.writes is not None, f"{name} built {hack!r}"


def _run_split_tests(vanilla: Path, polished: Path, markers_ignored: bool) -> None:
    tests: list[ClaimTest] = [test_a_claimed_tree_is_answered_with_a_plain_yes,
                              test_recognising_a_tree_loads_nothing_the_adapter_is_built_of,
                              test_build_hack_builds_the_adapter_of_a_claimed_tree]
    for test in tests:
        reason: str | None = None if markers_ignored else _EXPECTED_FAILURES.get(test.__name__)
        try:
            test(vanilla, polished)
        except AssertionError as failure:
            detail: str = str(failure) if reason is None else f"expected failure: {reason}"
            check(test.__name__, reason is not None, detail)
            continue
        except Exception as broken:
            check(test.__name__, False, f"{type(broken).__name__}: {broken}")
            continue
        check(test.__name__, reason is None,
              "" if reason is None else "passes while marked as an expected failure")


def main(argv: list[str]) -> int:
    pinned = _pinned_pokecrystal()
    test_anchor_moved_into_the_middle_is_refused(pinned)
    test_near_miss_names_the_case(pinned)
    test_pinned_pokecrystal_is_claimed(pinned)
    test_polished_does_not_claim_pokecrystal(pinned)
    test_prism_shaped_tree_is_not_claimed()
    test_trailing_material_after_the_anchor_body_is_fine(pinned)
    test_every_pokecrystal_map_ends_with_its_anchor(pinned)
    test_another_maps_anchor_at_the_tail_is_refused(pinned)
    test_top_level_labels_reads_column_zero_labels_only()
    polished: Path = _pinned_polishedcrystal()
    test_polished_header_moved_into_the_middle_is_refused(polished)
    test_polished_near_miss_names_the_case(polished)
    test_pinned_polishedcrystal_is_claimed(polished)
    test_vanilla_does_not_claim_polishedcrystal(polished)
    test_prism_shaped_tree_is_not_claimed_by_polished()
    test_defs_before_the_header_are_fine(polished)
    test_every_polishedcrystal_map_opens_with_its_header(polished)
    test_another_maps_header_at_the_head_is_refused(polished)
    _run_split_tests(pinned, polished, "--runxfail" in argv)
    print(f"\n{TALLY.failed} failed")
    return 1 if TALLY.failed else 0


if __name__ == "__main__":
    exit_code: int = main(sys.argv[1:])
    sys.exit(exit_code)
