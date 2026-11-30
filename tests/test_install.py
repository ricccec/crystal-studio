#!/usr/bin/env python3
"""Check `install.sh` without the network: it parses, and a dry run changes nothing.

A dry run in an empty home directory has to walk all seven steps, read the
pinned pokecrystal commit out of this repo's own `pyproject.toml`, and leave the
home directory as empty as it found it. The pin is read with `awk`, so it is
compared with what `tomllib` reads from the same file; and a `pyproject.toml`
with no pin must stop the clone, or the comparison could pass on a parser that
prints whatever it finds.

What this cannot check is the real run: uv, the clone and the two downloads all
need the network, and opening the IDE needs a terminal.

    python tests/test_install.py
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
INSTALLER = REPO / "install.sh"
PYPROJECT = REPO / "pyproject.toml"
STEP_COUNT = 7

_failures = 0


def check(label: str, cond: bool, detail: str = "") -> None:
    global _failures
    ok = bool(cond)
    if not ok:
        _failures += 1
    print(f"  {'ok  ' if ok else 'FAIL'} {label}"
          f"{(': ' + detail) if detail and not ok else ''}")


def run_installer(home: Path, pyproject: Path,
                  *args: str) -> subprocess.CompletedProcess[str]:
    env: dict[str, str] = {
        "HOME": str(home),
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "CRYSTAL_STUDIO_PYPROJECT_URL": pyproject.as_uri(),
        "TERM": "dumb",
    }
    return subprocess.run(["sh", str(INSTALLER), *args], env=env,
                          stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, timeout=60)


def read_pin_with_tomllib() -> str:
    data: dict = tomllib.loads(PYPROJECT.read_text())
    return data["tool"]["pret-test"]["upstreams"]["pokecrystal"]["commit"]


def test_the_script_parses() -> None:
    print("install.sh — the shell parses it")
    result = subprocess.run(["sh", "-n", str(INSTALLER)],
                            capture_output=True, text=True)
    check("sh -n accepts install.sh", result.returncode == 0, result.stderr)


def test_a_dry_run_changes_nothing() -> None:
    print("install.sh — a dry run walks every step and writes nothing")
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        result = run_installer(home, PYPROJECT, "--dry-run", "--yes")
        check("the dry run succeeds", result.returncode == 0, result.stderr)
        for n in range(1, STEP_COUNT + 1):
            check(f"step {n} is announced", f"[{n}/{STEP_COUNT}]" in result.stdout)
        pin: str = read_pin_with_tomllib()
        check("it checks out the same pinned commit tomllib reads",
              f"switch --quiet -c main {pin}" in result.stdout, result.stdout)
        left: list[Path] = list(home.iterdir())
        check("the home directory is still empty", not left, str(left))


def test_falsified() -> None:
    print("install.sh — the checks above can fail")
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp) / "home"
        home.mkdir()
        unpinned = Path(tmp) / "pyproject.toml"
        unpinned.write_text("[tool.pret-test]\n")
        result = run_installer(home, unpinned, "--dry-run", "--yes")
        check("a pyproject.toml with no pin stops the clone",
              result.returncode != 0 and "names no pokecrystal commit" in result.stderr,
              result.stdout + result.stderr)
        result = run_installer(home, PYPROJECT, "--no-such-option")
        check("an unknown option is refused",
              result.returncode != 0 and "unknown option" in result.stderr,
              result.stderr)


def main() -> int:
    test_the_script_parses()
    test_a_dry_run_changes_nothing()
    test_falsified()
    print("all checks passed" if not _failures else f"{_failures} check(s) failed")
    return 1 if _failures else 0


if __name__ == "__main__":
    sys.exit(main())
