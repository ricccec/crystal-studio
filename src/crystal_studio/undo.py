"""Writing a change, taking it back, and knowing when you can't.

Undo is the one part of the studio whose correctness is not visible from its own
code. Everything else either works or throws. An undo that is subtly wrong *puts
a file back*, and the file it puts back is plausible.

Three rules, and the second is the one people get wrong.

**Undone whole, or not at all.** Every file a mutation wrote is checked against
exactly what we wrote there, and the checking loop finishes before the restoring
loop begins. So a mutation that wrote `A.asm` and `B.asm`, with `B.asm` since edited
by hand, leaves `A.asm` alone too. One file that moved guards the whole change,
because half a paired warp is worse than either warp.

**Content, never order.** An undo is legal if each file still holds the bytes we
wrote, and the session's copy, where it holds the file, agrees with the disk — not
if nothing has happened since. That is why the studio needs no "checkpoint" in its
history, and why pressing `r` cannot invalidate an undo: a mutation whose file you
have since edited by hand refuses of its own accord, and says which file and why.
Ordering rules would have been an approximation of this, and a worse one.

**The session's copy of the files follows the disk.** Before a change or an undo
writes over a file the copy holds, the disk is compared with the version held.
Every write goes into the copy too, one that fails half-way included. A change
keeps the version of each file from before it, and undo restores that version.
"""

from __future__ import annotations

import difflib
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

from crystal_studio_sdk.contract import DataPath, LoadedTree, SavedFile
from pret_toolkit.shared.edits import Edit, apply_edits, require_fresh_base

from .model import Finding, Mutation, StaleWorld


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
    #: What the copy held of each file before. Undo restores these.
    saved: list[SavedFile] = field(default_factory=list[SavedFile])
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

    def write_edits(self, root: Path, files: LoadedTree, edits: list[Edit]) -> None:
        """Write `edits` into the tree and into the copy `files`, keeping what
        each file held before and what it holds now.

        Every file is checked before the first is written: raises `StaleWorld` if
        one the copy holds has changed on disk, and `StaleEdit` if one has changed
        since its edit was computed."""
        paths: list[DataPath] = [DataPath(e.path) for e in edits]
        _require_disk_matches_copy(files, paths)
        for e in edits:
            require_fresh_base(root, e)
        for e in edits:
            self._keep_versions(root, files, e)
        try:
            apply_edits(root, edits, dry_run=False)
        finally:
            _copy_from_disk(root, files, paths)

    def _keep_versions(self, root: Path, files: LoadedTree, edit: Edit) -> None:
        self.undo_to[edit.path] = _read_content(root / edit.path, edit.binary)
        self.wrote[edit.path] = edit.data if edit.binary else edit.new_text  # type: ignore[assignment]
        path: DataPath = DataPath(edit.path)
        files.read_content(path)  # the copy holds it, so there is a version to save
        saved: SavedFile = files.save_file(path)
        self.saved.append(saved)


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


def _require_disk_matches_copy(files: LoadedTree, paths: list[DataPath]) -> None:
    moved: list[str] = [path for path in paths if files.has_changed_on_disk(path)]
    if moved:
        raise StaleWorld(moved)


def _copy_from_disk(root: Path, files: LoadedTree, paths: list[DataPath]) -> None:
    """Make the copy hold what the disk does, for each path that is a file."""
    for path in paths:
        written: Path = root / path
        if written.is_file():
            content: bytes = written.read_bytes()
            files.write_file(path, content)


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


def restore(root: Path, files: LoadedTree, applied: Applied) -> None:
    """Put back what one mutation replaced, on disk and in the copy `files`. The
    caller has already established, via :func:`mutations`, that it may.

    Raises `StaleWorld`, restoring nothing, if a file the copy holds has changed
    on disk."""
    paths: list[DataPath] = [DataPath(rel) for rel in applied.paths]
    _require_disk_matches_copy(files, paths)
    for saved in applied.saved:
        if applied.undo_to[saved.path] is None:
            _remove_created(root, files, saved)
        else:
            _write_back(root, files, saved)


def _remove_created(root: Path, files: LoadedTree, saved: SavedFile) -> None:
    (root / saved.path).unlink(missing_ok=True)
    files.restore_file(saved)


def _write_back(root: Path, files: LoadedTree, saved: SavedFile) -> None:
    """Restore the saved version in the copy and write it to disk. A write that
    fails leaves the copy at what the disk holds: the version it had, where the
    disk was not touched."""
    current: SavedFile = files.save_file(saved.path)
    files.restore_file(saved)
    content: bytes = cast(bytes, files.read_content(saved.path))  # the file existed
    try:
        (root / saved.path).write_bytes(content)
    except OSError:
        files.restore_file(current)
        if files.has_changed_on_disk(saved.path):
            _copy_from_disk(root, files, [DataPath(saved.path)])
        raise
