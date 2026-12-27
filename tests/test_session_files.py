#!/usr/bin/env python3
"""An edit and an undo keep the session's copy of the files equal to what is on disk.

The adapter is a fake loaded through `hack_path`: it claims any tree and keeps the
read-only view it was handed. The checks read the session's copy through that view,
and the disk by path. The files that are changed behind the session's back are `.txt`
files, which the drift sweep does not watch.

A test marked `expected_failure` must fail on its own assertion, and one that
passes while still marked fails the file.

    PYTHONDONTWRITEBYTECODE=1 python tests/test_session_files.py
    PYTHONDONTWRITEBYTECODE=1 python tests/test_session_files.py --runxfail   # markers ignored
"""

from __future__ import annotations

import resource
import sys
import tempfile
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from pret_toolkit.asmedit.linemodel.file_text import AsmPath  # noqa: E402
from pret_toolkit.asmedit.linemodel.line import LineId  # noqa: E402
from pret_toolkit.shared.edits import Edit  # noqa: E402
from crystal_studio_sdk.contract import Action, DataPath, ParsedTree, Result  # noqa: E402
from crystal_studio.adapterchoice import AdapterFailed  # noqa: E402
from crystal_studio.session import (Preview, Session, SessionError,  # noqa: E402
                                    StaleWorld)

ADAPTER_NAME = "fake_files"
#: A tree holding this file is one the adapter fails to build on.
BROKEN_MARKER = "adapter-broken"
FAKE_CLAIM = f'''\
from crystal_studio_sdk.contract import Hack


class _Reads:
    def __init__(self, files):
        self.handed_files = files


class _Writes:
    def forget(self):
        pass


def claims(root):
    return True


def build_hack(root, files):
    if (root / "{BROKEN_MARKER}").exists():
        raise ValueError("the adapter does not open this tree")
    return Hack("{ADAPTER_NAME}", _Reads(files), writes=_Writes())
'''

FIRST = "first.txt"
SECOND = "second.txt"
CREATED = "created.txt"
TOWN = "maps/Town.asm"
#: One file for each of two edits that share none.
EARLIER = "maps/Earlier.asm"
LATER = "maps/Later.asm"
FIRST_BEFORE = "first before\n"
FIRST_AFTER = "first after\n"
SECOND_BEFORE = "second before\n"
SECOND_AFTER = "second after\n"
CREATED_TEXT = "created by the edit\n"
TOWN_BEFORE = "Town:\n\tdb 1\n\tdb 2\n"
TOWN_AFTER = "Town:\n\tdb 1\n\tdb 3\n\tdb 2\n"
OUTSIDE = "written outside the studio\n"
READ_ONLY = 0o444
#: The bytes a file may grow to while writes are cut short.
SHORT_SIZE = 3

TestFn = Callable[[], None]
_EXPECTED_FAILURES: dict[str, str] = {}


def expected_failure(reason: str) -> Callable[[TestFn], TestFn]:
    def register(fn: TestFn) -> TestFn:
        _EXPECTED_FAILURES[fn.__name__] = reason
        return fn
    return register


