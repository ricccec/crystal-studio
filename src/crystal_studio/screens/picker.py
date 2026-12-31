"""A list of things to pick one from, narrowed by typing."""

from __future__ import annotations

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Input, OptionList, Static


class Picker(ModalScreen[int | None]):
    """A list of things, one of which you want. Dismisses with its index.

    It filters, because the list it most often shows is every text block in a
    map, and a talkative town has forty of them. Typing narrows; the index it
    dismisses with is always the caller's, never the filtered list's — get that
    backwards and picking the third line of a filtered list rewords whatever
    happened to be third before you typed.
    """

    BINDINGS = [Binding("escape", "dismiss_none", "Cancel")]

    CSS = """
    Picker { align: center middle; }
    #picker { width: 82; height: auto; max-height: 80%;
              border: round $accent; background: $surface; }
    #picker-title { padding: 0 1; background: $accent; color: $text; }
    #picker-filter { border: none; height: 3; background: $surface; }
    #picker-list { height: auto; max-height: 24; border: none; }
    """

    def __init__(self, title: str, rows: list[str] | list[Text],
                 *, filterable: bool = False) -> None:
        super().__init__()
        self._title = title
        self._rows = rows
        self._filterable = filterable
        #: The caller's index for each row currently on screen.
        self._shown = list(range(len(rows)))

    def compose(self) -> ComposeResult:
        with Vertical(id="picker"):
            yield Static(self._title, id="picker-title")
            if self._filterable:
                yield Input(placeholder="filter", id="picker-filter")
            yield OptionList(*self._rows, id="picker-list")

    def on_mount(self) -> None:
        self.query_one("#picker-list", OptionList).focus()

    @on(Input.Changed, "#picker-filter")
    def _filtered(self, event: Input.Changed) -> None:
        needle = event.value.strip().lower()
        options = self.query_one("#picker-list", OptionList)
        options.clear_options()

        self._shown = [i for i, row in enumerate(self._rows)
                       if needle in _plain(row).lower()]
        options.add_options([self._rows[i] for i in self._shown])
        if self._shown:
            options.highlighted = 0

    @on(Input.Submitted, "#picker-filter")
    def _focus_list(self) -> None:
        self.query_one("#picker-list", OptionList).focus()

    @on(OptionList.OptionSelected, "#picker-list")
    def _chose(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(self._shown[event.option_index])

    def action_dismiss_none(self) -> None:
        self.dismiss(None)


def _plain(row: str | Text) -> str:
    return row if isinstance(row, str) else row.plain
