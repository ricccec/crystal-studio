"""The `crystal-studio` command line: pick the tree to open, refuse one no adapter claims."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from crystal_studio_api import mount as hackmount
from pret_toolkit.shared import paths

from .app import Studio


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
        root = args.root or paths.find_repo_root()
        # Mounted once here for the *error*: an unrecognisable tree should be
        # refused on stderr, before a full-screen TUI has repainted the
        # terminal. The session mounts its own, through the same override.
        hackmount.mount(root, args.hack_path)
    except (paths.RepoNotFound, hackmount.UnknownTree) as exc:
        print(f"crystal-studio: {exc}", file=sys.stderr)
        return 2

    Studio(root, args.hack_path).run()
    return 0
