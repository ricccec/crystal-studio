"""The questions asked before a tree opens, when the studio cannot just open it.

A small app of its own, run before the studio: the studio's session mounts an
adapter on construction, and what is being decided here is which one. It exits
with the adapter's name, or with None when the user backed out. It saves the
name it exits with. In change mode it asks every adapter at once, since there
is no saved failure to start from.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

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
_SAVE_FAILED_TITLE = "The choice was not saved"
_SAVED_FILE = "studio.json"
_CURRENT_MARK = " (current)"

AskMode = Literal["opening", "change"]


class OpeningApp(App[str | None]):
    """Asks, in order, until an adapter is named or the user quits."""

    def __init__(self, root: Path, hack_path: Path | None, first_answer: FirstAnswer | None,
                 mode: AskMode = "opening") -> None:
        super().__init__()
        self._root = root
        self._hack_path = hack_path
        self._first_answer = first_answer
        self._mode = mode
        self._current: str | None = adapterchoice.saved_adapter(root) if mode == "change" else None

    def on_mount(self) -> None:
        self._ask()

    @work
    async def _ask(self) -> None:
        answer: Claimants | NoClaimant | None = await self._find_answer()
        name: str | None = None if answer is None else await self._choose_adapter_name(answer)
        if name is not None:
            await self._remember(name)
        self.exit(name)

    async def _find_answer(self) -> Claimants | NoClaimant | None:
        if self._mode == "change":
            return adapterchoice.look_around(self._root, self._hack_path)
        return await self._find_answer_after_failure(self._first_answer)

    async def _find_answer_after_failure(self, answer: FirstAnswer | None) -> Claimants | NoClaimant | None:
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
        rows: list[str] = [name + _CURRENT_MARK if name == self._current else name for name in answer.names]
        index: int | None = await self.push_screen_wait(Picker(_PICK_TITLE, rows))
        return None if index is None else answer.names[index]

    async def _remember(self, name: str) -> None:
        try:
            adapterchoice.remember_adapter(self._root, name)
        except OSError as refused:
            text: str = f"Could not save the choice in {_SAVED_FILE}: {refused}"
            await self.push_screen_wait(Notice(_SAVE_FAILED_TITLE, text))
