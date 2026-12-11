"""The two questions asked before a tree opens: a message to read, and a yes or a no.

Like every screen here they read no repo; the text arrives as plain strings.
"""

from __future__ import annotations

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Static

_CSS = """
    {name} {{ align: center middle; }}
    #opening {{ width: 92; height: auto; max-height: 90%;
                border: round $accent; background: $surface; }}
    #opening-title {{ padding: 0 1; background: $accent; color: $text; }}
    #opening-text {{ height: auto; max-height: 24; padding: 1; }}
    #opening-buttons {{ height: 3; align: right middle; padding: 0 1; }}
"""


class Notice(ModalScreen[None]):
    """A message, and an OK. Enter and escape close it."""

    BINDINGS = [Binding("escape", "close", "Close"), Binding("enter", "close", "Close")]

    CSS = _CSS.format(name="Notice")

    def __init__(self, title: str, text: str) -> None:
        super().__init__()
        self._title = title
        self._text = text

    def compose(self) -> ComposeResult:
        with Vertical(id="opening"):
            yield Static(self._title, id="opening-title")
            yield VerticalScroll(Static(Text(self._text)), id="opening-text")
            with Horizontal(id="opening-buttons"):
                yield Button("OK", variant="primary", id="ok")

    def on_mount(self) -> None:
        self.query_one("#ok", Button).focus()

    @on(Button.Pressed, "#ok")
    def action_close(self) -> None:
        self.dismiss(None)


class Question(ModalScreen[bool]):
    """A question with Yes and No. Escape answers No."""

    BINDINGS = [Binding("escape", "no", "No")]

    CSS = _CSS.format(name="Question")

    def __init__(self, title: str, text: str) -> None:
        super().__init__()
        self._title = title
        self._text = text

    def compose(self) -> ComposeResult:
        with Vertical(id="opening"):
            yield Static(self._title, id="opening-title")
            yield VerticalScroll(Static(Text(self._text)), id="opening-text")
            with Horizontal(id="opening-buttons"):
                yield Button("No", id="no")
                yield Button("Yes", variant="primary", id="yes")

    def on_mount(self) -> None:
        self.query_one("#yes", Button).focus()

    @on(Button.Pressed, "#yes")
    def action_yes(self) -> None:
        self.dismiss(True)

    @on(Button.Pressed, "#no")
    def action_no(self) -> None:
        self.dismiss(False)
