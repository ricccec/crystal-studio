#!/usr/bin/env python3
"""After an edit or an undo, the session's copy of the files, what the reader
shows and what the linter reports are what is on disk.

For the copy, the adapter is a fake loaded through `hack_path`: it claims any tree and keeps the
read-only view it was handed. The checks read the session's copy through that view,
and the disk by path. The files that are changed behind the session's back are `.txt`
files, which the drift sweep does not watch.

The tests of what the reader shows and the linter reports after a write use the
real adapters instead, on a copy of the source files of each family checkout, which
`pret-test` pins: one copy per tree for the whole file, whose changed files are put
back after each test.

A test marked `expected_failure` must fail on its own assertion, and one that
passes while still marked fails the file.

    PYTHONDONTWRITEBYTECODE=1 python tests/test_session_files.py
    PYTHONDONTWRITEBYTECODE=1 python tests/test_session_files.py --runxfail   # markers ignored
"""

from __future__ import annotations

import resource
import shutil
import sys
import tempfile
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any, NamedTuple, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from pret_toolkit.asmedit.linemodel.file_text import AsmPath  # noqa: E402
from pret_toolkit.asmedit.linemodel.line import LineId  # noqa: E402
from pret_toolkit.shared import caches, paths, world  # noqa: E402
from pret_toolkit.shared.edits import Edit  # noqa: E402
from crystal_studio_sdk.contract import (Action, AddEntity, DataPath,  # noqa: E402
                                        DeleteEntity, Diagnostic, EditEntity, Entity,
                                        EntityKind, FieldName, FieldValues, Form,
                                        Intent, LoadedTree, MapConst, MapLabel,
                                        ParsedTree, ReadOnlyTree, Ref, Result,
                                        SourceText)
from crystal_studio.adapterchoice import AdapterFailed  # noqa: E402
from crystal_studio.session import (Preview, Session, SessionError,  # noqa: E402
                                    StaleWorld)

ADAPTER_NAME = "fake_files"
#: A tree holding this file is one the adapter fails to build on.
BROKEN_MARKER = "adapter-broken"
#: A tree holding this file is mounted without a write adapter.
READ_ONLY_MARKER = "adapter-read-only"
#: A tree holding this file is mounted with a writer that keeps no caches.
PLAIN_MARKER = "adapter-keeps-nothing"
#: A tree holding this file lists its maps' words as entities.
SPEAKS_MARKER = "adapter-speaks"
REFUSED_MAP = "Refused"
REFUSAL = "that map is not for changing"
FIRST = "first.txt"
FAKE_CLAIM = f'''\
from crystal_studio_sdk.contract import (Entity, EntityKind, EntitySchema, FieldName,
                                        FieldType, Hack, Ref, Refused)
from crystal_studio_sdk.contract.schema import Field

TEXT = EntitySchema(EntityKind.TEXT, (Field(FieldName("text"), "text", FieldType.LINES),),
                    has_position=False, deletable=False)


class _Reads:
    def __init__(self, root, files):
        self.root = root
        self.handed_files = files

    def list_schemas(self):
        if not (self.root / "{SPEAKS_MARKER}").exists():
            return ()
        return (TEXT,)

    def list_entities(self, map, kind):
        if not (self.root / "{SPEAKS_MARKER}").exists() or kind != EntityKind.TEXT:
            raise AssertionError(f"the tree lists no {{kind}}")
        return [Entity(kind, Ref("text", (map, map, 1)), {{FieldName("text"): "Hi"}})]


class _ChoicesForm:
    """Its one list is what the writer last read of `{FIRST}`."""

    def __init__(self, writes):
        self.writes = writes

    def list_choices(self, field, typed, current_values):
        return [self.writes.read_first()]


class _Writes:
    """Keeps what it has read until it is told to forget it."""

    def __init__(self, root):
        self.root = root
        self.first = None

    def read_first(self):
        if self.first is None:
            self.first = (self.root / "{FIRST}").read_text()
        return self.first

    def open_form(self, intent):
        if intent.map == "{REFUSED_MAP}":
            raise Refused("{REFUSAL}")
        return _ChoicesForm(self)

    def warm(self):
        self.read_first()

    def forget(self):
        self.first = None


class _PlainWrites:
    """A writer that keeps nothing, so it has nothing to warm or forget."""

    def open_form(self, intent):
        return _ChoicesForm(self)


def claims(root):
    return True


def build_hack(root, files):
    if (root / "{BROKEN_MARKER}").exists():
        raise ValueError("the adapter does not open this tree")
    writes = _Writes(root)
    if (root / "{PLAIN_MARKER}").exists():
        writes = _PlainWrites()
    if (root / "{READ_ONLY_MARKER}").exists():
        writes = None
    return Hack("{ADAPTER_NAME}", _Reads(root, files), writes=writes)
'''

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


