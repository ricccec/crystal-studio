"""The `crystal-studio` command line: decide how a tree opens, ask when it cannot be decided."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from pret_toolkit.shared import paths

from . import adapterchoice
from .adapterchoice import (AdapterFailed, Claimants, FirstAnswer, NoClaimant,
                            Opened, SavedAdapterFailed, StudioResult)
from .app import Studio
from .opening import AskMode, OpeningApp

_REFUSED_EXIT_CODE = 2
_QUIT_EXIT_CODE = 1


@dataclass(frozen=True)
class Open:
    """The tree opens with this adapter, no question asked."""
    name: str


@dataclass(frozen=True)
class Ask:
    """The user has to answer first; `first_answer` says what is known."""
    first_answer: FirstAnswer


@dataclass(frozen=True)
class Refuse:
    """No adapter claims the tree and none was chosen before."""
    message: str


def decide(root: Path, hack_path: Path | None) -> Open | Ask | Refuse:
    """How `root` opens. Only an answer is ever saved, so a tree one adapter
    claims opens without one."""
    saved: str | None = adapterchoice.saved_adapter(root)
    if saved is not None:
        asked: Opened | SavedAdapterFailed = adapterchoice.look_at_saved(root, saved, hack_path)
        return Open(saved) if isinstance(asked, Opened) else Ask(asked)
    looked: Claimants | NoClaimant = adapterchoice.look_around(root, hack_path)
    if isinstance(looked, NoClaimant):
        return Refuse(_refusal_naming(root, looked))
    if len(looked.names) == 1:
        return Open(looked.names[0])
    return Ask(looked)


def _refusal_naming(root: Path, nobody: NoClaimant) -> str:
    voices: list[str] = [f"{miss.hack}: {' '.join(miss.reason.split())}" for miss in nobody.near_misses]
    return f"no adapter claims {root} ({'; '.join(voices)})"


def open_until_done(
    root: Path,
    hack_path: Path | None,
    ask_adapter_name: Callable[[Path, Path | None, FirstAnswer | None, AskMode], str | None],
    run_studio: Callable[[Path, Path | None, str], StudioResult],
) -> int:
    """Open the tree, asking first when it cannot be decided. The studio ends
    with `CHANGE_ADAPTER` when the user wants another adapter; then every adapter
    is asked, and backing out of that keeps the adapter the studio had. When the
    adapter fails, at the opening or on a re-read, the user is shown why and
    asked for another. The exit code is 0 once the user quits the studio, 1 when
    the user backs out before it opens or after the adapter failed, even a
    studio that had been open, and 2 on a refusal."""
    decided: Open | Ask | Refuse = decide(root, hack_path)
    if isinstance(decided, Refuse):
        sys.stderr.write(f"crystal-studio: {decided.message}\n")
        return _REFUSED_EXIT_CODE
    name: str | None = (decided.name if isinstance(decided, Open)
                        else ask_adapter_name(root, hack_path, decided.first_answer, "opening"))
    if name is None:
        return _QUIT_EXIT_CODE
    while (result := _run_studio_to_result(run_studio, root, hack_path, name)) is not None:
        failed: SavedAdapterFailed | None = (
            result if isinstance(result, SavedAdapterFailed) else None)
        mode: AskMode = "change" if failed is None else "opening"
        answer: str | None = ask_adapter_name(root, hack_path, failed, mode)
        if answer is None and failed is not None:
            return _QUIT_EXIT_CODE
        name = name if answer is None else answer
    return 0


def _run_studio_to_result(
    run_studio: Callable[[Path, Path | None, str], StudioResult],
    root: Path,
    hack_path: Path | None,
    name: str,
) -> StudioResult:
    """What the studio ended with; an adapter that fails while the studio is
    being opened ends it too."""
    try:
        return run_studio(root, hack_path, name)
    except AdapterFailed as failed:
        return SavedAdapterFailed(failed.reason)


def _ask_in_terminal(root: Path, hack_path: Path | None, first_answer: FirstAnswer | None,
                     mode: AskMode) -> str | None:
    return OpeningApp(root, hack_path, first_answer, mode).run()


def _run_studio(root: Path, hack_path: Path | None, adapter: str) -> StudioResult:
    return Studio(root, hack_path, adapter=adapter).run()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="crystal-studio",
        description="Author a map: see it, see what's on it, see what's wrong with it.")
    ap.add_argument("--root", type=Path, default=None, help="the disassembly to open (default: the one the current directory is in)")
    ap.add_argument("--hack-path", type=Path, default=None, dest="hack_path",
                    help="a claim.py (or its directory) to mount alongside the "
                         "installed adapters — for authoring one without a reinstall")
    args = ap.parse_args(argv)

    try:
        root: Path = args.root or paths.find_repo_root()
    except paths.RepoNotFound as exc:
        sys.stderr.write(f"crystal-studio: {exc}\n")
        return _REFUSED_EXIT_CODE
    return open_until_done(root, args.hack_path, _ask_in_terminal, _run_studio)
