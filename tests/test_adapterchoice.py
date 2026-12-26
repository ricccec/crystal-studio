#!/usr/bin/env python3
"""Tests for the studio's adapter choice: remember the answer, mount that adapter.

A tree can be claimed by two adapters. Here the second one is a `--hack-path`
adapter named `fork` that claims whatever vanilla claims and writes a line to a
log beside itself each time it is asked; a variant of it declines with a
near-miss. The tree is the two files vanilla's claim reads, copied from the
pinned pokecrystal checkout into a scratch directory, and every preference is
written there: the checkout itself is only read.

Every check prints `ok`/`FAIL`; the file exits non-zero on any FAIL. A check
marked `expected_failure` must fail on its own assertion, and fails the file if
it passes while still marked.

    python tests/test_adapterchoice.py
    python tests/test_adapterchoice.py --runxfail   # markers ignored
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import importlib
import io
import inspect
import json
import os
import shutil
import sys
import tempfile
from collections.abc import Callable, Coroutine, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any, Literal, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from textual.widgets import Static  # noqa: E402
from pret_toolkit.shared import paths  # noqa: E402
from pret_toolkit.shared.mapindex import first_listed_map  # noqa: E402
from crystal_studio_sdk.contract import (DataPath, Hack, LoadedTree, ParsedTree,  # noqa: E402
                                         ReadOnlyTree)
from crystal_studio_sdk.contract.mount import (AmbiguousTree, NearMiss, UnknownTree,  # noqa: E402
                                      ask_adapter)
from crystal_studio import Session  # noqa: E402
from crystal_studio.app import Studio  # noqa: E402
from crystal_studio.opening import OpeningApp  # noqa: E402

CHOICE_MODULE = "crystal_studio.adapterchoice"
LAUNCH_MODULE = "crystal_studio.launch"
SAVED_KEY = "adapter.name"
UNRELATED_KEY = "build.target"
FORK_NEAR_MISS_REASON = "wrong layout"
REFUSAL_EXIT_CODE = 2
CHANGE_MODE = "change"
OPENING_MODE = "opening"

CLAIMING_FORK = '''\
from dataclasses import replace
from pathlib import Path

from crystal_studio_hacks.vanilla import claim as _vanilla
from crystal_studio_sdk.contract import Hack


def claims(root):
    with Path(__file__).with_name("asked.log").open("a") as log:
        log.write("asked\\n")
    answer = _vanilla.claims(root)
    return replace(answer, name="fork") if isinstance(answer, Hack) else answer


def build_hack(root, files):
    return replace(_vanilla.build_hack(root, files), name="fork")
'''

BROKEN_MARKER = "adapter-broken"
NOTES: DataPath = DataPath("notes.txt")
GONE_MARKER = "adapter-gone"
BUILD_FAILURE = "fork cannot open this tree"
FAILED_TITLE = "This adapter does not open this tree"
BUILD_LOG = "built.log"
#: Claims with a plain yes, and declines a tree that holds the "gone" marker.
#: Building it logs a line, fails on a tree that holds the "broken" marker, and
#: otherwise keeps the files it was handed on the reader.
SPLIT_FORK = f'''\
from dataclasses import replace
from pathlib import Path

from crystal_studio_hacks.vanilla import claim as _vanilla
from crystal_studio_sdk.contract.mount import NearMiss


def claims(root):
    if (root / "{GONE_MARKER}").exists():
        return NearMiss("fork", "{FORK_NEAR_MISS_REASON}")
    return True


def build_hack(root, files):
    with Path(__file__).with_name("{BUILD_LOG}").open("a") as log:
        log.write("built\\n")
    if (root / "{BROKEN_MARKER}").exists():
        raise ValueError("{BUILD_FAILURE}")
    hack = replace(_vanilla.build_hack(root, files), name="fork")
    hack.reads.handed_files = files
    return hack
'''

DECLINING_FORK = f'''\
from pathlib import Path

from crystal_studio_sdk.contract.mount import NearMiss


def claims(root):
    with Path(__file__).with_name("asked.log").open("a") as log:
        log.write("asked\\n")
    return NearMiss("fork", "{FORK_NEAR_MISS_REASON}")
'''


class _Tally:
    failed: int = 0


TALLY: _Tally = _Tally()


def check(label: str, cond: bool, detail: str = "") -> None:
    print(f"  [{'OK  ' if cond else 'FAIL'}] {label}{f' — {detail}' if detail else ''}")
    if not cond:
        TALLY.failed += 1


def need(cond: bool, message: str) -> None:
    if not cond:
        raise AssertionError(message)


_EXPECTED_FAILURES: dict[str, str] = {}
ScratchCheck = Callable[[Path], None]


def expected_failure(reason: str) -> Callable[[ScratchCheck], ScratchCheck]:
    def register(body: ScratchCheck) -> ScratchCheck:
        _EXPECTED_FAILURES[body.__name__] = reason
        return body
    return register


def run_check(label: str, body: Callable[[], None], reason: str | None = None) -> None:
    """Run `body`, which asserts with `need`; an assertion or any other
    exception is a FAIL naming it. With `reason`, the check is expected to fail
    on an assertion, and passing or raising anything else is the FAIL."""
    try:
        body()
    except AssertionError as failure:
        if reason is None:
            check(label, False, str(failure))
        else:
            check(label, True, f"expected failure: {reason}")
        return
    except Exception as broken:
        check(label, False, f"{type(broken).__name__}: {broken}")
        return
    if reason is None:
        check(label, True)
    else:
        check(label, False, "passes while marked as an expected failure")


@dataclass(frozen=True)
class _World:
    """A tree two adapters claim, and the two `--hack-path` files for `fork`."""
    tree: Path
    claiming: Path
    declining: Path

    def asked_count(self, fork_file: Path) -> int:
        log: Path = fork_file.with_name("asked.log")
        return len(log.read_text().splitlines()) if log.exists() else 0


def _pinned_pokecrystal() -> Path:
    root: Path = paths.find_checkout("pokecrystal")
    if not (root / "data/maps/maps.asm").exists():
        raise SystemExit(f"FAIL no pokecrystal checkout at {root}: "
                         f"{paths.explain_missing_checkout('pokecrystal')}")
    return root


def _copy_claim_files(pinned: Path, into: Path) -> Path:
    listed: tuple[str, str] | None = first_listed_map(pinned)
    assert listed is not None, f"{pinned} lists no map"
    label: str = listed[0]
    (into / "data/maps").mkdir(parents=True)
    (into / "maps").mkdir()
    shutil.copy(pinned / "data/maps/maps.asm", into / "data/maps/maps.asm")
    shutil.copy(pinned / f"maps/{label}.asm", into / f"maps/{label}.asm")
    return into


def _scratch_tree(scratch: Path) -> Path:
    pinned: Path = _pinned_pokecrystal()
    tree: Path = _copy_claim_files(pinned, scratch / "tree")
    return tree


def _write_fork(into: Path, source: str) -> Path:
    claim: Path = into / "fork" / "claim.py"
    claim.parent.mkdir(parents=True)
    claim.write_text(source, encoding="utf-8")
    return claim


def _make_world(pinned: Path, scratch: Path) -> _World:
    tree: Path = _copy_claim_files(pinned, scratch / "tree")
    claiming: Path = _write_fork(scratch / "claiming", CLAIMING_FORK)
    declining: Path = _write_fork(scratch / "declining", DECLINING_FORK)
    return _World(tree, claiming, declining)


def _scratch_world(scratch: Path) -> _World:
    pinned: Path = _pinned_pokecrystal()
    world: _World = _make_world(pinned, scratch)
    return world


def _make_prism_shaped_tree(into: Path) -> Path:
    (into / "maps").mkdir(parents=True)
    sample = "Sample_MapScriptHeader:\n\tdb 0\n\nSample_MapEvents:\n\tdb 0\n"
    (into / "maps/Sample.asm").write_text(sample, encoding="utf-8")
    return into


def _write_prefs(root: Path, text: str) -> Path:
    prefs_file: Path = root / ".devtools" / "studio.json"
    prefs_file.parent.mkdir(exist_ok=True)
    prefs_file.write_text(text, encoding="utf-8")
    return prefs_file


def _choice() -> ModuleType:
    try:
        return importlib.import_module(CHOICE_MODULE)
    except ModuleNotFoundError as missing:
        if missing.name != CHOICE_MODULE:
            raise
        raise AssertionError(f"{CHOICE_MODULE} is not built yet") from missing


def _from_choice(name: str) -> object:
    module: ModuleType = _choice()
    return _name_in(module, name)


def _name_in(module: ModuleType, name: str) -> object:
    need(hasattr(module, name), f"{CHOICE_MODULE}.{name} is not built yet")
    return getattr(module, name)


def _call_saved_adapter(root: Path) -> str | None:
    saved: Callable[[Path], str | None] = _from_choice("saved_adapter")  # type: ignore[assignment]
    answer: str | None = saved(root)
    return answer


def _names_held_by(answer: object) -> list[str]:
    """The names of whatever adapters `answer` holds."""
    held: list[str] = []
    for f in dataclasses.fields(answer):  # type: ignore[arg-type]
        value: object = getattr(answer, f.name)
        if hasattr(value, "name"):
            held.append(getattr(value, "name"))
    return held


def _near_misses_of(answer: object) -> list[NearMiss]:
    found: list[NearMiss] = []
    for f in dataclasses.fields(answer):  # type: ignore[arg-type]
        value: object = getattr(answer, f.name)
        if isinstance(value, (list, tuple)):
            items: Sequence[object] = cast(Sequence[object], value)
            found.extend(item for item in items if isinstance(item, NearMiss))
    return found


def _look_at_saved(root: Path, name: str, hack_path: Path | None) -> object:
    look: Callable[[Path, str, Path | None], object] = _from_choice("look_at_saved")  # type: ignore[assignment]
    answer: object = look(root, name, hack_path)
    return answer


def _look_around(root: Path, hack_path: Path | None) -> object:
    look: Callable[[Path, Path | None], object] = _from_choice("look_around")  # type: ignore[assignment]
    answer: object = look(root, hack_path)
    return answer


def _mount_chosen(root: Path, hack_path: Path | None, adapter: str | None) -> Hack:
    mount: Callable[..., Hack] = _from_choice("mount_chosen")  # type: ignore[assignment]
    takes_files: bool = "files" in inspect.signature(mount).parameters
    copy: LoadedTree = LoadedTree(root)
    files: list[ParsedTree] = [ReadOnlyTree(copy)] if takes_files else []
    hack: Hack = mount(root, hack_path, adapter, *files)
    return hack


def _opened_class() -> type:
    opened: type = _from_choice("Opened")  # type: ignore[assignment]
    return opened


def _failed_class() -> type:
    failed: type = _from_choice("SavedAdapterFailed")  # type: ignore[assignment]
    return failed


# -- saved_adapter ------------------------------------------------------------- #

def _saved_is_none_without_a_file(scratch: Path) -> None:
    tree: Path = _scratch_tree(scratch)
    answer: str | None = _call_saved_adapter(tree)
    need(answer is None, f"a tree with no studio.json answered {answer!r}, not None")


def _saved_is_none_for_a_corrupt_file(scratch: Path) -> None:
    tree: Path = _scratch_tree(scratch)
    _write_prefs(tree, "{not json at all")
    answer: str | None = _call_saved_adapter(tree)
    need(answer is None, f"a corrupt studio.json answered {answer!r}, not None")


def _saved_is_none_for_a_null_value(scratch: Path) -> None:
    tree: Path = _scratch_tree(scratch)
    null_name: str = json.dumps({SAVED_KEY: None})
    _write_prefs(tree, null_name)
    answer: str | None = _call_saved_adapter(tree)
    need(answer is None, f"a null saved name answered {answer!r}, not None")


def _saved_is_none_for_an_empty_value(scratch: Path) -> None:
    tree: Path = _scratch_tree(scratch)
    empty_name: str = json.dumps({SAVED_KEY: ""})
    _write_prefs(tree, empty_name)
    answer: str | None = _call_saved_adapter(tree)
    need(answer is None, f"an empty saved name answered {answer!r}, not None")


# -- remember_adapter ---------------------------------------------------------- #

def _remember(root: Path, name: str) -> None:
    remember: Callable[[Path, str], None] = _from_choice("remember_adapter")  # type: ignore[assignment]
    remember(root, name)


def _remembered_name_reads_back(scratch: Path) -> None:
    tree: Path = _scratch_tree(scratch)
    _remember(tree, "polished")
    answer: str | None = _call_saved_adapter(tree)
    need(answer == "polished", f"remembered 'polished', read back {answer!r}")
    stored: object = json.loads((tree / ".devtools/studio.json").read_text(encoding="utf-8"))
    need(stored == {SAVED_KEY: "polished"},
         f"studio.json holds {stored!r}, not the name under {SAVED_KEY!r}")


def _remembering_keeps_other_keys(scratch: Path) -> None:
    tree: Path = _scratch_tree(scratch)
    other: str = json.dumps({UNRELATED_KEY: "crystal"})
    _write_prefs(tree, other)
    _remember(tree, "vanilla")
    stored: object = json.loads((tree / ".devtools/studio.json").read_text(encoding="utf-8"))
    need(stored == {UNRELATED_KEY: "crystal", SAVED_KEY: "vanilla"},
         f"studio.json holds {stored!r}; the other key must survive")


def _remembering_in_a_read_only_directory_raises(scratch: Path) -> None:
    tree: Path = _scratch_tree(scratch)
    devtools: Path = tree / ".devtools"
    devtools.mkdir()
    devtools.chmod(0o500)
    try:
        if os.access(devtools, os.W_OK):
            raise SystemExit("FAIL cannot make .devtools read-only here (running as root?)")
        raised: OSError | None = None
        try:
            _remember(tree, "vanilla")
        except OSError as refused:
            raised = refused
        need(raised is not None, "remembering into a read-only .devtools raised nothing")
    finally:
        devtools.chmod(0o700)


# -- look_at_saved ------------------------------------------------------------- #

def _saved_adapter_opens_its_own_hack(scratch: Path) -> None:
    world: _World = _scratch_world(scratch)
    opened: object = _look_at_saved(world.tree, "vanilla", world.claiming)
    need(isinstance(opened, _opened_class()), f"asking vanilla answered {opened!r}")
    names: list[str] = _names_held_by(opened)
    need(all(name == "vanilla" for name in names), f"the opened adapter is {names!r}, not vanilla")
    need(world.asked_count(world.claiming) == 0, "fork was asked although vanilla was the name given")


def _saved_adapter_from_the_hack_path_opens_its_own_hack(scratch: Path) -> None:
    world: _World = _scratch_world(scratch)
    opened: object = _look_at_saved(world.tree, "fork", world.claiming)
    need(isinstance(opened, _opened_class()), f"asking fork answered {opened!r}")
    names: list[str] = _names_held_by(opened)
    need(all(name == "fork" for name in names), f"the opened adapter is {names!r}, not fork")
    need(world.asked_count(world.claiming) == 1, "fork was not the adapter asked")


def _saved_adapter_that_declines_reports_its_reason(scratch: Path) -> None:
    world: _World = _scratch_world(scratch)
    failed: object = _look_at_saved(world.tree, "fork", world.declining)
    need(isinstance(failed, _failed_class()), f"a declining fork answered {failed!r}")
    reason: object = getattr(failed, "reason", None)
    need(reason == FORK_NEAR_MISS_REASON,
         f"the failure's reason is {reason!r}, not the adapter's {FORK_NEAR_MISS_REASON!r}")


def _saved_adapter_not_installed_reports_the_mounts_reason(scratch: Path) -> None:
    world: _World = _scratch_world(scratch)
    asked: Hack | NearMiss = ask_adapter(world.tree, "nope", world.claiming)
    if not isinstance(asked, NearMiss):
        raise AssertionError("the mount accepted an adapter named 'nope'")
    failed: object = _look_at_saved(world.tree, "nope", world.claiming)
    need(isinstance(failed, _failed_class()), f"an uninstalled name answered {failed!r}")
    reason: object = getattr(failed, "reason", None)
    need(reason == asked.reason, f"the reason is {reason!r}, not the mount's {asked.reason!r}")


def _saved_adapter_is_the_only_one_asked(scratch: Path) -> None:
    world: _World = _scratch_world(scratch)
    opened: object = _look_at_saved(world.tree, "vanilla", world.claiming)
    need(isinstance(opened, _opened_class()), f"asking vanilla answered {opened!r}")
    asked_after_vanilla: int = world.asked_count(world.claiming)
    need(asked_after_vanilla == 0,
         f"fork was asked {asked_after_vanilla} time(s) while the saved choice was vanilla")
    _look_at_saved(world.tree, "fork", world.claiming)
    asked_after_fork: int = world.asked_count(world.claiming)
    need(asked_after_fork == 1,
         f"fork was asked {asked_after_fork} time(s) when it was the saved choice, not once")


# -- look_around --------------------------------------------------------------- #

def _look_around_lists_both_claimants(scratch: Path) -> None:
    world: _World = _scratch_world(scratch)
    answer: object = _look_around(world.tree, world.claiming)
    claimants: type = _from_choice("Claimants")  # type: ignore[assignment]
    want: object = claimants(("fork", "vanilla"))
    need(answer == want, f"answered {answer!r}, not {want!r}")


def _look_around_lists_a_sole_claimant(scratch: Path) -> None:
    pinned: Path = _pinned_pokecrystal()
    answer: object = _look_around(pinned, None)
    claimants: type = _from_choice("Claimants")  # type: ignore[assignment]
    want: object = claimants(("vanilla",))
    need(answer == want, f"answered {answer!r}, not {want!r}")


def _look_around_reports_every_near_miss_when_nothing_claims(scratch: Path) -> None:
    tree: Path = _make_prism_shaped_tree(scratch / "prism_shaped")
    try:
        answer: object = _look_around(tree, None)
    except UnknownTree as refused:
        raise AssertionError(f"look_around raised {type(refused).__name__} on an unclaimed tree") from refused
    nothing: type = _from_choice("NoClaimant")  # type: ignore[assignment]
    need(isinstance(answer, nothing), f"answered {answer!r}, not a NoClaimant")
    speakers: set[str] = {miss.hack for miss in _near_misses_of(answer)}
    need({"vanilla", "polished"} <= speakers,
         f"the near-misses come from {sorted(speakers)}; vanilla and polished are missing")


# -- mount_chosen -------------------------------------------------------------- #

def _no_choice_between_two_claimants_is_ambiguous(scratch: Path) -> None:
    world: _World = _scratch_world(scratch)
    raised: AmbiguousTree | None = None
    try:
        _mount_chosen(world.tree, world.claiming, None)
    except AmbiguousTree as ambiguous:
        raised = ambiguous
    need(raised is not None, "no adapter chosen, two claimants, and nothing was refused")


def _chosen_name_mounts_that_adapter(scratch: Path) -> None:
    world: _World = _scratch_world(scratch)
    hack: Hack = _mount_chosen(world.tree, world.claiming, "vanilla")
    need(hack.name == "vanilla", f"chose vanilla and mounted {hack.name!r}")
    forked: Hack = _mount_chosen(world.tree, world.claiming, "fork")
    need(forked.name == "fork", f"chose fork and mounted {forked.name!r}")


def _chosen_name_that_declines_raises_with_its_reason(scratch: Path) -> None:
    world: _World = _scratch_world(scratch)
    raised: UnknownTree | None = None
    try:
        _mount_chosen(world.tree, world.declining, "fork")
    except UnknownTree as refused:
        raised = refused
    need(raised is not None, "the chosen adapter declined and nothing was refused")
    need(FORK_NEAR_MISS_REASON in str(raised),
         f"the refusal says {str(raised)!r}, not the adapter's reason")


# -- Session ------------------------------------------------------------------- #

def _open_session(root: Path, hack_path: Path | None, adapter: str) -> Session:
    parameters: Mapping[str, inspect.Parameter] = inspect.signature(Session).parameters
    need("adapter" in parameters, "Session takes no adapter yet")
    chosen: dict[str, Any] = {"adapter": adapter}
    session: Session = Session(root, hack_path, **chosen)
    return session


def _session_opens_the_chosen_adapter(scratch: Path) -> None:
    pinned: Path = _pinned_pokecrystal()
    listed: tuple[str, str] | None = first_listed_map(pinned)
    assert listed is not None
    session: Session = _open_session(pinned, None, "vanilla")
    labels: list[str] = [ref.label for ref in session.maps]
    need(listed[0] in labels, f"the session's maps lack the first listed map {listed[0]!r}")


def _session_mounts_the_hack_path_adapter_it_was_given(scratch: Path) -> None:
    world: _World = _scratch_world(scratch)
    pinned: Path = _pinned_pokecrystal()
    session: Session = _open_session(pinned, world.claiming, "fork")
    need(session.hack.name == "fork", f"the session mounted {session.hack.name!r}")
    asked: int = world.asked_count(world.claiming)
    need(asked == 1, f"fork was asked {asked} time(s) while the session opened")


def _session_reload_keeps_the_chosen_adapter(scratch: Path) -> None:
    world: _World = _scratch_world(scratch)
    pinned: Path = _pinned_pokecrystal()
    session: Session = _open_session(pinned, world.claiming, "fork")
    try:
        session.reload()
    except UnknownTree as refused:
        need(False, f"reload re-mounted without the choice: {type(refused).__name__}")
    need(session.hack.name == "fork", f"after reload the session mounted {session.hack.name!r}")
    asked: int = world.asked_count(world.claiming)
    need(asked == 2, f"fork was asked {asked} time(s) over open and reload, not twice")


def _session_without_an_adapter_still_refuses_two_claimants(scratch: Path) -> None:
    world: _World = _scratch_world(scratch)
    raised: AmbiguousTree | None = None
    try:
        Session(world.tree, world.claiming)
    except AmbiguousTree as ambiguous:
        raised = ambiguous
    check("9. a Session with no adapter on a two-claimant tree still raises AmbiguousTree",
          raised is not None, "no error" if raised is None else "")

# -- the opening decision ------------------------------------------------------ #

def _from_launch(name: str) -> object:
    try:
        module: ModuleType = importlib.import_module(LAUNCH_MODULE)
    except ModuleNotFoundError as missing:
        if missing.name != LAUNCH_MODULE:
            raise
        raise AssertionError(f"{LAUNCH_MODULE} is not built yet") from missing
    need(hasattr(module, name), f"{LAUNCH_MODULE}.{name} is not built yet")
    return getattr(module, name)


def _decide(root: Path, hack_path: Path | None) -> object:
    decide: Callable[[Path, Path | None], object] = _from_launch("decide")  # type: ignore[assignment]
    answer: object = decide(root, hack_path)
    return answer


def _opens_as(answer: object, name: str) -> None:
    opens: type = _from_launch("Open")  # type: ignore[assignment]
    need(isinstance(answer, opens), f"decided {answer!r}, not Open({name!r})")
    opened_name: object = getattr(answer, "name", None)
    need(opened_name == name, f"decided to open {opened_name!r}, not {name!r}")


def _asks_first(answer: object) -> object:
    asks: type = _from_launch("Ask")  # type: ignore[assignment]
    need(isinstance(answer, asks), f"decided {answer!r}, not an Ask")
    return getattr(answer, "first_answer", None)


def _decides_a_tree_one_adapter_claims_opens_it(scratch: Path) -> None:
    tree: Path = _scratch_tree(scratch)
    answer: object = _decide(tree, None)
    _opens_as(answer, "vanilla")


def _decides_a_saved_choice_opens_it(scratch: Path) -> None:
    world: _World = _scratch_world(scratch)
    saved: str = json.dumps({SAVED_KEY: "fork"})
    _write_prefs(world.tree, saved)
    answer: object = _decide(world.tree, world.claiming)
    _opens_as(answer, "fork")


def _decides_two_claimants_without_a_choice_asks(scratch: Path) -> None:
    world: _World = _scratch_world(scratch)
    answer: object = _decide(world.tree, world.claiming)
    first: object = _asks_first(answer)
    claimants: type = _from_choice("Claimants")  # type: ignore[assignment]
    want: object = claimants(("fork", "vanilla"))
    need(first == want, f"the first answer is {first!r}, not {want!r}")


def _decides_a_saved_choice_that_declines_asks(scratch: Path) -> None:
    world: _World = _scratch_world(scratch)
    saved: str = json.dumps({SAVED_KEY: "fork"})
    _write_prefs(world.tree, saved)
    answer: object = _decide(world.tree, world.declining)
    first: object = _asks_first(answer)
    need(isinstance(first, _failed_class()), f"the first answer is {first!r}, not a failure")
    reason: object = getattr(first, "reason", None)
    need(reason == FORK_NEAR_MISS_REASON,
         f"the failure's reason is {reason!r}, not the adapter's {FORK_NEAR_MISS_REASON!r}")


def _decides_a_tree_nobody_claims_refuses_naming_it(scratch: Path) -> None:
    tree: Path = _make_prism_shaped_tree(scratch / "prism_shaped")
    answer: object = _decide(tree, None)
    refuses: type = _from_launch("Refuse")  # type: ignore[assignment]
    need(isinstance(answer, refuses), f"decided {answer!r}, not a Refuse")
    message: object = getattr(answer, "message", None)
    need(isinstance(message, str) and str(tree) in message,
         f"the refusal says {message!r}, which does not name {tree}")


def _decides_one_claimant_opens_and_saves_nothing(scratch: Path) -> None:
    tree: Path = _scratch_tree(scratch)
    answer: object = _decide(tree, None)
    _opens_as(answer, "vanilla")
    kept: bool = (tree / ".devtools" / "studio.json").exists()
    need(not kept, "opening a tree one adapter claims wrote a studio.json")


def _decide_does_not_ask_again_after_an_answer_is_saved(scratch: Path) -> None:
    world: _World = _scratch_world(scratch)
    _remember(world.tree, "vanilla")
    answer: object = _decide(world.tree, world.claiming)
    _opens_as(answer, "vanilla")
    asked: int = world.asked_count(world.claiming)
    need(asked == 0, f"fork was asked {asked} time(s) although vanilla was saved")


# -- opening until the user is done ---------------------------------------------- #

class _Script:
    """What the two injected steps were asked, and what they answer."""

    def __init__(self, names: list[str | None], results: list[str | None]) -> None:
        self.names: list[str | None] = names
        self.results: list[str | None] = results
        self.asked_with: list[object] = []
        self.modes: list[str] = []
        self.studios: list[str] = []

    def ask_adapter_name(self, root: Path, hack_path: Path | None, first_answer: object,
                         mode: Literal["opening", "change"] = "opening") -> str | None:
        self.asked_with.append(first_answer)
        self.modes.append(mode)
        return self.names.pop(0)

    def run_studio(self, root: Path, hack_path: Path | None, name: str) -> str | None:
        self.studios.append(name)
        return self.results.pop(0)


def _open_until_done(root: Path, hack_path: Path | None, script: _Script) -> int:
    run: Callable[..., int] = _from_launch("open_until_done")  # type: ignore[assignment]
    code: int = run(root, hack_path, script.ask_adapter_name, script.run_studio)
    return code


def _a_tree_that_opens_runs_the_studio_once_without_asking(scratch: Path) -> None:
    tree: Path = _scratch_tree(scratch)
    script: _Script = _Script([], [None])
    code: int = _open_until_done(tree, None, script)
    need(code == 0, f"exit code {code}, not 0")
    need(script.studios == ["vanilla"], f"the studio ran with {script.studios!r}")
    need(not script.asked_with, f"the user was asked {script.asked_with!r}")


def _backing_out_of_the_question_exits_one_without_a_studio(scratch: Path) -> None:
    world: _World = _scratch_world(scratch)
    script: _Script = _Script([None], [])
    code: int = _open_until_done(world.tree, world.claiming, script)
    need(code == 1, f"exit code {code}, not 1")
    need(not script.studios, f"the studio ran with {script.studios!r}")


def _choosing_again_asks_with_every_claimant_and_runs_the_new_choice(scratch: Path) -> None:
    world: _World = _scratch_world(scratch)
    changing: str = _the_change_result()
    script: _Script = _Script(["fork", "vanilla"], [changing, None])
    code: int = _open_until_done(world.tree, world.claiming, script)
    claimants: type = _from_choice("Claimants")  # type: ignore[assignment]
    both: object = claimants(("fork", "vanilla"))
    need(code == 0, f"exit code {code}, not 0")
    need(script.studios == ["fork", "vanilla"], f"the studio ran with {script.studios!r}")
    need(len(script.asked_with) == 2, f"the user was asked {len(script.asked_with)} time(s), not twice")
    need(script.asked_with[0] == both, f"the first question was asked with {script.asked_with[0]!r}")


class _ChangeScript:
    """What the two injected steps were asked when the studio can ask to change
    adapter: the studio answers with the next result it was given, and the
    question with the next name. The question's mode defaults to opening, so a
    caller that passes none is recorded as opening."""

    def __init__(self, names: list[str | None], results: list[str | None]) -> None:
        self.names: list[str | None] = names
        self.results: list[str | None] = results
        self.modes: list[str] = []
        self.studios: list[str] = []

    def ask_adapter_name(self, root: Path, hack_path: Path | None, first_answer: object,
                         mode: str = OPENING_MODE) -> str | None:
        self.modes.append(mode)
        return self.names.pop(0) if self.names else None

    def run_studio(self, root: Path, hack_path: Path | None, name: str) -> str | None:
        self.studios.append(name)
        return self.results.pop(0) if self.results else None


def _open_until_changed(root: Path, hack_path: Path | None, script: _ChangeScript) -> int:
    run: Callable[..., int] = _from_launch("open_until_done")  # type: ignore[assignment]
    code: int = run(root, hack_path, script.ask_adapter_name, script.run_studio)
    return code


def _the_change_result() -> str:
    constant: str = _from_choice("CHANGE_ADAPTER")  # type: ignore[assignment]
    return constant


def _asking_to_change_adapter_asks_in_change_mode_and_runs_the_new_choice(scratch: Path) -> None:
    world: _World = _scratch_world(scratch)
    changing: str = _the_change_result()
    script: _ChangeScript = _ChangeScript(["fork", "vanilla"], [changing, None])
    code: int = _open_until_changed(world.tree, world.claiming, script)
    need(script.modes == [OPENING_MODE, CHANGE_MODE],
         f"the question was asked in modes {script.modes!r}, not opening then change")
    need(script.studios == ["fork", "vanilla"], f"the studio ran with {script.studios!r}")
    need(code == 0, f"exit code {code}, not 0")


def _a_plain_quit_ends_the_loop(scratch: Path) -> None:
    world: _World = _scratch_world(scratch)
    script: _ChangeScript = _ChangeScript(["fork", "vanilla"], [None])
    code: int = _open_until_changed(world.tree, world.claiming, script)
    need(script.studios == ["fork"], f"after a plain quit the studio ran with {script.studios!r}")
    need(CHANGE_MODE not in script.modes, "after a plain quit the user was asked to change adapter")
    need(code == 0, f"after a plain quit the exit code is {code}, not 0")


def _cancelling_the_change_reopens_the_studio_with_the_previous_name(scratch: Path) -> None:
    world: _World = _scratch_world(scratch)
    changing: str = _the_change_result()
    script: _ChangeScript = _ChangeScript(["fork", None], [changing, None])
    code: int = _open_until_changed(world.tree, world.claiming, script)
    need(script.modes == [OPENING_MODE, CHANGE_MODE],
         f"the question was asked in modes {script.modes!r}, not opening then change")
    need(script.studios == ["fork", "fork"], f"the studio ran with {script.studios!r}, not fork twice")
    need(code == 0, f"exit code {code}, not 0")


# -- the command line still refuses a tree nobody claims ------------------------ #

def _run_main(argv: list[str]) -> tuple[int, str]:
    run: Callable[[list[str]], int] = _from_launch("main")  # type: ignore[assignment]
    captured: io.StringIO = io.StringIO()
    with contextlib.redirect_stderr(captured):
        code: int = run(argv)
    return code, captured.getvalue()


def _need_one_line_refusal(code: int, stderr: str) -> None:
    need(code == REFUSAL_EXIT_CODE, f"exit code {code}, not {REFUSAL_EXIT_CODE}")
    lines: list[str] = stderr.splitlines()
    need(len(lines) == 1, f"{len(lines)} stderr lines, not one: {stderr!r}")
    need(lines[0].startswith("crystal-studio: "), f"stderr says {lines[0]!r}")
    need("Traceback" not in stderr, "the refusal printed a traceback")


def _main_refuses_an_empty_tree(scratch: Path) -> None:
    empty: Path = scratch / "empty"
    empty.mkdir()
    code, stderr = _run_main(["--root", str(empty)])
    _need_one_line_refusal(code, stderr)


def _main_refuses_a_prism_shaped_tree(scratch: Path) -> None:
    tree: Path = _make_prism_shaped_tree(scratch / "prism_shaped")
    code, stderr = _run_main(["--root", str(tree)])
    _need_one_line_refusal(code, stderr)


def _main_refuses_when_no_repo_is_found(scratch: Path) -> None:
    elsewhere: Path = scratch / "elsewhere"
    elsewhere.mkdir()
    here: Path = Path.cwd()
    os.chdir(elsewhere)
    try:
        code, stderr = _run_main([])
    finally:
        os.chdir(here)
    _need_one_line_refusal(code, stderr)


# -- recognising a tree is split from building its adapter ----------------------- #

BACKED_OUT_CODE = 1
PILOT_PAUSE_SECONDS = 0.05
PILOT_ROUNDS = 100


def _split_fork(scratch: Path) -> Path:
    claim: Path = _write_fork(scratch / "split", SPLIT_FORK)
    return claim


def _built_count(fork_file: Path) -> int:
    log: Path = fork_file.with_name(BUILD_LOG)
    return len(log.read_text().splitlines()) if log.exists() else 0


def _tree_only_fork_claims(scratch: Path) -> Path:
    """A tree no installed adapter claims, on which the fork fails to build."""
    tree: Path = scratch / "only_fork"
    tree.mkdir()
    (tree / BROKEN_MARKER).write_text("", encoding="utf-8")
    return tree


def _broken_two_claimant_tree(scratch: Path) -> Path:
    tree: Path = _scratch_tree(scratch)
    (tree / BROKEN_MARKER).write_text("", encoding="utf-8")
    return tree


@expected_failure("looking at a saved adapter and looking around build no adapter")
def _looking_builds_no_adapter(scratch: Path) -> None:
    tree: Path = _scratch_tree(scratch)
    fork: Path = _split_fork(scratch)
    opened: object = _look_at_saved(tree, "fork", fork)
    need(isinstance(opened, _opened_class()), f"asking fork answered {opened!r}")
    answer: object = _look_around(tree, fork)
    claimants: type = _from_choice("Claimants")  # type: ignore[assignment]
    need(answer == claimants(("fork", "vanilla")), f"looking around answered {answer!r}")
    need(_built_count(fork) == 0, f"fork was built {_built_count(fork)} time(s) by asking")


@expected_failure("mounting the chosen adapter builds that one alone")
def _mounting_builds_the_chosen_adapter_alone(scratch: Path) -> None:
    tree: Path = _scratch_tree(scratch)
    fork: Path = _split_fork(scratch)
    other: Hack = _mount_chosen(tree, fork, "vanilla")
    need(_built_count(fork) == 0, "fork was built although vanilla was chosen")
    need(other.name == "vanilla", f"chose vanilla and mounted {other.name!r}")
    try:
        forked: Hack = _mount_chosen(tree, fork, "fork")
    except UnknownTree as refused:
        raise AssertionError(f"the chosen fork was not mounted: {refused}") from refused
    need(forked.name == "fork", f"chose fork and mounted {forked.name!r}")
    need(_built_count(fork) == 1, f"fork was built {_built_count(fork)} time(s), not once")


def _open_split_session(tree: Path, fork: Path) -> Session:
    try:
        session: Session = _open_session(tree, fork, "fork")
    except UnknownTree as refused:
        raise AssertionError(f"the session did not open the fork adapter: {refused}") from refused
    return session


def _handed_files(session: Session) -> ParsedTree:
    files: ParsedTree | None = getattr(session.hack.reads, "handed_files", None)
    need(files is not None, "the session handed the adapter no files")
    return cast(ParsedTree, files)


@expected_failure("a session hands its adapter a read-only view of its copy")
def _a_session_hands_the_adapter_a_view_not_the_copy(scratch: Path) -> None:
    tree: Path = _scratch_tree(scratch)
    (tree / NOTES).write_bytes(b"of this tree")
    fork: Path = _split_fork(scratch)
    session: Session = _open_split_session(tree, fork)
    files: ParsedTree = _handed_files(session)
    need(isinstance(files, ReadOnlyTree) and not isinstance(files, LoadedTree),
         f"the adapter was handed {type(files).__name__}, not a read-only view")
    read: bytes | None = files.read_content(NOTES)
    need(read == b"of this tree", f"the view reads {read!r}, not the tree's file")


@expected_failure("a re-read hands the adapter a new, empty copy")
def _a_reread_hands_the_adapter_a_new_empty_copy(scratch: Path) -> None:
    tree: Path = _scratch_tree(scratch)
    notes: Path = tree / NOTES
    notes.write_bytes(b"before")
    fork: Path = _split_fork(scratch)
    session: Session = _open_split_session(tree, fork)
    first: ParsedTree = _handed_files(session)
    first.read_content(NOTES)
    notes.write_bytes(b"after")
    session.reload()
    second: ParsedTree = _handed_files(session)
    need(second is not first, "the re-read handed the adapter the same view")
    read: bytes | None = second.read_content(NOTES)
    need(read == b"after", f"after the re-read the view reads {read!r}: the copy was kept")


class _SessionScript(_Script):
    """A script whose studio opens a real session for the fork, as the studio
    does on construction, and only records the other names."""

    def run_studio(self, root: Path, hack_path: Path | None, name: str) -> str | None:
        self.studios.append(name)
        if name == "fork":
            Session(root, hack_path, adapter=name)
        return self.results.pop(0) if self.results else None


def _open_with_failures(tree: Path, fork: Path, script: _Script) -> int:
    try:
        code: int = _open_until_done(tree, fork, script)
    except UnknownTree as escaped:
        raise AssertionError(f"the failure escaped open_until_done: {escaped}") from escaped
    return code


def _need_failure_shown(script: _Script, question: int) -> None:
    need(len(script.asked_with) > question,
         f"the user was asked {len(script.asked_with)} time(s): {script.asked_with!r}")
    answer: object = script.asked_with[question]
    need(isinstance(answer, _failed_class()), f"question {question} was asked with {answer!r}")
    reason: str = getattr(answer, "reason")
    need(BUILD_FAILURE in reason, f"the reason {reason!r} is not the adapter's")
    need(script.modes[question] == OPENING_MODE,
         f"question {question} was asked in {script.modes[question]!r} mode")


@expected_failure("a sole claimant that fails at the first opening reaches the dialogs")
def _a_sole_claimant_that_fails_to_build_reaches_the_dialogs(scratch: Path) -> None:
    tree: Path = _tree_only_fork_claims(scratch)
    script: _SessionScript = _SessionScript([None], [])
    fork: Path = _split_fork(scratch)
    code: int = _open_with_failures(tree, fork, script)
    need(code == BACKED_OUT_CODE, f"exit code {code}, not {BACKED_OUT_CODE}")
    need(script.studios == ["fork"], f"the studio ran with {script.studios!r}")
    _need_failure_shown(script, 0)


@expected_failure("a saved adapter that fails to build reaches the dialogs, then the pick opens")
def _a_saved_adapter_that_fails_to_build_reaches_the_dialogs(scratch: Path) -> None:
    tree: Path = _broken_two_claimant_tree(scratch)
    saved: str = json.dumps({SAVED_KEY: "fork"})
    _write_prefs(tree, saved)
    script: _SessionScript = _SessionScript(["vanilla"], [None])
    fork: Path = _split_fork(scratch)
    code: int = _open_with_failures(tree, fork, script)
    need(script.studios == ["fork", "vanilla"], f"the studio ran with {script.studios!r}")
    _need_failure_shown(script, 0)
    need(code == 0, f"exit code {code}, not 0")


@expected_failure("an adapter picked at the opening that fails to build reaches the dialogs")
def _an_adapter_picked_at_the_opening_that_fails_reaches_the_dialogs(scratch: Path) -> None:
    tree: Path = _broken_two_claimant_tree(scratch)
    script: _SessionScript = _SessionScript(["fork", None], [])
    fork: Path = _split_fork(scratch)
    code: int = _open_with_failures(tree, fork, script)
    need(script.studios == ["fork"], f"the studio ran with {script.studios!r}")
    _need_failure_shown(script, 1)
    need(code == BACKED_OUT_CODE, f"exit code {code}, not {BACKED_OUT_CODE}")


@expected_failure("picking the failed adapter again shows the dialogs again")
def _picking_the_failed_adapter_again_shows_the_dialogs_again(scratch: Path) -> None:
    tree: Path = _broken_two_claimant_tree(scratch)
    saved: str = json.dumps({SAVED_KEY: "fork"})
    _write_prefs(tree, saved)
    script: _SessionScript = _SessionScript(["fork", None], [])
    fork: Path = _split_fork(scratch)
    code: int = _open_with_failures(tree, fork, script)
    need(script.studios == ["fork", "fork"], f"the studio ran with {script.studios!r}")
    _need_failure_shown(script, 0)
    _need_failure_shown(script, 1)
    need(code == BACKED_OUT_CODE, f"exit code {code}, not {BACKED_OUT_CODE}")


@expected_failure("an adapter picked in the settings menu that fails reaches the same dialogs")
def _an_adapter_picked_in_the_settings_menu_that_fails_reaches_the_dialogs(scratch: Path) -> None:
    tree: Path = _broken_two_claimant_tree(scratch)
    saved: str = json.dumps({SAVED_KEY: "vanilla"})
    _write_prefs(tree, saved)
    script: _SessionScript = _SessionScript(["fork", None], [_the_change_result()])
    fork: Path = _split_fork(scratch)
    code: int = _open_with_failures(tree, fork, script)
    need(script.studios == ["vanilla", "fork"], f"the studio ran with {script.studios!r}")
    need(script.modes == [CHANGE_MODE, OPENING_MODE],
         f"the questions were asked in modes {script.modes!r}, not change then opening")
    _need_failure_shown(script, 1)
    need(code == BACKED_OUT_CODE, f"exit code {code}, not {BACKED_OUT_CODE}")


@expected_failure("a studio that ends on a failed adapter is not a normal quit")
def _a_studio_that_ends_on_a_failed_adapter_shows_the_dialogs(scratch: Path) -> None:
    tree: Path = _scratch_tree(scratch)
    failed: type = _failed_class()
    result: Any = failed(BUILD_FAILURE)
    script: _Script = _Script([None], [result])
    code: int = _open_until_done(tree, None, script)
    need(code == BACKED_OUT_CODE, f"exit code {code}, not {BACKED_OUT_CODE}")
    need(script.asked_with == [result], f"the user was asked {script.asked_with!r}")
    need(script.modes == [OPENING_MODE], f"asked in modes {script.modes!r}")
    need(script.studios == ["vanilla"], f"the studio ran with {script.studios!r}")


async def _shown_words(app: OpeningApp) -> str:
    async with app.run_test() as pilot:
        for _ in range(PILOT_ROUNDS):
            await pilot.pause(PILOT_PAUSE_SECONDS)
            if len(app.screen_stack) > 1:
                break
        return " ".join(str(widget.render()) for widget in app.screen.query(Static))


@expected_failure("the dialog of an adapter that failed is titled for this adapter")
def _the_failure_dialog_is_titled_for_this_adapter(scratch: Path) -> None:
    tree: Path = _scratch_tree(scratch)
    failed: type = _failed_class()
    first: Any = failed(BUILD_FAILURE)
    app: OpeningApp = OpeningApp(tree, None, first)
    reading: Coroutine[Any, Any, str] = _shown_words(app)
    words: str = asyncio.run(reading)
    need(BUILD_FAILURE in words, f"the dialog does not show the reason: {words!r}")
    need(FAILED_TITLE in words, f"the dialog is not titled {FAILED_TITLE!r}: {words!r}")


async def _press_reread(app: Studio, marker: Path) -> object:
    async with app.run_test() as pilot:
        await pilot.pause()
        marker.write_text("", encoding="utf-8")
        await pilot.press("r")
        for _ in range(PILOT_ROUNDS):
            await pilot.pause(PILOT_PAUSE_SECONDS)
            if app.return_value is not None:
                break
    return app.return_value


def _result_of_a_reread(scratch: Path, marker_name: str) -> object:
    tree: Path = _scratch_tree(scratch)
    fork: Path = _split_fork(scratch)
    try:
        app: Studio = Studio(tree, fork, adapter="fork")
    except UnknownTree as refused:
        raise AssertionError(f"the studio did not open the fork adapter: {refused}") from refused
    pressing: Coroutine[Any, Any, object] = _press_reread(app, tree / marker_name)
    try:
        return asyncio.run(pressing)
    except UnknownTree as escaped:
        raise AssertionError(f"the re-read did not catch the failure: {escaped}") from escaped


def _need_ended_on_failure(result: object, reason_part: str) -> None:
    need(isinstance(result, _failed_class()),
         f"the studio ended with {result!r}, not SavedAdapterFailed")
    reason: str = getattr(result, "reason")
    need(reason_part in reason, f"the reason {reason!r} is not the adapter's")


@expected_failure("a re-read that fails to build ends the studio with the reason")
def _a_reread_that_fails_to_build_ends_the_studio_with_the_reason(scratch: Path) -> None:
    result: object = _result_of_a_reread(scratch, BROKEN_MARKER)
    _need_ended_on_failure(result, BUILD_FAILURE)


@expected_failure("a re-read whose adapter no longer claims the tree ends the studio with why")
def _a_reread_of_a_tree_no_longer_claimed_ends_the_studio_with_the_reason(scratch: Path) -> None:
    result: object = _result_of_a_reread(scratch, GONE_MARKER)
    _need_ended_on_failure(result, FORK_NEAR_MISS_REASON)


CHECKS: list[tuple[str, Callable[[Path], None]]] = [
    ("1a. no studio.json: no saved adapter", _saved_is_none_without_a_file),
    ("1b. a corrupt studio.json: no saved adapter", _saved_is_none_for_a_corrupt_file),
    ("1c. a null saved name: no saved adapter", _saved_is_none_for_a_null_value),
    ("1d. an empty saved name: no saved adapter", _saved_is_none_for_an_empty_value),
    ("2a. a remembered name reads back", _remembered_name_reads_back),
    ("2b. remembering keeps the file's other keys", _remembering_keeps_other_keys),
    ("2c. a read-only .devtools raises OSError", _remembering_in_a_read_only_directory_raises),
    ("3a. a saved installed adapter opens its own hack", _saved_adapter_opens_its_own_hack),
    ("3b. a saved --hack-path adapter opens its own hack",
     _saved_adapter_from_the_hack_path_opens_its_own_hack),
    ("4a. a saved adapter that declines reports its own reason",
     _saved_adapter_that_declines_reports_its_reason),
    ("4b. a saved name that is not installed reports the mount's reason",
     _saved_adapter_not_installed_reports_the_mounts_reason),
    ("5a. look_around on a two-claimant tree lists both, sorted",
     _look_around_lists_both_claimants),
    ("5b. look_around on the pinned pokecrystal tree lists vanilla alone",
     _look_around_lists_a_sole_claimant),
    ("5c. look_around on a Prism-shaped tree reports vanilla's and polished's near-misses",
     _look_around_reports_every_near_miss_when_nothing_claims),
    ("6. a saved choice asks only that adapter", _saved_adapter_is_the_only_one_asked),
    ("7a. no choice between two claimants is ambiguous",
     _no_choice_between_two_claimants_is_ambiguous),
    ("7b. a chosen name mounts that adapter", _chosen_name_mounts_that_adapter),
    ("7c. a chosen name that declines raises with its reason",
     _chosen_name_that_declines_raises_with_its_reason),
    ("8a. a Session given an adapter opens it and reads the first map",
     _session_opens_the_chosen_adapter),
    ("8b. a Session given a --hack-path adapter mounts that one alone",
     _session_mounts_the_hack_path_adapter_it_was_given),
    ("8c. reload keeps the chosen adapter", _session_reload_keeps_the_chosen_adapter),
    ("11a. main refuses an empty tree with one stderr line and exit 2",
     _main_refuses_an_empty_tree),
    ("11b. main refuses a Prism-shaped tree with one stderr line and exit 2",
     _main_refuses_a_prism_shaped_tree),
    ("11c. main refuses when no repo root is found with one stderr line and exit 2",
     _main_refuses_when_no_repo_is_found),
    ("10a. a tree one adapter claims, nothing saved: open that adapter",
     _decides_a_tree_one_adapter_claims_opens_it),
    ("10b. a saved choice that still claims the tree: open it",
     _decides_a_saved_choice_opens_it),
    ("10c. two claimants and nothing saved: ask, with both names first",
     _decides_two_claimants_without_a_choice_asks),
    ("10d. a saved choice that declines: ask, with its reason first",
     _decides_a_saved_choice_that_declines_asks),
    ("10e. nobody claims the tree: refuse, naming the tree",
     _decides_a_tree_nobody_claims_refuses_naming_it),
    ("10f. one claimant opens and saves nothing",
     _decides_one_claimant_opens_and_saves_nothing),
    ("12a. a tree that opens runs the studio once and asks nothing",
     _a_tree_that_opens_runs_the_studio_once_without_asking),
    ("12b. backing out of the question exits 1 and runs no studio",
     _backing_out_of_the_question_exits_one_without_a_studio),
    ("12c. choosing again asks with every claimant and runs the new choice",
     _choosing_again_asks_with_every_claimant_and_runs_the_new_choice),
    ("18. an answer saved with remember_adapter is not asked again",
     _decide_does_not_ask_again_after_an_answer_is_saved),
    ("25a. asking to change adapter asks in change mode, then runs the studio with the new choice",
     _asking_to_change_adapter_asks_in_change_mode_and_runs_the_new_choice),
    ("25b. a plain quit ends the loop",
     _a_plain_quit_ends_the_loop),
    ("25c. cancelling the change reopens the studio with the previous name",
     _cancelling_the_change_reopens_the_studio_with_the_previous_name),
    ("26a. looking builds no adapter", _looking_builds_no_adapter),
    ("26b. mounting builds the chosen adapter alone", _mounting_builds_the_chosen_adapter_alone),
    ("27a. a session hands the adapter a view, not the copy",
     _a_session_hands_the_adapter_a_view_not_the_copy),
    ("27b. a re-read hands the adapter a new, empty copy",
     _a_reread_hands_the_adapter_a_new_empty_copy),
    ("28a. a sole claimant that fails to build reaches the dialogs",
     _a_sole_claimant_that_fails_to_build_reaches_the_dialogs),
    ("28b. a saved adapter that fails to build reaches the dialogs",
     _a_saved_adapter_that_fails_to_build_reaches_the_dialogs),
    ("28c. an adapter picked at the opening that fails reaches the dialogs",
     _an_adapter_picked_at_the_opening_that_fails_reaches_the_dialogs),
    ("28d. picking the failed adapter again shows the dialogs again",
     _picking_the_failed_adapter_again_shows_the_dialogs_again),
    ("28e. an adapter picked in the settings menu that fails reaches the dialogs",
     _an_adapter_picked_in_the_settings_menu_that_fails_reaches_the_dialogs),
    ("28f. a studio that ends on a failed adapter shows the dialogs",
     _a_studio_that_ends_on_a_failed_adapter_shows_the_dialogs),
    ("28g. the dialog is titled for this adapter", _the_failure_dialog_is_titled_for_this_adapter),
    ("29a. a re-read that fails to build ends the studio with the reason",
     _a_reread_that_fails_to_build_ends_the_studio_with_the_reason),
    ("29b. a re-read of a tree no longer claimed ends the studio with the reason",
     _a_reread_of_a_tree_no_longer_claimed_ends_the_studio_with_the_reason),
]


def main(argv: list[str]) -> int:
    markers_ignored: bool = "--runxfail" in argv
    for label, body in CHECKS:
        reason: str | None = None if markers_ignored else _EXPECTED_FAILURES.get(body.__name__)
        with tempfile.TemporaryDirectory() as scratch:
            scratch_dir: Path = Path(scratch)
            run_check(label, lambda body=body, d=scratch_dir: body(d), reason)  # type: ignore[misc]
    with tempfile.TemporaryDirectory() as scratch:
        scratch_dir = Path(scratch)
        _session_without_an_adapter_still_refuses_two_claimants(scratch_dir)
    print(f"\n{TALLY.failed} failed")
    return 1 if TALLY.failed else 0


if __name__ == "__main__":
    exit_code: int = main(sys.argv[1:])
    sys.exit(exit_code)