class NoChange(Action):
    """An action that is only what the contract asks of one."""

    def describe_change(self) -> str:
        return "edit files"

    def compute_edits(self, tree: ParsedTree) -> Result:
        return Result("edit files")


def apply_preview(session: Session, preview: Preview) -> str | None:
    """Apply, and answer the map to look at next. A session that asks the action
    for more than the contract's `Action` has fails on an assertion."""
    try:
        return session.apply(preview).select
    except AttributeError as exc:
        if "selects" not in str(exc):
            raise
        raise AssertionError(f"apply asks more of an action than the contract: {exc}")


def apply_file_edits(session: Session, *edits: Edit) -> None:
    action: Action = NoChange()
    result: Result = Result("edit files", edits=list(edits))
    preview: Preview = Preview(action, result)
    apply_preview(session, preview)


def open_intent(session: Session, intent: Intent) -> Form:
    need(hasattr(session, "open_form"), "Session.open_form is not built yet")
    return getattr(session, "open_form")(intent)


def submit_intent(session: Session, intent: Intent, **values: str) -> Action:
    """The change an intent's form comes to, with `values` over what it opened with."""
    form: Form = open_intent(session, intent)
    typed: FieldValues = {FieldName(name): SourceText(value)
                          for name, value in values.items()}
    return form.submit({**form.initial_values, **typed})


def apply_first_and_second_rewrites(session: Session) -> None:
    first: Edit = rewrite(FIRST, FIRST_BEFORE, FIRST_AFTER)
    second: Edit = rewrite(SECOND, SECOND_BEFORE, SECOND_AFTER)
    apply_file_edits(session, first, second)


@contextmanager
def open_session(*markers: str) -> Generator[Session]:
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
        for marker in markers:
            (root / marker).write_text("")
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

@expected_failure("a write asks an action only what the contract's Action answers")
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


@expected_failure("a write asks an action only what the contract's Action answers")
def test_edit_does_not_recreate_a_held_file_deleted_outside() -> None:
    with open_session() as session:
        read_through_view(session, FIRST)
        (session.root / FIRST).unlink()
        change: Edit = rewrite(FIRST, None, FIRST_AFTER)
        refusal: Exception | None = raised_by(lambda: apply_file_edits(session, change))
        need(isinstance(refusal, StaleWorld),
             f"the edit of a file deleted outside was not refused as stale: {refusal!r}")
        need_disk(session, FIRST, None, "the deleted file was created again")


@expected_failure("a write asks an action only what the contract's Action answers")
def test_view_reads_what_an_edit_wrote() -> None:
    with open_session() as session:
        read_through_view(session, FIRST)
        change: Edit = rewrite(FIRST, FIRST_BEFORE, FIRST_AFTER)
        apply_file_edits(session, change)
        need_view(session, FIRST, FIRST_AFTER, "the edit did not reach the copy")


@expected_failure("a write asks an action only what the contract's Action answers")
def test_copy_holds_a_file_an_edit_created() -> None:
    with open_session() as session:
        change: Edit = rewrite(CREATED, None, CREATED_TEXT)
        apply_file_edits(session, change)
        (session.root / CREATED).write_text(OUTSIDE)
        need_view(session, CREATED, CREATED_TEXT, "the copy does not hold the created file")