def need(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def rewrite(path: str, before: str | None, after: str) -> Edit:
    """An edit of `path` that was computed from `before`; None names no base."""
    return Edit(path, True, f"rewrite {path}", new_text=after, base=before)


def apply_file_edits(session: Session, *edits: Edit) -> None:
    action: Action = Action()
    result: Result = Result("edit files", edits=list(edits))
    preview: Preview = Preview(action, result)
    session.apply(preview)


def apply_first_and_second_rewrites(session: Session) -> None:
    first: Edit = rewrite(FIRST, FIRST_BEFORE, FIRST_AFTER)
    second: Edit = rewrite(SECOND, SECOND_BEFORE, SECOND_AFTER)
    apply_file_edits(session, first, second)


@contextmanager
def open_session() -> Generator[Session]:
    with tempfile.TemporaryDirectory() as scratch:
        adapter_dir: Path = Path(scratch) / ADAPTER_NAME
        adapter_dir.mkdir()
        (adapter_dir / "claim.py").write_text(FAKE_CLAIM)
        root: Path = Path(scratch) / "tree"
        (root / "maps").mkdir(parents=True)
        (root / FIRST).write_text(FIRST_BEFORE)
        (root / SECOND).write_text(SECOND_BEFORE)
        (root / TOWN).write_text(TOWN_BEFORE)
        (root / EARLIER).write_text(FIRST_BEFORE)
        (root / LATER).write_text(SECOND_BEFORE)
        session: Session = Session(root, adapter_dir, adapter=ADAPTER_NAME)
        yield session


def view_of(session: Session) -> ParsedTree:
    """The view the adapter of the session's current mount was handed."""
    reads: Any = session.hack.reads
    return cast(ParsedTree, reads.handed_files)


def read_through_view(session: Session, path: str) -> str | None:
    view: ParsedTree = view_of(session)
    data_path: DataPath = DataPath(path)
    content: bytes | None = view.read_content(data_path)
    return None if content is None else content.decode()


def read_disk(session: Session, path: str) -> str | None:
    file: Path = session.root / path
    return file.read_text() if file.exists() else None


def line_ids(session: Session, path: str) -> tuple[LineId, ...]:
    view: ParsedTree = view_of(session)
    asm_path: AsmPath = AsmPath(path)
    return tuple(line.id for line in view.read_file(asm_path).lines)


def need_disk(session: Session, path: str, expected: str | None, message: str) -> None:
    on_disk: str | None = read_disk(session, path)
    need(on_disk == expected, f"{message}: the disk holds {on_disk!r} in {path}")


def need_view(session: Session, path: str, expected: str | None, message: str) -> None:
    seen: str | None = read_through_view(session, path)
    need(seen == expected, f"{message}: the view reads {seen!r} in {path}")


def raised_by(call: Callable[[], object]) -> Exception | None:
    try:
        call()
    except Exception as exc:
        return exc
    return None


# --- an edit ----------------------------------------------------------------

def test_edit_of_a_held_file_changed_outside_writes_nothing() -> None:
    with open_session() as session:
        read_through_view(session, SECOND)
        (session.root / SECOND).write_text(OUTSIDE)
        first: Edit = rewrite(FIRST, FIRST_BEFORE, FIRST_AFTER)
        second: Edit = rewrite(SECOND, None, SECOND_AFTER)
        refusal: Exception | None = raised_by(lambda: apply_file_edits(session, first, second))
        need(isinstance(refusal, StaleWorld),
             f"the edit of a file changed outside was not refused as stale: {refusal!r}")
        need(SECOND in str(refusal), f"the refusal does not name {SECOND}: {refusal}")
        need_disk(session, SECOND, OUTSIDE, "the outside change was overwritten")
        need_disk(session, FIRST, FIRST_BEFORE, "the other file was written")
        need(not session.can_undo, "the refused edit is in the history")


def test_edit_does_not_recreate_a_held_file_deleted_outside() -> None:
    with open_session() as session:
        read_through_view(session, FIRST)
        (session.root / FIRST).unlink()
        change: Edit = rewrite(FIRST, None, FIRST_AFTER)
        refusal: Exception | None = raised_by(lambda: apply_file_edits(session, change))
        need(isinstance(refusal, StaleWorld),
             f"the edit of a file deleted outside was not refused as stale: {refusal!r}")
        need_disk(session, FIRST, None, "the deleted file was created again")


def test_view_reads_what_an_edit_wrote() -> None:
    with open_session() as session:
        read_through_view(session, FIRST)
        change: Edit = rewrite(FIRST, FIRST_BEFORE, FIRST_AFTER)
        apply_file_edits(session, change)
        need_view(session, FIRST, FIRST_AFTER, "the edit did not reach the copy")


def test_copy_holds_a_file_an_edit_created() -> None:
    with open_session() as session:
        change: Edit = rewrite(CREATED, None, CREATED_TEXT)
        apply_file_edits(session, change)
        (session.root / CREATED).write_text(OUTSIDE)
        need_view(session, CREATED, CREATED_TEXT, "the copy does not hold the created file")


def test_stale_second_file_leaves_the_first_unwritten() -> None:
    with open_session() as session:
        (session.root / SECOND).write_text(OUTSIDE)
        refusal: Exception | None = raised_by(lambda: apply_first_and_second_rewrites(session))
        need(isinstance(refusal, SessionError), f"the edit was not refused: {refusal!r}")
        need_disk(session, FIRST, FIRST_BEFORE,
                  "the first file was written although the second is stale")
        need_disk(session, SECOND, OUTSIDE, "the outside change was overwritten")
        need(not session.can_undo, "the refused edit is in the history")


def test_write_that_fails_half_way_leaves_the_copy_at_the_disk() -> None:
    with open_session() as session:
        read_through_view(session, FIRST)
        read_through_view(session, SECOND)
        (session.root / SECOND).chmod(READ_ONLY)
        failure: Exception | None = raised_by(lambda: apply_first_and_second_rewrites(session))
        need(failure is not None, "writing a read-only file did not fail")
        need_disk(session, FIRST, FIRST_AFTER, "the first file was not written")
        need_disk(session, SECOND, SECOND_BEFORE, "a read-only file was written")
        need_view(session, FIRST, FIRST_AFTER, "the copy is behind the disk")
        need_view(session, SECOND, SECOND_BEFORE, "the copy is ahead of the disk")


def test_edit_of_an_unwatched_file_does_not_stop_the_next_edit() -> None:
    with open_session() as session:
        first: Edit = rewrite(FIRST, FIRST_BEFORE, FIRST_AFTER)
        second: Edit = rewrite(SECOND, SECOND_BEFORE, SECOND_AFTER)
        apply_file_edits(session, first)
        refusal: Exception | None = raised_by(lambda: apply_file_edits(session, second))
        need(refusal is None, f"the next edit was refused: {refusal!r}")
        need_disk(session, SECOND, SECOND_AFTER, "the next edit was not written")


# --- an undo ----------------------------------------------------------------

def test_undo_restores_the_line_ids() -> None:
    with open_session() as session:
        # Bytes first: lines parsed from held bytes get ids the parse cache does not hold.
        read_through_view(session, TOWN)
        ids_before: tuple[LineId, ...] = line_ids(session, TOWN)
        change: Edit = rewrite(TOWN, TOWN_BEFORE, TOWN_AFTER)
        apply_file_edits(session, change)
        need_view(session, TOWN, TOWN_AFTER, "the edit did not reach the copy")
        session.undo()
        need_view(session, TOWN, TOWN_BEFORE, "the undo did not reach the copy")
        need_disk(session, TOWN, TOWN_BEFORE, "the disk was not written back")
        ids_after: tuple[LineId, ...] = line_ids(session, TOWN)
        need(ids_after == ids_before,
             f"the lines came back under other ids: {ids_before} became {ids_after}")


def test_undo_removes_a_created_file_from_disk_and_copy() -> None:
    with open_session() as session:
        change: Edit = rewrite(CREATED, None, CREATED_TEXT)
        apply_file_edits(session, change)
        read_through_view(session, CREATED)
        session.undo()
        need_disk(session, CREATED, None, "the created file was not removed")
        need_view(session, CREATED, None, "the copy still holds the removed file")


def test_undo_is_refused_when_the_disk_differs_from_the_held_version() -> None:
    with open_session() as session:
        apply_first_and_second_rewrites(session)
        session.reload()
        (session.root / SECOND).write_text(OUTSIDE)
        read_through_view(session, SECOND)
        (session.root / SECOND).write_text(SECOND_AFTER)
        refusal: Exception | None = raised_by(session.undo)
        need(isinstance(refusal, SessionError),
             f"the undo went ahead over a version the copy does not hold: {refusal!r}")
        need_disk(session, FIRST, FIRST_AFTER, "a refused undo wrote a file")
        need_disk(session, SECOND, SECOND_AFTER, "a refused undo wrote a file")
        need(session.can_undo, "the refused undo left the history")


def test_undo_that_fails_half_way_leaves_the_copy_at_the_disk() -> None:
    with open_session() as session:
        read_through_view(session, FIRST)
        read_through_view(session, SECOND)
        apply_first_and_second_rewrites(session)
        (session.root / SECOND).chmod(READ_ONLY)
        failure: Exception | None = raised_by(session.undo)
        need(failure is not None, "writing a read-only file did not fail")
        need_disk(session, FIRST, FIRST_BEFORE, "the first file was not put back")
        need_disk(session, SECOND, SECOND_AFTER, "a read-only file was written")
        need_view(session, FIRST, FIRST_BEFORE, "the copy and the disk differ")
        need_view(session, SECOND, SECOND_AFTER, "the copy and the disk differ")


def test_undo_of_an_earlier_edit_leaves_the_later_file() -> None:
    with open_session() as session:
        read_through_view(session, LATER)
        earlier: Edit = rewrite(EARLIER, FIRST_BEFORE, FIRST_AFTER)
        later: Edit = rewrite(LATER, SECOND_BEFORE, SECOND_AFTER)
        apply_file_edits(session, earlier)
        apply_file_edits(session, later)
        session.undo_at(0)
        need_disk(session, EARLIER, FIRST_BEFORE, "the earlier edit was not undone")
        need_disk(session, LATER, SECOND_AFTER, "the later edit's file was put back")
        need_view(session, LATER, SECOND_AFTER, "the later edit's file was put back")


@contextmanager
def writes_cut_short() -> Generator[None]:
    """A write stops after `SHORT_SIZE` bytes of a file and raises `OSError`, as
    on a full disk. The operating system does it: it is the process's file size
    limit, and Python ignores the signal that comes with it."""
    soft, hard = resource.getrlimit(resource.RLIMIT_FSIZE)
    resource.setrlimit(resource.RLIMIT_FSIZE, (SHORT_SIZE, hard))
    try:
        yield
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, (soft, hard))


