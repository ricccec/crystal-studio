"""What a form's boxes are to hold: what was carried in, what the cursor knows,
and which boxes hold an answer you typed yourself."""

from __future__ import annotations

from crystal_studio_sdk.contract import FieldType
from crystal_studio_sdk.contract.schema import Field

#: Fields the grid can answer for you. The cursor is *on* the tile; making you
#: read its coordinates off the status bar and type them back in would be a way
#: of introducing a typo into the one number that is already known.
CURSOR_FIELDS = {"y": 0, "x": 1}


class FormAnswers:
    def __init__(self, carried: dict[str, str],
                 cursor: tuple[int, int] | None) -> None:
        #: The values already known, by field name, whether or not the field has
        #: a box.
        self._carried = carried
        self._cursor = cursor
        #: The fields whose value came from *you*, rather than from a default or
        #: from another field filling them in. Nothing may overwrite one of
        #: these: a form that undoes your typing because you later changed a menu
        #: is a form you cannot trust with the thing you typed.
        self._typed: set[str] = set()

    def prefill(self, field: Field) -> str:
        """What is carried, then what the cursor knows, then the default."""
        if field.name in self._carried:
            return self._carried[field.name]
        if self._cursor and field.name in CURSOR_FIELDS and field.type is FieldType.INT:
            return str(self._cursor[CURSOR_FIELDS[field.name]])
        return field.default

    def carry(self, values: dict[str, str]) -> None:
        self._carried = values

    def copy_carried(self) -> dict[str, str]:
        return dict(self._carried)

    def mark_typed(self, name: str) -> None:
        self._typed.add(name)

    def was_typed(self, name: str) -> bool:
        return name in self._typed