@expected_failure("a write asks an action only what the contract's Action answers")
def test_stale_second_file_leaves_the_first_unwritten() -> None:
    with open_session() as session:
        (session.root / SECOND).write_text(OUTSIDE)
        refusal: Exception | None = raised_by(lambda: apply_first_and_second_rewrites(session))
        need(isinstance(refusal, SessionError), f"the edit was not refused: {refusal!r}")
        need_disk(session, FIRST, FIRST_BEFORE,
                  "the first file was written although the second is stale")
        need_disk(session, SECOND, OUTSIDE, "the outside change was overwritten")
        need(not session.can_undo, "the refused edit is in the history")


@expected_failure("a write asks an action only what the contract's Action answers")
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


@expected_failure("a write asks an action only what the contract's Action answers")
def test_edit_of_an_unwatched_file_does_not_stop_the_next_edit() -> None:
    with open_session() as session:
        first: Edit = rewrite(FIRST, FIRST_BEFORE, FIRST_AFTER)
        second: Edit = rewrite(SECOND, SECOND_BEFORE, SECOND_AFTER)
        apply_file_edits(session, first)
        refusal: Exception | None = raised_by(lambda: apply_file_edits(session, second))
        need(refusal is None, f"the next edit was refused: {refusal!r}")
        need_disk(session, SECOND, SECOND_AFTER, "the next edit was not written")


# --- an undo ----------------------------------------------------------------

@expected_failure("a write asks an action only what the contract's Action answers")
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


@expected_failure("a write asks an action only what the contract's Action answers")
def test_undo_removes_a_created_file_from_disk_and_copy() -> None:
    with open_session() as session:
        change: Edit = rewrite(CREATED, None, CREATED_TEXT)
        apply_file_edits(session, change)
        read_through_view(session, CREATED)
        session.undo()
        need_disk(session, CREATED, None, "the created file was not removed")
        need_view(session, CREATED, None, "the copy still holds the removed file")


@expected_failure("a write asks an action only what the contract's Action answers")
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


@expected_failure("a write asks an action only what the contract's Action answers")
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


@expected_failure("a write asks an action only what the contract's Action answers")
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


@expected_failure("a write asks an action only what the contract's Action answers")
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


@expected_failure("a write asks an action only what the contract's Action answers")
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


@expected_failure("a write asks an action only what the contract's Action answers")
def test_edit_after_a_failed_reread_shows_in_the_view() -> None:
    with open_session() as session:
        read_through_view(session, FIRST)
        (session.root / BROKEN_MARKER).write_text("")
        failure: Exception | None = raised_by(session.reload)
        need(isinstance(failure, AdapterFailed), f"the re-read answered {failure!r}")
        change: Edit = rewrite(FIRST, FIRST_BEFORE, FIRST_AFTER)
        apply_file_edits(session, change)
        need_view(session, FIRST, FIRST_AFTER, "the edit did not reach the view")


@expected_failure("a write asks an action only what the contract's Action answers")
def test_edit_made_before_a_reread_can_still_be_undone() -> None:
    with open_session() as session:
        change: Edit = rewrite(FIRST, FIRST_BEFORE, FIRST_AFTER)
        apply_file_edits(session, change)
        session.reload()
        refusal: Exception | None = raised_by(session.undo)
        need(refusal is None, f"the undo after a re-read was refused: {refusal!r}")
        need_disk(session, FIRST, FIRST_BEFORE, "the disk was not written back")
        need_view(session, FIRST, FIRST_BEFORE, "the undo did not reach the view")


@expected_failure("a write asks an action only what the contract's Action answers")
def test_undo_after_a_reread_reaches_the_new_copy() -> None:
    with open_session() as session:
        change: Edit = rewrite(FIRST, FIRST_BEFORE, FIRST_AFTER)
        apply_file_edits(session, change)
        session.reload()
        read_through_view(session, FIRST)
        session.undo()
        need_view(session, FIRST, FIRST_BEFORE, "the undo did not reach the new copy")


