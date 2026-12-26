"""Recognise a vanilla tree, and build vanilla's adapter for one.

`claims()` asks vanilla's one question and no other's: does the first map file
this checkout lists end with `<Label>_MapEvents:` at the tail? The shared read
that finds *which* file to look at lives in `shared/mapindex`; what the file's
contents mean is vanilla's alone, and it knows nothing of polished's head anchor
— they are two independent questions about the same byte. What vanilla is *made
of* is `build_hack` below: a reader and a writer over a stock pokecrystal checkout,
and its family linter. The `ctx` is what makes the session lint a vanilla tree
at all — the dialogue-overflow rules, surfacing through the same Diagnostics
channel prism uses; `plays` carries a stock-pokecrystal build-and-boot, and
`measures` is now answered by the tree rather than declared false: a checkout with
its text engine on disk can say how wide a line draws, and one without it cannot.
Nothing but the anchor is imported until the adapter is built.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pret_toolkit.shared.mapindex import first_listed_map
from crystal_studio_sdk.contract import Hack, ParsedTree
from crystal_studio_sdk.contract.mount import NearMiss
from ..maplabels import top_level_labels
from .eventblock import TAIL_ANCHOR



def claims(root: Path) -> Literal[True] | NearMiss:
    """Vanilla's tree, or a near-miss naming the tail anchor it looked for.
    A pokecrystal checkout whose first map closes with `<Label>_MapEvents:`,
    that label being the last top-level label of the file, is vanilla's; one
    that lists no map, or lists one that does not close so, is a near-miss that
    says which case it is so the mount's refusal stays actionable."""
    src = first_listed_map(root)
    if src is None:
        return _near_miss("data/maps/maps.asm lists none to read")
    label, text = src
    labels: list[str] = top_level_labels(text)
    if labels[-1:] == [f"{label}{TAIL_ANCHOR}"]:
        return True
    return _near_miss(_reason_not_at_tail(label, labels))


def _near_miss(where: str) -> NearMiss:
    return NearMiss("vanilla",
                    f"reads a map file that ends with {TAIL_ANCHOR}: at the tail; "
                    f"{where}")


def _reason_not_at_tail(label: str, labels: list[str]) -> str:
    anchor = f"{label}{TAIL_ANCHOR}"
    if not labels:
        return f"maps/{label}.asm has no labels"
    if anchor not in labels:
        return f"maps/{label}.asm has no {anchor}: label"
    following: str = labels[labels.index(anchor) + 1]
    return (f"{anchor}: is followed by {following}:, "
            f"so it does not close maps/{label}.asm")


def build_hack(root: Path, files: ParsedTree) -> Hack:
    """The vanilla :class:`crystal_studio_sdk.contract.Hack`: a reader, a writer, a text linter,
    build-and-boot, and now the tile ruler under the reword box.

    `measures` is read off the tree, not written down here. The dialogue font
    being fixed-width is what makes the count *exact*, since
    :class:`crystal_studio_sdk.contract.Measured` is denominated in tiles. What
    genuinely cannot be measured is a checkout with no charmap and no engine file
    to read them out of, so that is what is asked, and a tree that fails it gets a
    reader with no `measure` on it rather than one that would crash on a
    keystroke.
    """
    from . import lint, metrics, play
    from .read import MeasuringReader, Reader
    from .write import Writer
    plain: Reader = Reader(root)
    tiles: bool = metrics.engine_is_readable(root, plain.engine_files)
    reader: Reader = MeasuringReader(root) if tiles else plain
    return Hack("vanilla", reader,
                ctx=lint.build(root), writes=Writer(root),
                plays=play.Player(root), measures=tiles)
