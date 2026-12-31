"""What the studio hands the view: plain data, and nothing that knows how to draw.

Every byte the TUI shows arrives as one of these. They are the seam made
concrete — `Session` reads the repo and answers in these types; `grid.py` and
`forms.py` render them and open nothing. A dataclass here may know *what* a
marker is; it must never know where the file that says so lives.

Split out of :mod:`.session` when that module grew past the size where one file
is still one idea. The reading and writing is over there; this is only the shape
of the answers and of a session's refusals.
"""

from __future__ import annotations

import difflib
from dataclasses import dataclass, field

from pret_toolkit.shared import coords
from pret_toolkit.shared.edits import Edit
import crystal_studio_sdk.contract as contract
from . import tables
from crystal_studio_sdk.contract import Result

@dataclass(frozen=True)
class MapRef:
    const: str
    label: str

    def __str__(self) -> str:
        return self.label


@dataclass(frozen=True)
class MapGeometry:
    """A map's shape, and what stands on it. Everything needed to draw it, and
    nothing that knows how to draw."""
    label: str
    blocks: bytes
    height: int                                    # in blocks
    width: int                                     # in blocks
    swatches: tuple[contract.Swatch, ...]
    #: Coordinate tile -> marker glyph. Empty when the event header doesn't parse:
    #: the map still has a shape, and it is still worth looking at.
    marks: dict[coords.Tile, str]

    @property
    def size(self) -> tuple[int, int]:
        """Rows and columns, in coordinate tiles."""
        return coords.tile_size(self.height, self.width)


@dataclass(frozen=True)
class Draft:
    """A map that does not exist yet, and the form it would be made from.

    What comes back from the new-map form when you ask to *see* it rather than to
    make it. The picture goes on the main grid — full size, zoomable, scrollable —
    which is the whole reason the form gives it up rather than keeping a ten-row
    panel of its own: a route is forty blocks across, and a picture you can only
    see the top-left corner of cannot tell you the one thing you opened it to find
    out, which is whether the shape is right.

    The values ride along so the form can be handed back exactly as you left it.
    Nothing has been written; nothing is going to be until you say so.
    """
    values: dict[str, str]
    view: MapGeometry

    @property
    def label(self) -> str:
        return self.values.get("label", "").strip() or "the new map"


@dataclass(frozen=True)
class Selection:
    """The highlighted row of a table: an entry of a kind, or its "Add new…" row."""
    kind: contract.EntityKind
    #: None for the "Add new…" row.
    ref: contract.Ref | None


@dataclass(frozen=True)
class MapData:
    """One map, read off disk once, in a form the view can render without
    knowing what any of it means."""
    label: str
    const: str
    #: None only when the blocks themselves can't be read. A map whose *header*
    #: is broken still has geometry, and an `Unreadable` tab saying why.
    geometry: MapGeometry | None
    #: Why the header didn't parse, or the blocks couldn't be read. A map can
    #: have this *and* a geometry: the two failures are independent.
    error: str | None
    #: In tab order. A tab knows its own name, its table, whether it can be
    #: added to, and why it is read-only if it is — so the view iterates rather
    #: than consulting a list of tab names it would have to keep in step.
    tabs: list[tables.Tab]

    def tab(self, name: str) -> tables.Tab | None:
        return next((t for t in self.tabs if t.name == name), None)

    # -- the grid and the tables are one selection ----------------------------- #
    #
    # Both of these read the *rows*, and only the rows. A map's objects are laid
    # out twice — once as glyphs on the grid (`MapGeometry.marks`) and once as
    # table rows — and the temptation is to build this index from the glyphs,
    # since they are already keyed by tile. That would be a second enumeration of
    # the same event header, and a second enumeration is a chance to disagree with
    # the first: point at the third NPC, highlight the fourth. Deriving it from
    # the rows that carry the Refs means the index and the row cannot diverge,
    # because they are the same list.

    def at(self, tile: coords.Tile) -> tuple[contract.Ref, ...]:
        """Everything standing on this tile, in tab order.

        A tuple, not one Ref: two objects can share a tile — a signpost on the
        same square as the NPC in front of it — and `marks` cannot say so, because
        it is a dict keyed by tile and the second one silently overwrites the
        first. Here they both survive.
        """
        return tuple(row.ref for tab in self.tabs for row in tab.table[1]
                     if row.tile == tile and row.ref is not None)

    def tile_of(self, ref: contract.Ref) -> coords.Tile | None:
        """Where this row's object stands, if it stands anywhere. A connection is
        a property of the whole map edge and a wild encounter is not on the map at
        all, so for those the answer is None and the cursor stays where it is."""
        return next((row.tile for tab in self.tabs for row in tab.table[1]
                     if row.ref == ref), None)