# --- what the session asks of an action and a writer --------------------------

class KeptTree(NoChange):
    """An action that keeps the tree it was asked to compute over."""

    def __init__(self) -> None:
        self.trees: list[ParsedTree] = []

    def compute_edits(self, tree: ParsedTree) -> Result:
        self.trees.append(tree)
        return Result("keep the tree")


def keep_previewed_tree(session: Session) -> ParsedTree:
    action: KeptTree = KeptTree()
    try:
        cast(Any, session).preview(action)
    except AttributeError as exc:
        raise AssertionError(f"preview does not compute the action's edits: {exc}")
    return action.trees[0]


@expected_failure("a preview computes over a read-only view of the session's copy")
def test_preview_computes_over_a_read_only_view_of_the_copy() -> None:
    with open_session() as session:
        read_through_view(session, FIRST)
        (session.root / FIRST).write_text(OUTSIDE)
        tree: ParsedTree = keep_previewed_tree(session)
        need(isinstance(tree, ReadOnlyTree) and not isinstance(tree, LoadedTree),
             f"the action was handed a {type(tree).__name__}")
        data_path: DataPath = DataPath(FIRST)
        seen: bytes | None = tree.read_content(data_path)
        need(seen == FIRST_BEFORE.encode(),
             f"the action reads {seen!r}, not the session's copy")


@expected_failure("a preview after a re-read computes over the new copy")
def test_preview_after_a_reread_computes_over_the_new_copy() -> None:
    with open_session() as session:
        read_through_view(session, FIRST)
        (session.root / FIRST).write_text(OUTSIDE)
        session.reload()
        tree: ParsedTree = keep_previewed_tree(session)
        data_path: DataPath = DataPath(FIRST)
        seen: bytes | None = tree.read_content(data_path)
        need(seen == OUTSIDE.encode(), f"the action reads {seen!r} after the re-read")


class SelectsElsewhere(NoChange):
    def compute_edits(self, tree: ParsedTree) -> Result:
        change: Edit = rewrite(FIRST, FIRST_BEFORE, FIRST_AFTER)
        return Result("go elsewhere", [change], select_map=MapLabel("Elsewhere"))


@expected_failure("the map to look at next is the one the result names")
def test_the_map_to_look_at_next_is_the_results() -> None:
    with open_session() as session:
        action: Action = SelectsElsewhere()
        try:
            preview: Preview = cast(Any, session).preview(action)
        except AttributeError as exc:
            raise AssertionError(f"preview does not compute the action's edits: {exc}")
        select: str | None = apply_preview(session, preview)
        need(select == "Elsewhere", f"the map to look at is {select!r}")


def list_first_choices(session: Session) -> list[str]:
    add: AddEntity = AddEntity(MapLabel("Town"), EntityKind.NPC)
    form: Form = open_intent(session, add)
    field: FieldName = FieldName("item")
    return [str(choice) for choice in form.list_choices(field, "", {})]


@expected_failure("a write makes the writer drop what it had read")
def test_a_write_makes_the_writer_forget_what_it_read() -> None:
    with open_session() as session:
        need(list_first_choices(session) == [FIRST_BEFORE], "the first answer is wrong")
        change: Edit = rewrite(FIRST, FIRST_BEFORE, FIRST_AFTER)
        apply_file_edits(session, change)
        after: list[str] = list_first_choices(session)
        need(after == [FIRST_AFTER], f"after the write the form still offers {after}")


@expected_failure("warming reaches a writer that keeps caches")
def test_warming_reads_ahead_in_a_writer_that_keeps_caches() -> None:
    with open_session() as session:
        need(hasattr(session, "open_form"), "Session.open_form is not built yet")
        session.warm()
        (session.root / FIRST).write_text(OUTSIDE)
        warmed: list[str] = list_first_choices(session)
        need(warmed == [FIRST_BEFORE], f"nothing was read ahead: {warmed}")


