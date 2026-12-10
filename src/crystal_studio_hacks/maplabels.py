"""The top-level labels of a map file, in order.

A top-level label is a line that opens with a word character and a colon; an
indented line and a `.local` label are not one. This is the opinion-free read
that each adapter's claim asks its own question of.
"""

from __future__ import annotations

import re

_TOP_LEVEL_LABEL: re.Pattern[str] = re.compile(r"^(\w+)::?")


def top_level_labels(text: str) -> list[str]:
    """The names of the column-0 labels in `text`, first to last."""
    names: list[str] = []
    for line in text.splitlines():
        found = _TOP_LEVEL_LABEL.match(line)
        if found is not None:
            names.append(found.group(1))
    return names
