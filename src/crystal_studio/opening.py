"""The questions asked before a tree opens, when the studio cannot just open it.

A small app of its own, run before the studio: the studio's session mounts an
adapter on construction, and what is being decided here is which one. It exits
with the adapter's name, or with None when the user backed out. It saves the
name it exits with.
"""

from __future__ import annotations

from pathlib import Path

from textual import work
from textual.app import App

from . import adapterchoice
from .adapterchoice import Claimants, FirstAnswer, NoClaimant, SavedAdapterFailed
from .screens import Notice, Picker, Question

_ASK_ELSEWHERE_TITLE = "The saved adapter does not open this tree"
_OTHER_ADAPTERS_TITLE = "Other adapters"
_ELSEWHERE_QUESTION = "Look for other adapters?"
_CONFIRM_TITLE = "One adapter claims this tree"
_PICK_TITLE = "Which adapter should open this tree?"
_NOTHING_CLAIMS_TITLE = "No adapter claims this tree"
_SAVED_FILE = "studio.json"


class OpeningApp(App[str | None]):
    """Asks, in order, until an adapter is named or the user quits."""

    def __init__(self, root: Path, hack_path: Path | None, first_answer: FirstAnswer) -> None:
        super().__init__()
        self._root = root
        self._hack_path = hack_path
        self._first_answer = first_answer

    def on_mount(self) -> None:
        self._ask()

    @work
    async def _ask(self) -> None:
        answer: Claimants | NoClaimant | None = await self._find_answer_after_failure(self._first_answer)
        name: str | None = None if answer is None else await self._choose_adapter_name(answer)
        if name is not None:
            self._remember(name)
        self.exit(name)

    async def _find_answer_after_failure(self, answer: FirstAnswer) -> Claimants | NoClaimant | None:
        if not isinstance(answer, SavedAdapterFailed):
            return answer
        await self.push_screen_wait(Notice(_ASK_ELSEWHERE_TITLE, answer.reason))
        wants_more: bool = await self.push_screen_wait(Question(_OTHER_ADAPTERS_TITLE, _ELSEWHERE_QUESTION))
        if not wants_more:
            return None
        return adapterchoice.look_around(self._root, self._hack_path)

    async def _choose_adapter_name(self, answer: Claimants | NoClaimant) -> str | None:
        if isinstance(answer, NoClaimant):
            lines: list[str] = [f"{miss.hack} {miss.reason}" for miss in answer.near_misses]
            await self.push_screen_wait(Notice(_NOTHING_CLAIMS_TITLE, "\n".join(lines)))
            return None
        if len(answer.names) == 1:
            only: str = answer.names[0]
            confirmed: bool = await self.push_screen_wait(Question(_CONFIRM_TITLE, f"Use {only}?"))
            return only if confirmed else None
        index: int | None = await self.push_screen_wait(Picker(_PICK_TITLE, list(answer.names)))
        return None if index is None else answer.names[index]

    def _remember(self, name: str) -> None:
        try:
            adapterchoice.remember_adapter(self._root, name)
        except OSError as refused:
            self.notify(f"Could not save the choice in {_SAVED_FILE}: {refused}", severity="warning")