@expected_failure("a writer that keeps no caches is neither warmed nor told to forget")
def test_a_writer_that_keeps_no_caches_is_left_alone() -> None:
    with open_session(PLAIN_MARKER) as session:
        failure: Exception | None = raised_by(session.warm)
        need(failure is None, f"warming failed: {failure!r}")
        change: Edit = rewrite(FIRST, FIRST_BEFORE, FIRST_AFTER)
        failure = raised_by(lambda: apply_file_edits(session, change))
        need(failure is None, f"the write failed: {failure!r}")
        need_disk(session, FIRST, FIRST_AFTER, "the edit was not written")


def check_form_is_refused(session: Session, map_label: str, sentence: str) -> None:
    ref: Ref = Ref("npc", ("object", 0))
    edit: EditEntity = EditEntity(MapLabel(map_label), ref)
    refusal: Exception | None = raised_by(lambda: open_intent(session, edit))
    need(isinstance(refusal, SessionError), f"the form was answered with {refusal!r}")
    need(sentence in str(refusal), f"the refusal says {refusal}")


@expected_failure("the adapter's refusal of a form is the session's refusal")
def test_a_refused_form_is_refused_with_the_adapters_sentence() -> None:
    with open_session() as session:
        need(hasattr(session, "open_form"), "Session.open_form is not built yet")
        check_form_is_refused(session, REFUSED_MAP, REFUSAL)


@expected_failure("a tree mounted read-only opens no form")
def test_a_read_only_tree_opens_no_form() -> None:
    with open_session(READ_ONLY_MARKER) as session:
        need(hasattr(session, "open_form"), "Session.open_form is not built yet")
        check_form_is_refused(session, "Town", "read-only")


def list_texts(session: Session) -> list[Entity]:
    need(hasattr(session, "list_texts"), "Session.list_texts is not built yet")
    return getattr(session, "list_texts")(MapLabel("Town"))


@expected_failure("a tree that lists no text has no words to offer")
def test_a_tree_without_a_text_kind_lists_no_text() -> None:
    with open_session() as session:
        found: list[Entity] = list_texts(session)
        need(found == [], f"the tree lists {found}")


@expected_failure("a map's words are the text entities the reader lists")
def test_a_maps_words_are_the_readers_text_entities() -> None:
    with open_session(SPEAKS_MARKER) as session:
        found: list[Entity] = list_texts(session)
        refs: list[Ref] = [entity.ref for entity in found]
        need(refs == [Ref("text", ("Town", "Town", 1))], f"the words are {found}")


# --- what the reader shows after a write ------------------------------------

#: A map both trees wire to a neighbour on the east and on the west.
TOWN_MAP: MapLabel = MapLabel("NewBarkTown")
TOWN_CONST: MapConst = MapConst("NEW_BARK_TOWN")
ADDED_MAP: MapLabel = MapLabel("AddedTestRoom")
ADDED_CONST: MapConst = MapConst("ADDED_TEST_ROOM")
ADDED_HEIGHT = 4
ADDED_WIDTH = 5
#: The answers to the new-map form that are the same for both trees.
COMMON_ADDED_ANSWERS: dict[str, str] = {
    "label": ADDED_MAP, "const": ADDED_CONST, "group": "1",
    "height": str(ADDED_HEIGHT), "width": str(ADDED_WIDTH), "border_block": "$05",
    "environment": "INDOOR", "music": "MUSIC_VIOLET_CITY", "palette": "PALETTE_DAY"}


@dataclass(frozen=True)
class FamilyTree:
    """A family checkout, and what its new-map form asks beyond `COMMON_ADDED_ANSWERS`."""
    folder: str
    added_answers: dict[str, str]


VANILLA_TREE: FamilyTree = FamilyTree("pokecrystal", {
    "tileset": "TILESET_HOUSE", "landmark": "LANDMARK_OLIVINE_CITY",
    "phone": "FALSE", "fishgroup": "FISHGROUP_SHORE",
    "script_section": "Map Scripts 1", "blocks_section": "Map Blocks 1"})
