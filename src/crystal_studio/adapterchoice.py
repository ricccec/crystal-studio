"""Which adapter the studio opens a tree with, and the answer it remembers.

The mount refuses a tree two adapters claim, so the studio asks the user once
and keeps the name in the tree's `studio.json`. This module is the model of
that choice: it reads and writes the name, and turns the mount's answers into
plain data a view can draw. It draws nothing.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from crystal_studio_sdk.contract import Hack, ParsedTree
from crystal_studio_sdk.contract.mount import (Claimant, Claims, NearMiss,
                                               UnknownTree, ask_adapter,
                                               find_claims, mount)

from . import prefs

CHANGE_ADAPTER = "change-adapter"
"""What the studio ends with when the user asks to pick another adapter."""


class AdapterFailed(UnknownTree):
    """The chosen adapter does not claim the tree, or claims it and cannot be
    built. `reason` is the adapter's own words when it declined with some, and
    otherwise the mount's, around the adapter's exception when one was raised."""

    def __init__(self, root: Path, adapter: str, reason: str) -> None:
        self.reason: str = reason
        super().__init__(f"{adapter} does not open {root}: {reason}")


@dataclass(frozen=True)
class Opened:
    """The saved adapter still claims the tree; it is not built yet."""
    claimant: Claimant


@dataclass(frozen=True)
class SavedAdapterFailed:
    """The chosen adapter did not open the tree: it is not installed, does not
    claim it, or cannot be built; `reason` says which."""
    reason: str


@dataclass(frozen=True)
class Claimants:
    """Every adapter that claims the tree, by registry name, sorted."""
    names: tuple[str, ...]


@dataclass(frozen=True)
class NoClaimant:
    """No adapter claims the tree; each one's near-miss says why."""
    near_misses: tuple[NearMiss, ...]


FirstAnswer = SavedAdapterFailed | Claimants | NoClaimant
"""What the studio knows when it must ask the user something."""

StudioResult = str | SavedAdapterFailed | None
"""What the studio ends with: `CHANGE_ADAPTER`, the failure of its adapter, or
None when the user quit."""


def saved_adapter(root: Path) -> str | None:
    """The adapter name this tree remembers, or None when it remembers none."""
    name: str | None = prefs.read_prefs(root).get(prefs.ADAPTER)
    return name or None


def remember_adapter(root: Path, name: str) -> None:
    """Keep `name` as this tree's adapter. Raises OSError if the tree will not
    take it."""
    prefs.save_pref(root, prefs.ADAPTER, name)


def look_at_saved(root: Path, name: str, hack_path: Path | None) -> Opened | SavedAdapterFailed:
    """Ask only the adapter registered as `name`."""
    asked: Claimant | NearMiss = ask_adapter(root, name, hack_path)
    if isinstance(asked, NearMiss):
        return SavedAdapterFailed(asked.reason)
    return Opened(asked)


def look_around(root: Path, hack_path: Path | None) -> Claimants | NoClaimant:
    """Ask every adapter, and say who claims the tree or why nobody does."""
    claims: Claims = find_claims(root, hack_path)
    if claims.claimed:
        return Claimants(tuple(sorted(claims.claimed)))
    return NoClaimant(tuple(claims.missed))


def mount_chosen(root: Path, hack_path: Path | None, adapter: str | None,
                 files: ParsedTree) -> Hack:
    """The hack of the chosen adapter, built to read through `files`;
    :class:`AdapterFailed` when it does not open the tree. With no adapter
    named, the mount's own rule: the one claimant opens, and no claimant, several,
    or one that cannot be built raise a plain `UnknownTree`, never that."""
    if adapter is None:
        return mount(root, hack_path, files)
    asked: Claimant | NearMiss = ask_adapter(root, adapter, hack_path)
    built: Hack | NearMiss = (asked if isinstance(asked, NearMiss)
                              else asked.build_hack(files))
    if isinstance(built, NearMiss):
        raise AdapterFailed(root, adapter, built.reason)
    return built
