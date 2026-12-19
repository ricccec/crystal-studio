"""Which adapter the studio opens a tree with, and the answer it remembers.

The mount refuses a tree two adapters claim, so the studio asks the user once
and keeps the name in the tree's `studio.json`. This module is the model of
that choice: it reads and writes the name, and turns the mount's answers into
plain data a view can draw. It draws nothing.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from crystal_studio_sdk.contract import Hack
from crystal_studio_sdk.contract.mount import (Claims, NearMiss, UnknownTree, ask_adapter,
                                      find_claims, mount)

from . import prefs

CHANGE_ADAPTER = "change-adapter"
"""What the studio ends with when the user asks to pick another adapter."""


@dataclass(frozen=True)
class Opened:
    """The saved adapter still claims the tree, and this is its hack."""
    hack: Hack


@dataclass(frozen=True)
class SavedAdapterFailed:
    """The saved adapter is not installed or no longer claims the tree;
    `reason` is its own words, or the mount's when it said none."""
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
    asked: Hack | NearMiss = ask_adapter(root, name, hack_path)
    if isinstance(asked, NearMiss):
        return SavedAdapterFailed(asked.reason)
    return Opened(asked)


def look_around(root: Path, hack_path: Path | None) -> Claimants | NoClaimant:
    """Ask every adapter, and say who claims the tree or why nobody does."""
    claims: Claims = find_claims(root, hack_path)
    if claims.claimed:
        return Claimants(tuple(sorted(claims.claimed)))
    return NoClaimant(tuple(claims.missed))


def mount_chosen(root: Path, hack_path: Path | None, adapter: str | None) -> Hack:
    """The hack of the chosen adapter. With no choice, the mount's own rule:
    one claimant opens, none or several raise."""
    if adapter is None:
        return mount(root, hack_path)
    asked: Hack | NearMiss = ask_adapter(root, adapter, hack_path)
    if isinstance(asked, NearMiss):
        raise UnknownTree(f"{adapter} does not claim {root}: {asked.reason}")
    return asked