POLISHED_TREE: FamilyTree = FamilyTree("polishedcrystal", {
    "tileset": "TILESET_JOHTO_HOUSE", "sign": "SIGN_BUILDING",
    "landmark": "OLIVINE_CITY", "phone": "0",
    "script_section": "Pokemon Center Scripts 1"})


@dataclass(frozen=True)
class SourceCopy:
    """The source files of a checkout, copied to a folder that is removed when
    the interpreter exits."""
    checkout: Path
    scratch: tempfile.TemporaryDirectory[str]

    @property
    def root(self) -> Path:
        return Path(self.scratch.name).resolve()


def list_unwatched_names(folder: str, names: list[str]) -> list[str]:
    return [name for name in names
            if name in world.SKIP
            or (not name.endswith(world.SOURCE) and Path(folder, name).is_file())]


@cache
def copy_source_files(folder: str) -> SourceCopy:
    checkout: Path = paths.find_checkout(folder)
    if not (checkout / "main.asm").is_file():
        raise FileNotFoundError(f"no {folder} checkout at {checkout}")
    scratch: tempfile.TemporaryDirectory[str] = tempfile.TemporaryDirectory()
    shutil.copytree(checkout, scratch.name, ignore=list_unwatched_names,
                    dirs_exist_ok=True)
    return SourceCopy(checkout, scratch)


def put_back_files(copy: SourceCopy, changed: list[str]) -> None:
    for rel in changed:
        original: Path = copy.checkout / rel
        if original.exists():
            shutil.copy2(original, copy.root / rel)
        else:
            (copy.root / rel).unlink()


@contextmanager
def open_family_session(tree: FamilyTree) -> Generator[Session]:
    copy: SourceCopy = copy_source_files(tree.folder)
    caches.clear()
    untouched: world.World = world.World.stamp(copy.root)
    try:
        session: Session = Session(copy.root)
        yield session
    finally:
        changed: list[str] = untouched.drift(copy.root)
        put_back_files(copy, changed)


def list_connected_sides(session: Session) -> list[str]:
    entities: list[Entity] = session.hack.reads.list_entities(TOWN_MAP, EntityKind.CONNECTION)
    return sorted(str(entity.ref.key) for entity in entities)


def delete_west_connection(session: Session) -> None:
    west: Ref = Ref("connection", key="west")
    action: Action = submit_intent(session, DeleteEntity(TOWN_MAP, west))
    session.act(action)


def list_map_labels(session: Session) -> list[MapLabel]:
    return [MapLabel(ref.label) for ref in session.maps]


def read_map_header(session: Session, label: MapLabel) -> tuple[str, str, str]:
    """The map id, the size and the tileset the reader gives for a map."""
    header: Entity = session.hack.reads.list_entities(label, EntityKind.MAP)[0]
    const_field: FieldName = FieldName("const")
    size_field: FieldName = FieldName("size")
    tileset_field: FieldName = FieldName("tileset")
    return (str(header.values[const_field]), str(header.values[size_field]),
            str(header.values[tileset_field]))


def preview_new_map(session: Session, tree: FamilyTree) -> Preview:
    with tempfile.TemporaryDirectory() as drawn:
        grid: Path = Path(drawn) / "grid.blk"
        grid.write_bytes(bytes(ADDED_HEIGHT * ADDED_WIDTH))
        answers: dict[str, str] = {**COMMON_ADDED_ANSWERS, **tree.added_answers,
                                   "blk": str(grid)}
        intent: AddEntity = AddEntity(TOWN_MAP, EntityKind.MAP)
        action: Action = submit_intent(session, intent, **answers)
        return cast(Any, session).preview(action)


def add_map(session: Session, tree: FamilyTree) -> None:
    preview: Preview = preview_new_map(session, tree)
    apply_preview(session, preview)


def check_deleted_connection_is_not_listed(tree: FamilyTree) -> None:
    with open_family_session(tree) as session:
        sides_before: list[str] = list_connected_sides(session)
        need(sides_before == ["east", "west"], f"{TOWN_MAP} starts with {sides_before}")
        delete_west_connection(session)
        sides: list[str] = list_connected_sides(session)
        need(sides == ["east"], f"after the delete the reader still lists {sides}")


