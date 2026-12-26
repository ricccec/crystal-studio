"""The strip along the top of the window: always on screen, one `Settings` menu.

The menu's rows are `SETTINGS_ENTRIES`, read each time the menu opens, so a
further setting is one more entry and no new code path. Choosing a row ends
the app with that entry's result; cancelling the menu ends nothing.
"""

from __future__ import annotations

from dataclasses import dataclass

from textual import events, on
from textual.app import App, ComposeResult
from textual.containers import Horizontal
from textual.message import Message
from textual.widgets import Static

from .adapterchoice import CHANGE_ADAPTER, StudioResult
from .screens import Picker

MENU_TITLE = "Settings"


@dataclass(frozen=True)
class SettingsEntry:
    """One row of the settings menu, and what choosing it answers."""
    label: str
    result: str


SETTINGS_ENTRIES: list[SettingsEntry] = [SettingsEntry(label="Adapter", result=CHANGE_ADAPTER)]


class MenuBar(Horizontal):
    """A one-row strip with a clickable `Settings` label."""

    DEFAULT_CSS = """
    MenuBar { height: 1; dock: top; background: $accent; }
    MenuBar #menu-settings { width: auto; padding: 0 1; }
    """

    class Opened(Message):
        """The `Settings` label was clicked."""

    def compose(self) -> ComposeResult:
        yield Static(MENU_TITLE, id="menu-settings")

    @on(events.Click, "#menu-settings")
    def _clicked_settings(self) -> None:
        self.post_message(MenuBar.Opened())


class MenuHost(App[StudioResult]):
    """An app that shows a `MenuBar`: a click on `Settings` or F10 opens the
    menu, and a chosen entry ends the app with that entry's result."""

    def action_open_menu(self) -> None:
        self._show_settings_menu()

    @on(MenuBar.Opened)
    def _show_settings_menu(self) -> None:
        entries: list[SettingsEntry] = list(SETTINGS_ENTRIES)
        labels: list[str] = [entry.label for entry in entries]
        menu: Picker = Picker(MENU_TITLE, labels)

        def chosen(index: int | None) -> None:
            if index is not None:
                self.exit(entries[index].result)

        self.push_screen(menu, chosen)