@dataclass(frozen=True)
class Preview:
    """What an action *would* do. Nothing has been written.

    Holds the actual edits, so applying it writes exactly what was shown rather
    than re-deriving something that might differ.
    """
    action: contract.Action
    result: Result

    @property
    def edits(self) -> list[Edit]:
        return self.result.edits

    @property
    def summary(self) -> str:
        return self.result.summary

    @property
    def notes(self) -> list[str]:
        return self.result.notes

    @property
    def touches(self) -> list[str]:
        return [e.path for e in self.edits]

    def diff(self, context: int = 3) -> str:
        """Unified diff of every file this touches.

        A binary edit gets a line saying so. A `.blk` is one byte per block and
        there is nothing a diff of it could tell you that the grid didn't already
        show you in colour.
        """
        out: list[str] = []
        for e in self.edits:
            if e.binary:
                out.append(f"+++ b/{e.path}")
                out.append(f"@@ {e.detail} @@")
                continue
            before = (e.base or "").split("\n")
            after = e.new_text.split("\n")
            out.extend(difflib.unified_diff(
                before, after,
                fromfile=f"a/{e.path}", tofile=f"b/{e.path}",
                lineterm="", n=context,
            ))
        return "\n".join(out)


@dataclass(frozen=True)
class Finding:
    """One diagnostic, flattened for the view.

    The view is not handed a `Diagnostic`: it would have to know a `Severity`
    enum and, worse, would have to turn a map *const* into the *label* the map
    list is keyed by — and the only thing that can do that is the linter's
    context. So the session resolves it here and the view renders strings.
    """
    severity: str               # "error" | "warning" | "info"
    code: str
    message: str
    location: str
    map_label: str              # "" for a finding about no map in particular
    line: int

    @property
    def haystack(self) -> str:
        """Everything one filter box should match against, lowercased once."""
        return " ".join((self.severity, self.code, self.message,
                         self.location, self.map_label)).lower()


@dataclass(frozen=True)
class Mutation:
    """One entry in the history panel: what was done, and whether it can be
    taken back. See `Session.mutations` for why `blocked` is a sentence."""
    index: int                  # its position in the history, 0 = oldest
    summary: str
    files: list[tuple[str, str]]
    notes: list[str]
    #: Empty when this can be undone. Otherwise, why it can't — the file that
    #: moved under it, or the later mutation holding it down.
    blocked: str = ""
    #: What this change broke: findings that were not there before it landed. The
    #: history panel is the only place you can still see them attributed to the
    #: change that caused them, which is what makes it worth carrying here.
    introduced: list[Finding] = field(default_factory=list)

    @property
    def undoable(self) -> bool:
        return not self.blocked


class SessionError(RuntimeError):
    pass


class StaleWorld(SessionError):
    """The repo changed under us, so everything we believe about it is suspect.

    Not an error in the sense of a bug — it is the studio noticing that you (or
    git, or another tool) moved the ground it was standing on. It carries the
    files, because "something changed" is not actionable and
    `constants/trainer_constants.asm changed` is.
    """

    def __init__(self, paths: list[str]) -> None:
        self.paths = paths
        rest = f" and {len(paths) - 3} more" if len(paths) > 3 else ""
        super().__init__(
            f"{len(paths)} file(s) changed on disk since the studio last read the "
            f"repo ({', '.join(paths[:3])}{rest}). Everything it would check this "
            f"against is out of date, so it will not write. Press r to re-read.")