def test_undo_that_leaves_a_file_short_leaves_the_copy_at_the_disk() -> None:
    with open_session() as session:
        change: Edit = rewrite(FIRST, FIRST_BEFORE, FIRST_AFTER)
        apply_file_edits(session, change)
        with writes_cut_short():
            failure: Exception | None = raised_by(session.undo)
        need(isinstance(failure, OSError), f"the cut write did not fail: {failure!r}")
        short: str = FIRST_BEFORE[:SHORT_SIZE]
        need_disk(session, FIRST, short, "the write was not cut short")
        need_view(session, FIRST, short, "the copy and the disk differ")


def test_undo_of_a_read_only_file_keeps_the_line_ids_of_the_edit() -> None:
    with open_session() as session:
        change: Edit = rewrite(TOWN, TOWN_BEFORE, TOWN_AFTER)
        apply_file_edits(session, change)
        ids_edited: tuple[LineId, ...] = line_ids(session, TOWN)
        (session.root / TOWN).chmod(READ_ONLY)
        failure: Exception | None = raised_by(session.undo)
        need(isinstance(failure, OSError), f"writing a read-only file answered {failure!r}")
        need_view(session, TOWN, TOWN_AFTER, "the copy and the disk differ")
        ids_after: tuple[LineId, ...] = line_ids(session, TOWN)
        need(ids_after == ids_edited,
             f"the untouched file came back under other ids: {ids_edited} became {ids_after}")


