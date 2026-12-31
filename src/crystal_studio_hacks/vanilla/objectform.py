"""One form over the forms of several object adders, with a box for the kind."""

from __future__ import annotations

from crystal_studio_sdk.contract import (Action, ActionError, Field, FieldName,
                                         FieldType, FieldValues, Form, SourceText)
from crystal_studio_sdk.record_entities import BridgedForm

_KIND_FIELD: FieldName = FieldName("kind")
_ITEM_FIELD: FieldName = FieldName("item")


class ObjectForm(Form):
    """The chosen kind's form, under a box that chooses it. A kind is an adder's
    name. A box that names no kind shows the first kind's fields."""

    def __init__(self, forms: tuple[BridgedForm, ...]) -> None:
        self.title = "Add an object"
        self.sketches = False
        self.initial_values: FieldValues = {}
        self._forms: dict[str, BridgedForm] = {form.action_class.name: form
                                               for form in forms}
        self._first_kind: str = forms[0].action_class.name

    def list_fields(self, current_values: FieldValues) -> tuple[Field, ...]:
        kind_field: Field = Field(_KIND_FIELD, "Kind", FieldType.CHOICE,
                                  required=False, default=self._first_kind)
        chosen: BridgedForm = self._find_shown_form(current_values)
        return (kind_field, *chosen.list_fields(current_values))

    def list_choices(self, field: FieldName, typed: str,
                     current_values: FieldValues) -> list[SourceText]:
        if field == _KIND_FIELD:
            return [SourceText(kind) for kind in self._forms]
        chosen: BridgedForm = self._find_shown_form(current_values)
        return chosen.list_choices(field, typed, current_values)

    def suggest_values(self, changed_field: FieldName,
                       current_values: FieldValues) -> dict[FieldName, SourceText]:
        """A new kind suggests its own item, so a box you have not typed in
        follows the kind."""
        if changed_field != _KIND_FIELD:
            chosen: BridgedForm = self._find_shown_form(current_values)
            return chosen.suggest_values(changed_field, current_values)
        named: BridgedForm | None = self._find_named_form(current_values)
        if named is None:
            return {}
        return {field.name: SourceText(field.default)
                for field in named.list_fields(current_values)
                if field.name == _ITEM_FIELD}

    def submit(self, current_values: FieldValues) -> Action:
        named: BridgedForm | None = self._find_named_form(current_values)
        if named is None:
            typed: str = current_values.get(_KIND_FIELD, SourceText(""))
            raise ActionError(f"{typed!r} is not a kind of object")
        return named.submit(current_values)

    def _find_named_form(self, values: FieldValues) -> BridgedForm | None:
        kind: str = values.get(_KIND_FIELD, SourceText(""))
        return self._forms.get(kind)

    def _find_shown_form(self, values: FieldValues) -> BridgedForm:
        return self._find_named_form(values) or self._forms[self._first_kind]