def check_undone_delete_is_listed_again(tree: FamilyTree) -> None:
    with open_family_session(tree) as session:
        delete_west_connection(session)
        session.reload()
        sides_deleted: list[str] = list_connected_sides(session)
        need(sides_deleted == ["east"], f"after a re-read the reader lists {sides_deleted}")
        session.undo()
        sides: list[str] = list_connected_sides(session)
        need(sides == ["east", "west"], f"after the undo the reader still lists {sides}")


def check_added_map_is_listed(tree: FamilyTree) -> None:
    with open_family_session(tree) as session:
        labels_before: list[MapLabel] = list_map_labels(session)
        need(ADDED_MAP not in labels_before, f"the tree already has {ADDED_MAP}")
        add_map(session, tree)
        labels: list[MapLabel] = list_map_labels(session)
        need(ADDED_MAP in labels, f"the map list does not have the new {ADDED_MAP}")


def check_undone_new_map_is_not_listed(tree: FamilyTree) -> None:
    with open_family_session(tree) as session:
        labels_before: list[MapLabel] = list_map_labels(session)
        add_map(session, tree)
        session.reload()
        need(ADDED_MAP in list_map_labels(session),
             f"after a re-read the map list does not have {ADDED_MAP}")
        session.undo()
        labels: list[MapLabel] = list_map_labels(session)
        extra: set[MapLabel] = set(labels) - set(labels_before)
        missing: set[MapLabel] = set(labels_before) - set(labels)
        need(labels == labels_before,
             "after the undo the map list is not the one from before the edit: "
             f"extra {sorted(extra)}, missing {sorted(missing)}")


def fill_reader_caches_with_town_header(session: Session) -> None:
    read_map_header(session, TOWN_MAP)


def check_added_map_shows_its_header(tree: FamilyTree) -> None:
    with open_family_session(tree) as session:
        fill_reader_caches_with_town_header(session)
        add_map(session, tree)
        shown: tuple[str, str, str] = read_map_header(session, ADDED_MAP)
        typed: tuple[str, str, str] = (ADDED_CONST,
                                       f"{ADDED_HEIGHT} × {ADDED_WIDTH} blocks",
                                       tree.added_answers["tileset"])
        need(shown == typed, f"the new map's header reads {shown}, not {typed}")


@expected_failure("a delete and a new map go through the session's forms")
def test_vanilla_deleted_connection_is_not_listed() -> None:
    check_deleted_connection_is_not_listed(VANILLA_TREE)


@expected_failure("a delete and a new map go through the session's forms")
def test_vanilla_undone_delete_is_listed_again() -> None:
    check_undone_delete_is_listed_again(VANILLA_TREE)


@expected_failure("a delete and a new map go through the session's forms")
def test_vanilla_added_map_is_listed() -> None:
    check_added_map_is_listed(VANILLA_TREE)


@expected_failure("a delete and a new map go through the session's forms")
def test_vanilla_undone_new_map_is_not_listed() -> None:
    check_undone_new_map_is_not_listed(VANILLA_TREE)


@expected_failure("a delete and a new map go through the session's forms")
def test_vanilla_added_map_shows_its_header() -> None:
    check_added_map_shows_its_header(VANILLA_TREE)


@expected_failure("a delete and a new map go through the session's forms")
def test_polished_deleted_connection_is_not_listed() -> None:
    check_deleted_connection_is_not_listed(POLISHED_TREE)


@expected_failure("a delete and a new map go through the session's forms")
def test_polished_undone_delete_is_listed_again() -> None:
    check_undone_delete_is_listed_again(POLISHED_TREE)


@expected_failure("a delete and a new map go through the session's forms")
def test_polished_added_map_is_listed() -> None:
    check_added_map_is_listed(POLISHED_TREE)


@expected_failure("a delete and a new map go through the session's forms")
def test_polished_undone_new_map_is_not_listed() -> None:
    check_undone_new_map_is_not_listed(POLISHED_TREE)


