"""Filling in a form. The confirmation is next door.

Nothing in here knows what an NPC is. The screen draws a `contract.Form`: it asks
which fields there are, what a pick list offers and what follows from a change,
and puts a box on screen for each field. The adapter that made the form holds
every rule, so a new field renders without this file being touched, and the
moment an `if field.name == "sprite"` appears here, the seam has leaked.

Each change to the one-line box you are in asks again. Suggestions fill only the
boxes you have not typed in, the fields are listed once more, and the boxes are
built again only when the names of the fields differ. A change in a dialogue box
asks nothing; it only marks the words as yours. A value with no box is still
submitted.

The dialogue box carries a second thing: what each line costs in *tiles*, against
the box the field names. `#` is four tiles, not one, and the speech bubble is
eighteen columns wide, so the count updates on the keystroke.

A form that `sketches` gets a **Preview map** button, which draws the map you
have described before a byte is written. It is drawn on the studio's *main* grid,
and the form gets out of the way while you look: a route is forty blocks across,
and a map you can only see the corner of cannot tell you whether its shape is
right. Your answers leave with the :class:`~..model.Draft` and come back in the
form the app reopens.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from functools import partial

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widget import Widget
from textual.widgets import Button, Input, Label, Static, TextArea

from .answers import FormAnswers
from .speech import Dialogue

import crystal_studio_sdk.contract as contract
from crystal_studio_sdk.contract import (ActionError, FieldName, FieldType,
                                         FieldValues, SourceText)
from crystal_studio_sdk.contract.schema import Field
from ..combo import Combo
from ..session import Draft, Preview, Session


class Form(ModalScreen[Preview | Draft | None]):
    """One adapter's form, on screen.

    Submitting writes nothing. It asks the form for its action and *previews* it,
    which is where a change that cannot be built at all (a sprite that doesn't
    exist, a party index past the end of the group) refuses. The message is shown
    under the form with everything you typed still in it.
    """

    BINDINGS = [
        Binding("escape", "cancel", "Cancel"),
        Binding("ctrl+s", "submit", "Preview"),
        # Only ever on a form that can draw itself, and the footer says so only
        # there — see `check_action`. Reachable by tab as well, but a form with
        # nineteen fields is one you should not have to tab to the end of.
        Binding("ctrl+d", "draw", "Preview map"),
    ]

    CSS = """
    /* The combo's dropdown lives on the screen rather than in the scrolling body,
       so that a field near the bottom of a long form can still show its list over
       whatever is beneath it instead of being clipped by the scroll box. */
    Form { align: center middle; layers: base dropdown; }
    #form { width: 78; height: auto; max-height: 90%;
            border: round $accent; background: $surface; }
    #form-title { padding: 0 1; background: $accent; color: $text; }
    #form-body { height: auto; max-height: 24; padding: 1 1 0 1; }
    #form-error { padding: 0 1; color: $error; height: auto; }
    #form-buttons { height: 3; align: right middle; padding: 0 1; }
    .field-label { color: $text-muted; }
    .field-help { color: $text-disabled; }
    .field-fixed { color: $accent; text-style: bold; }
    Dialogue { height: 10; border: solid $panel; }
    """

    def __init__(self, form: contract.Form, session: Session,
                 cursor: tuple[int, int] | None = None,
                 values: dict[str, str] | None = None) -> None:
        super().__init__()
        self._form = form
        self._session = session
        opening: dict[str, str] = {name: value
                                   for name, value in form.initial_values.items()}
        self._answers = FormAnswers({**opening, **(values or {})}, cursor)
        #: The fields on screen.
        self._shown: tuple[Field, ...] = ()
        #: Why the last submit was refused, if it was.
        self.error = ""

    def compose(self) -> ComposeResult:
        # Asked twice: what a field says can depend on what another box is to
        # hold, and that is known only once the fields are.
        self._shown = self._list_fields()
        self._shown = self._list_fields()
        with Vertical(id="form"):
            yield Static(self._form.title, id="form-title")
            with VerticalScroll(id="form-body"):
                for f in self._shown:
                    yield from self._widgets(f)
            yield Static(id="form-error")
            with Horizontal(id="form-buttons"):
                yield Button("Cancel", id="cancel")
                if self._form.sketches:
                    yield Button("Preview map", id="draw")
                yield Button("Preview", variant="primary", id="ok")

    def _widgets(self, f: Field) -> list[Widget]:
        note: Static = Static(id=f"note-{f.name}", classes="field-help")
        _write_note(note, f.note)
        if f.type is FieldType.FIXED:
            # Decided by context, not typed. Shown, because you should be able to
            # see *which* block you are about to reword.
            shown: str = f"{f.label}: {self._answers.prefill(f)}"
            return [Label(shown, classes="field-fixed"), note]

        out: list[Widget] = [Label(f.label, classes="field-label")]
        if f.help:
            out.append(Label(f.help, classes="field-help"))
        out.append(self._build_box(f))
        out.append(note)
        return out

    def _build_box(self, f: Field) -> Widget:
        value: str = self._answers.prefill(f)
        box_id: str = f"field-{f.name}"
        match f.type:
            case FieldType.LINES:
                # Not a bare TextArea: a Dialogue draws what each line costs in
                # tiles in its own right margin.
                return Dialogue(value, id=box_id)
            case FieldType.CHOICE:
                list_options: Callable[[str], Sequence[str]] = partial(
                    self._list_choices, f.name)
                return Combo(list_options, value=value, id=box_id)
            case _:
                return Input(value=value, id=box_id)

    # -- asking the form ---------------------------------------------------------- #
    def values(self) -> dict[str, str]:
        """The form as it stands.

        What is in the boxes, plus what is carried for fields with no box, plus,
        for a field whose box is not on screen *yet*, what it is about to be filled
        with: the party list depends on the class before the class has a box.
        """
        out: dict[str, str] = self._answers.copy_carried()
        for f in self._shown:
            widget: Widget | None = self._widget(f.name)
            if isinstance(widget, Dialogue):
                out[f.name] = widget.text
            elif isinstance(widget, Input):
                out[f.name] = widget.value
            else:
                out[f.name] = self._answers.prefill(f)      # not mounted, or fixed
        return out

    def _read_field_values(self) -> FieldValues:
        return {FieldName(name): SourceText(value)
                for name, value in self.values().items()}

    def _list_fields(self) -> tuple[Field, ...]:
        return self._form.list_fields(self._read_field_values())

    def _list_choices(self, name: FieldName, typed: str) -> Sequence[str]:
        # A box that has just left can still be asked for its list.
        if not self._is_shown(name):
            return []
        return self._form.list_choices(name, typed, self._read_field_values())

    def _is_shown(self, name: str) -> bool:
        return any(f.name == name for f in self._shown)

    def _widget(self, name: str) -> Widget | None:
        found = self.query(f"#field-{name}")
        return found.first() if found else None

    def on_mount(self) -> None:
        self._focus_first()
        self._retile()

    def _focus_first(self) -> None:
        # The first thing you can type in — which for "Edit dialogue" is the text
        # area, since its only other field is fixed.
        for widget in self.query("#form-body Input, #form-body TextArea"):
            widget.focus()
            return

    # -- one field changing the rest -------------------------------------------- #
    @on(TextArea.Changed)
    def _typed(self, event: TextArea.Changed) -> None:
        if self.focused is event.text_area:
            self._answers.mark_typed((event.text_area.id or "").removeprefix("field-"))
        self._retile()

    @on(Input.Changed)
    async def _edited(self, event: Input.Changed) -> None:
        name: str = (event.input.id or "").removeprefix("field-")
        # A box the program fills reports a change too. Only a change to the box
        # you are in is yours.
        if self.focused is not event.input or not self._is_shown(name):
            return
        self._answers.mark_typed(name)
        self._apply_suggestions(FieldName(name))
        await self._refresh_fields(name)

    def _apply_suggestions(self, changed: FieldName) -> None:
        """Fill in what the form says follows, never over an answer you gave."""
        suggested: dict[FieldName, SourceText] = self._form.suggest_values(
            changed, self._read_field_values())
        untyped: dict[FieldName, SourceText] = {
            name: value for name, value in suggested.items()
            if not self._answers.was_typed(name)}
        # Carried too, for a box that is not on screen yet.
        self._answers.carry({**self._answers.copy_carried(), **untyped})
        for name, value in untyped.items():
            widget: Widget | None = self._widget(name)
            if isinstance(widget, Dialogue):
                widget.text = value
            elif isinstance(widget, Input):
                widget.value = value

    async def _refresh_fields(self, changed: str) -> None:
        """List the fields again. The boxes are built again only when the names
        differ: a rebuild you cannot see would still take the cursor out of the
        box you are typing in."""
        fields: tuple[Field, ...] = self._list_fields()
        if [f.name for f in fields] != [f.name for f in self._shown]:
            await self._rebuild_boxes(fields, changed)
            return
        self._shown = fields
        for f in fields:
            _write_note(self.query_one(f"#note-{f.name}", Static), f.note)
        self._retile()

    async def _rebuild_boxes(self, fields: tuple[Field, ...], changed: str) -> None:
        # Everything typed so far is carried across, including into fields that are
        # about to leave: change an object from an item ball to a tree and back, and
        # the item is still there.
        self._answers.carry(self.values())
        self._shown = fields
        body = self.query_one("#form-body", VerticalScroll)
        await body.remove_children()
        self._shown = self._list_fields()       # asked again, as when composing
        for f in self._shown:
            await body.mount_all(self._widgets(f))
        self._retile()
        # Back to the field you were on — it is the one that caused all this, and
        # a rebuild that dumped you at the top of the form would punish you for
        # using it.
        if (widget := self._widget(changed)) is not None:
            widget.focus()

    # -- the map, before it exists ---------------------------------------------- #
    @on(Button.Pressed, "#draw")
    def action_draw(self) -> None:
        """Show me what I have described, on the real grid, full size.

        Every field on this form is a way for the answer to be *not yet* — a height
        you have typed one digit of, a `.blk` you have not pointed at. None of those
        is an error, but none of them is a picture either, so what the adapter says
        about why it cannot draw goes where a refusal goes, and you carry on typing.

        Closing the form to draw is the trade, and the whole of it is given back:
        the values leave with the :class:`Draft` and come back in the form the app
        reopens. Nothing has been written.
        """
        if not self._form.sketches:
            return
        values: dict[str, str] = self.values()
        try:
            action: contract.Action = self._form.submit(self._read_field_values())
            view = self._session.sketch(action)
        except ActionError as err:
            self._refuse(str(err))
            return
        if view is None:
            self._refuse("there is nothing to draw yet")
            return
        self.dismiss(Draft(values=values, view=view))

    def check_action(self, action: str, parameters: tuple) -> bool | None:
        # A form that cannot draw itself should not advertise a key that draws it.
        if action == "draw":
            return True if self._form.sketches else None
        return True

    def _retile(self) -> None:
        """Measure every dialogue box in the form, on every keystroke.

        Cheap enough to do it this way: the metrics are cached on the session and
        measuring a line is a walk over its tokens. The answer goes back into the
        box it came from — see `screens/speech.py`.

        On a tree that declares no text metrics there is nothing to measure
        with, so the gutter is simply absent — the words are still yours to
        type, the tile counts were never a promise this tree made.
        """
        if not self._session.measures:
            return
        for f in self._shown:
            if f.type is not FieldType.LINES:
                continue
            box = self.query_one(f"#field-{f.name}", Dialogue)
            box.measured(self._session.measure(box.text, f.box))

    # -- leaving ----------------------------------------------------------------- #
    @on(Button.Pressed, "#ok")
    def action_submit(self) -> None:
        try:
            action: contract.Action = self._form.submit(self._read_field_values())
            preview: Preview = self._session.preview(action)
        except ActionError as err:
            self._refuse(str(err))
            return
        self.dismiss(preview)

    def _refuse(self, why: str) -> None:
        """Under the form, with everything you typed still in it."""
        self.error = why
        self.query_one("#form-error", Static).update(Text(why, style="bold red"))

    @on(Button.Pressed, "#cancel")
    def action_cancel(self) -> None:
        self.dismiss(None)

    @on(Input.Submitted)
    def _next_field(self) -> None:
        self.focus_next()


def _write_note(line: Static, note: str) -> None:
    """An empty note takes no line."""
    line.update(note)
    line.display = bool(note)
