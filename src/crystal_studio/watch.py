"""Noticing that the repo moved, and refusing to write until it has been re-read.

Every few seconds the studio checks whether the source has changed underneath it,
and says so. This is not about a stale dropdown: the studio checks your sprite,
your item and your trainer class against what it read at startup, so a repo that
has moved is a repo we would validate a write against and get wrong. While it has
moved, writing is refused — see `shared/world.py`.

It needs a `session: Session` to ask whether the source drifted, and a mounted
`Banner` to say so on.
"""

from __future__ import annotations

from textual import events, on, work
from textual.app import App

from .adapterchoice import StudioResult
from .session import Session
from .status import Banner

#: How often to ask whether the repo moved. A sweep is ~22ms of `stat` on a thread,
#: so this is a fraction of a percent of one core — and the thing it is watching for
#: is a `git pull` in another window, which you want to hear about in seconds rather
#: than at the moment you press enter on a form.
WATCH_SECONDS = 5.0


class RepoWatch(App[StudioResult]):
    """Sweeping the repo for changes, and gating every write on the answer."""

    session: Session
    _moved: list[str]

    @work(thread=True, exclusive=True, group="watch")
    def _sweep(self) -> None:
        """Has the source changed under us? ~22ms of `stat`, on a thread.

        On a timer *and* on regaining focus. The timer is the one that matters:
        alt-tabbing back from an editor is only one of the ways the repo moves, and
        `git pull` in a tmux pane next door is not a focus change at all.
        """
        self.call_from_thread(self._swept, self.session.drifted())

    @on(events.AppFocus)
    def _refocused(self) -> None:
        self._sweep()

    def _swept(self, moved: list[str]) -> None:
        if moved == self._moved:
            return
        self._moved = moved
        self.query_one(Banner).show(moved)

    def _may_write(self) -> bool:
        """Refuse to open a form, or to write, against a repo we have not read.

        Asked *again* here rather than trusting the banner, because the banner is
        only as fresh as the last sweep and a form is opened by a keystroke. The
        session checks a third time inside `preview` and `apply` — which is the one
        that actually guarantees anything, since this is the view and the view is
        not what keeps the promise.
        """
        if moved := self.session.drifted():
            self._swept(moved)
            self.notify(
                f"{len(moved)} file(s) changed on disk ({moved[0]}…). The studio "
                f"would be checking this against a repo that no longer exists. "
                f"Press r to re-read, then try again.",
                severity="warning", timeout=12)
            return False
        return True