@expected_failure("a delete and a new map go through the session's forms")
def test_polished_added_map_shows_its_header() -> None:
    check_added_map_shows_its_header(POLISHED_TREE)


# --- what the linter reports after a write ----------------------------------

#: One tile more than the dialogue box of either tree holds.
WIDE_LINE: str = "A" * 19
WIDE_LINE_CODE = "text-width"
#: The source line that draws `WIDE_LINE`.
WIDE_TEXT_SOURCE: str = f'\ttext "{WIDE_LINE}"'


class FindingPlace(NamedTuple):
    """Which rule a finding is of, and where it points."""
    code: str
    path: str
    line: int


def add_map_with_wide_line(session: Session, tree: FamilyTree) -> FindingPlace:
    """Add a map by one edit whose map file also holds a text block with a line
    that is too wide, and give the finding it should raise."""
    preview: Preview = preview_new_map(session, tree)
    path: str = f"maps/{ADDED_MAP}.asm"
    map_edits: list[Edit] = [edit for edit in preview.edits if edit.path == path]
    need(len(map_edits) == 1, f"the new map writes {path} in {len(map_edits)} edits")
    map_edits[0].new_text += f"\n{ADDED_MAP}WideText:\n{WIDE_TEXT_SOURCE}\n\tdone\n"
    session.apply(preview)
    written: str | None = read_disk(session, path)
    need(written is not None, f"there is no {path}")
    source_lines: list[str] = cast(str, written).split("\n")
    line_number: int = source_lines.index(WIDE_TEXT_SOURCE) + 1
    return FindingPlace(WIDE_LINE_CODE, path, line_number)


def list_finding_places(found: list[Diagnostic]) -> list[FindingPlace]:
    return [FindingPlace(finding.code, finding.path, finding.line) for finding in found]


def lint_after_write(session: Session) -> list[Diagnostic]:
    try:
        return session.lint()
    except FileNotFoundError as exc:
        raise AssertionError(f"the lint after the write raised: {exc}") from exc


def check_added_map_is_linted(tree: FamilyTree) -> None:
    with open_family_session(tree) as session:
        session.lint()
        wide: FindingPlace = add_map_with_wide_line(session, tree)
        found: list[Diagnostic] = lint_after_write(session)
        places: list[FindingPlace] = list_finding_places(found)
        in_new_map: list[FindingPlace] = [place for place in places
                                          if place.path == wide.path]
        need(in_new_map == [wide],
             f"the lint reports {in_new_map} in the new map's file, not {[wide]}")


def check_undone_new_map_leaves_lint_as_before(tree: FamilyTree) -> None:
    with open_family_session(tree) as session:
        found_before: list[Diagnostic] = session.lint()
        places_before: list[FindingPlace] = list_finding_places(found_before)
        wide: FindingPlace = add_map_with_wide_line(session, tree)
        session.reload()
        found_reread: list[Diagnostic] = session.lint()
        places_reread: list[FindingPlace] = list_finding_places(found_reread)
        need(wide in places_reread, f"after a re-read the lint does not report {wide}")
        session.undo()
        found: list[Diagnostic] = lint_after_write(session)
        places: list[FindingPlace] = list_finding_places(found)
        need(found == found_before,
             f"after the undo the lint reports {places}, not {places_before}")


@expected_failure("a new map is added through the session's form")
def test_vanilla_added_map_is_linted() -> None:
    check_added_map_is_linted(VANILLA_TREE)


@expected_failure("a new map is added through the session's form")
def test_vanilla_undone_new_map_leaves_lint_as_before() -> None:
    check_undone_new_map_leaves_lint_as_before(VANILLA_TREE)


@expected_failure("a new map is added through the session's form")
def test_polished_added_map_is_linted() -> None:
    check_added_map_is_linted(POLISHED_TREE)


@expected_failure("a new map is added through the session's form")
def test_polished_undone_new_map_leaves_lint_as_before() -> None:
    check_undone_new_map_leaves_lint_as_before(POLISHED_TREE)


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
