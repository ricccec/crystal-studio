"""Polished's dialogue-overflow linter: its own widths over the shared rules.

Polished shares the overflow question with vanilla and everything that answers
it except the width reader and the files it is read from, so the fork is two
hook overrides on the family linter, not a second linter. The rules, the box,
the parse and the suppression channel are `..vanilla.lint`'s, unchanged.
"""

from __future__ import annotations

from pathlib import Path

from ..vanilla.lint.context import FamilyLintContext
from ..vanilla.metrics import Metrics
from . import metrics


class PolishedLintContext(FamilyLintContext):
    """The family linter measuring with polished's n-gram width reader."""

    @property
    def engine_files(self) -> tuple[str, ...]:
        return metrics.ENGINE_FILES

    def load_text_metrics(self) -> Metrics:
        return metrics.load(self.root)


def build(root: Path) -> PolishedLintContext:
    """Polished's family linter: its n-gram width reader over the shared rules."""
    from ..vanilla.catalog import labels_by_const
    labels: dict[str, str] = dict(labels_by_const(root))
    return PolishedLintContext(root, labels)
