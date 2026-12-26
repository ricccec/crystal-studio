"""Recognise a polished tree, and build polished's adapter for one.

`claims()` asks polished's one question — does the first map file this checkout
lists *open* with `<Label>_MapScriptHeader:` at the head? — using the same
opinion-free reads that vanilla uses, and knowing nothing
of vanilla's tail anchor. What polished is *made of* is `build_hack` below, and
polished is a fork of vanilla, so most of what it is made of is vanilla's,
imported there rather than reimplemented. That dependency is declared in the
dependent hack on purpose: polished reads through vanilla's parsers and writes
through vanilla's `Writer`, and the code states the fork instead of a shared
middle pretending the two trees are peers. The fork is a build-time relation,
not a recognition one — polished recognises its own tree alone. Nothing is
imported until the adapter is built.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pret_toolkit.shared.mapindex import first_listed_map
from crystal_studio_sdk.contract import Hack, ParsedTree
from crystal_studio_sdk.contract.mount import NearMiss
from ..maplabels import top_level_labels
from .events import HEAD_ANCHOR


def claims(root: Path) -> Literal[True] | NearMiss:
    """Polished's tree, or a near-miss naming the head anchor it looked for.
    A pokecrystal checkout whose first map opens with `<Label>_MapScriptHeader:`,
    that label being the first top-level label of the file, is polished's; one
    that lists no map, or lists one that does not open so, is a near-miss that
    says which case it is so the mount's refusal stays actionable."""
    src = first_listed_map(root)
    if src is None:
        return _near_miss("data/maps/maps.asm lists none to read")
    label, text = src
    labels: list[str] = top_level_labels(text)
    if labels[:1] == [f"{label}{HEAD_ANCHOR}"]:
        return True
    return _near_miss(_reason_not_at_head(label, labels))


def _near_miss(where: str) -> NearMiss:
    return NearMiss("polished",
                    f"reads a map file that opens with {HEAD_ANCHOR}: at the head; "
                    f"{where}")


def _reason_not_at_head(label: str, labels: list[str]) -> str:
    anchor = f"{label}{HEAD_ANCHOR}"
    if not labels:
        return f"maps/{label}.asm has no labels"
    if anchor not in labels:
        return f"maps/{label}.asm has no {anchor}: label"
    preceding: str = labels[labels.index(anchor) - 1]
    return (f"{anchor}: is preceded by {preceding}:, "
            f"so it does not open maps/{label}.asm")


def build_hack(root: Path, files: ParsedTree) -> Hack:
    """The polished :class:`crystal_studio_sdk.contract.Hack`: vanilla's reader and writer,
    derived.

    `measures` is asked of the tree exactly as vanilla asks it, over polished's
    own engine files — the n-gram table where vanilla reads `home/text.asm`. The
    menu VWF polished ships changes none of this: map dialogue draws through the
    same fixed-width path in both trees, which is what the count is of.

    Every fork is measured by survey, never sniffed, and each lives as a hook of
    the writer's derived class: polished opens a map file where vanilla closes
    it, counts warps with a `digmod` vanilla has never heard of, writes its
    overworld palettes through a macro that leaves their names out of the source,
    spells an `object_event` in twelve arguments, and mints a section per map for
    a new map's blocks where vanilla joins one of three.
    """
    from .read import MeasuringReader, Reader
    from . import lint, play
    from ..vanilla.metrics import engine_is_readable
    from .write import Writer
    plain: Reader = Reader(root)
    tiles: bool = engine_is_readable(root, plain.engine_files)
    reader: Reader = MeasuringReader(root) if tiles else plain
    return Hack("polished", reader,
                ctx=lint.build(root), measures=tiles,
                plays=play.Player(root), writes=Writer(root))
