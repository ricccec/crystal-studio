"""Writing a change, taking it back, and knowing when you can't.

Undo is the one part of the studio whose correctness is not visible from its own
code. Everything else either works or throws. An undo that is subtly wrong *puts
a file back*, and the file it puts back is plausible.

Two rules, and the second is the one people get wrong.

**Undone whole, or not at all.** Every file a mutation wrote is checked against
exactly what we wrote there, and the checking loop finishes before the restoring
loop begins. So a mutation that wrote `A.asm` and `B.asm`, with `B.asm` since edited
by hand, leaves `A.asm` alone too. One file that moved guards the whole change,
because half a paired warp is worse than either warp.

**Content, never order.** An undo is legal if the bytes are still ours — not if
nothing has happened since. That is why the studio needs no "checkpoint" in its
history, and why pressing `r` cannot invalidate an undo: a mutation whose file you
have since edited by hand refuses of its own accord, and says which file and why.
Ordering rules would have been an approximation of this, and a worse one.
"""

from __future__ import annotations

import difflib
from dataclasses import dataclass, field
from pathlib import Path

from pret_toolkit.shared.edits import Edit, apply_edits

from .model import Finding, Mutation


@dataclass
class Applied:
    """The record of one action's writes, and everything needed to take them back."""
    summary: str
    paths: list[str]
    #: path -> what was there before. None means the file did not exist, so
    #: undoing means deleting it again. `bytes` for a file that is not text —
    #: the whole point of adding a map is that one of its files is a `.blk`.
    undo_to: dict[str, str | bytes | None] = field(
        default_factory=dict[str, str | bytes | None])
    #: path -> what we wrote. Undo refuses if the file no longer matches this.
    wrote: dict[str, str | bytes] = field(default_factory=dict[str, str | bytes])
    notes: list[str] = field(default_factory=list[str])
    #: The map to be looking at now, if this action made one.
    select: str | None = None
    #: Findings that were not there before this landed — i.e. **what this change
    #: broke**. The backstop for the one thing a fresh model cannot catch: a
    #: mutation that read the repo correctly and reasoned about it wrongly. The
    #: linter already runs after every write, so knowing this costs a set
    #: difference, and it turns "it applied" into "it applied, and here is what it
    #: cost you".
    introduced: list[Finding] = field(default_factory=list[Finding])

    def touched(self) -> list[tuple[str, str]]:
        """`(path, which lines)` for every file this wrote.

        The line numbers are of the file *as it now stands*, which is the file
        you would open to look at them. A created file says so; a binary one says
        how big it is, because a diff of a `.blk` is one byte per block and could
        tell you nothing the grid didn't already show you in colour.
        """
        out: list[tuple[str, str]] = []
        for rel in self.paths:
            before, after = self.undo_to.get(rel), self.wrote.get(rel)
            if before is None:
                out.append((rel, "created"))
            elif isinstance(after, bytes) or isinstance(before, bytes):
                out.append((rel, f"{len(after or b'')} bytes"))
            else:
                out.append((rel, _ranges(before, after or "")))
        return out

    def write_edits(self, root: Path, edits: list[Edit]) -> None:
        """Write `edits` into the tree, keeping what each file held before and
        what it holds now. Raises `StaleEdit` if a file has changed since its
        edit was computed."""
        for e in edits:
            path: Path = root / e.path
            self.undo_to[e.path] = _read_content(path, e.binary)
            self.wrote[e.path] = e.data if e.binary else e.new_text  # type: ignore[assignment]
        apply_edits(root, edits, dry_run=False)


def _ranges(before: str, after: str) -> str:
    """Which lines of `after` differ from `before`, as "12-18, 40"."""
    lines = [
        (i + 1)
        for group in difflib.SequenceMatcher(
            None, before.split("\n"), after.split("\n"), autojunk=False
        ).get_opcodes()
        if group[0] != "equal"
        for i in range(group[3], max(group[4], group[3] + 1))
    ]
    if not lines:
        return "no change"

    spans: list[tuple[int, int]] = []
    start = last = lines[0]
    for n in lines[1:]:
        if n == last + 1:
            last = n
            continue
        spans.append((start, last))
        start = last = n
    spans.append((start, last))
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in spans)


def _read_content(path: Path, binary: bool) -> str | bytes | None:
    """What is in a file, in the units the edit that wrote it speaks. None if it
    isn't there — which is a state an undo has to be able to restore."""
    if not path.exists():
        return None
    return path.read_bytes() if binary else path.read_text()


def mutations(root: Path, history: list[Applied]) -> list[Mutation]:
    """Everything written this session, oldest first, and whether each can still be
    taken back.

    Two things can stop an undo, and both are worth stating rather than greying out
    a button. A **later mutation touched the same file**, so putting this one's text
    back would wipe that one out — the fix is to undo the later one first, and this
    says which. Or the **file has changed since we wrote it**, which means somebody
    else did, in their editor or in another tool, and restoring our idea of "before"
    would throw their work away. Neither is an error. Both are reasons.
    """
    out = []
    for i, applied in enumerate(history):
        later = {p for a in history[i + 1:] for p in a.paths}
        clash = sorted(set(applied.paths) & later)
        moved = [rel for rel, written in applied.wrote.items()
                 if _read_content(root / rel, isinstance(written, bytes)) != written]

        if clash:
            blocked = (f"{clash[0]} was written again by a later change — "
                       f"undo that one first")
        elif moved:
            blocked = (f"{moved[0]} has changed since this was applied, so "
                       f"undoing would discard whatever changed it")
        else:
            blocked = ""

        out.append(Mutation(index=i, summary=applied.summary,
                            files=applied.touched(), notes=applied.notes,
                            blocked=blocked, introduced=applied.introduced))
    return out


def restore(root: Path, applied: Applied) -> None:
    """Put back what one mutation replaced. The caller has already established, via
    :func:`mutations`, that it may."""
    for rel, before in applied.undo_to.items():
        path = root / rel
        if before is None:
            path.unlink(missing_ok=True)
        elif isinstance(before, bytes):
            path.write_bytes(before)
        else:
            path.write_text(before)