def test_edit_after_a_failed_reread_shows_in_the_view() -> None:
    with open_session() as session:
        read_through_view(session, FIRST)
        (session.root / BROKEN_MARKER).write_text("")
        failure: Exception | None = raised_by(session.reload)
        need(isinstance(failure, AdapterFailed), f"the re-read answered {failure!r}")
        change: Edit = rewrite(FIRST, FIRST_BEFORE, FIRST_AFTER)
        apply_file_edits(session, change)
        need_view(session, FIRST, FIRST_AFTER, "the edit did not reach the view")


def test_edit_made_before_a_reread_can_still_be_undone() -> None:
    with open_session() as session:
        change: Edit = rewrite(FIRST, FIRST_BEFORE, FIRST_AFTER)
        apply_file_edits(session, change)
        session.reload()
        refusal: Exception | None = raised_by(session.undo)
        need(refusal is None, f"the undo after a re-read was refused: {refusal!r}")
        need_disk(session, FIRST, FIRST_BEFORE, "the disk was not written back")
        need_view(session, FIRST, FIRST_BEFORE, "the undo did not reach the view")


def test_undo_after_a_reread_reaches_the_new_copy() -> None:
    with open_session() as session:
        change: Edit = rewrite(FIRST, FIRST_BEFORE, FIRST_AFTER)
        apply_file_edits(session, change)
        session.reload()
        read_through_view(session, FIRST)
        session.undo()
        need_view(session, FIRST, FIRST_BEFORE, "the undo did not reach the new copy")


def collect_tests() -> list[tuple[str, TestFn]]:
    return [(name, cast(TestFn, value)) for name, value in globals().items()
            if name.startswith("test_") and callable(value)]


def main(argv: list[str]) -> int:
    run_markers_ignored: bool = "--runxfail" in argv
    unexpected: int = 0
    for name, fn in collect_tests():
        reason: str | None = _EXPECTED_FAILURES.get(name)
        marked: bool = reason is not None and not run_markers_ignored
        try:
            fn()
        except AssertionError as exc:
            if marked:
                print(f"  ok   {name} (expected failure: {reason})")
            else:
                print(f"  FAIL {name}: {exc}")
                unexpected += 1
            continue
        except Exception as exc:
            print(f"  FAIL {name}: {type(exc).__name__}: {exc}")
            unexpected += 1
            continue
        if marked:
            print(f"  FAIL {name}: passes while marked as an expected failure; "
                  "remove its expected_failure decorator")
            unexpected += 1
        else:
            print(f"  ok   {name}")
    print(f"\n{'FAILURES: ' + str(unexpected) if unexpected else 'all ok'}")
    return 1 if unexpected else 0


if __name__ == "__main__":
    exit_code: int = main(sys.argv[1:])
    sys.exit(exit_code)
