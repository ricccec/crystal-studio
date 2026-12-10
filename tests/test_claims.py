#!/usr/bin/env python3
"""Tests for vanilla's claim: the first listed map must close with its own event block.

Vanilla claims a tree when the last top-level label of the first map file that
`data/maps/maps.asm` lists is `<Label>_MapEvents`. The scratch trees here hold
the two files `claims()` reads, copied from the pinned pokecrystal checkout; the
checkout itself is never written.

    python tests/test_claims.py
"""

from __future__ import annotations

import re
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from pret_toolkit.shared import paths  # noqa: E402
from pret_toolkit.shared.mapindex import first_listed_map  # noqa: E402
from crystal_studio_api.mount import NearMiss  # noqa: E402
from crystal_studio_api import Hack  # noqa: E402
from crystal_studio_hacks.maplabels import top_level_labels  # noqa: E402
from crystal_studio_hacks.polished import claim as polished_claim  # noqa: E402
from crystal_studio_hacks.vanilla import claim as vanilla_claim  # noqa: E402


class _Tally:
    failed: int = 0


TALLY = _Tally()

PINNED_VANILLA_MAP_COUNT = 388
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


def _vanilla_claims(root: Path) -> Hack | NearMiss:
    answer: Hack | NearMiss = vanilla_claim.claims(root)
    return answer


def _polished_claims(root: Path) -> Hack | NearMiss:
    answer: Hack | NearMiss = polished_claim.claims(root)
    return answer


def _reason_of(answer: Hack | NearMiss) -> str:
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
          isinstance(answer, Hack) and answer.name == "vanilla",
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
              isinstance(answer, Hack), f"answered {_reason_of(answer)!r}")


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


def main() -> int:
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
    print(f"\n{TALLY.failed} failed")
    return 1 if TALLY.failed else 0


if __name__ == "__main__":
    sys.exit(main())
