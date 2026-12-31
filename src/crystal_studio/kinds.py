"""What the studio says about each kind of entity a map is made of.

A tree's schemas say which kinds there are and which fields each one has. How a
kind is titled, laid out, annotated and lettered on the grid is the same for
every tree, and is here.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum, auto

from crystal_studio_sdk.contract import EntityKind, EntitySchema, FieldName
from pret_toolkit.shared import coords


class Layout(Enum):
    #: A row for each entity and a column for each field.
    ROWS = auto()
    #: A row for each field, with its label beside its value.
    FIELD_AND_VALUE = auto()
    #: The kind is no tab.
    NO_TAB = auto()


@dataclass(frozen=True)
class KindTable:
    title: str
    #: What the "Add new…" row offers to add. Empty: nothing is added here.
    adds: str = ""
    #: Shown above the table.
    note: str = ""
    #: What an entity of the kind is drawn as on the grid.
    letter: str = ""
    layout: Layout = Layout.ROWS
    #: The fields that group the rows, outermost first: blank where they repeat.
    grouped: tuple[FieldName, ...] = ()
    hidden_when_empty: bool = False


_ROOF_IS_READ_ONLY = (
    "read-only — a roof belongs to the whole map group, not to this map. "
    "Editing it here would repaint every town in the group."
)

_WILD_IS_READ_ONLY = (
    "read-only — wild records are fixed-size and read by position; "
    "a short one shifts every map below it. Edit data/wild/*.asm by hand."
)

KIND_TABLES: dict[EntityKind, KindTable] = {
    EntityKind.MAP: KindTable("Attributes", layout=Layout.FIELD_AND_VALUE),
    EntityKind.NPC: KindTable("NPCs", adds="NPC", letter=coords.PERSON),
    EntityKind.TRAINER: KindTable("Trainers", adds="trainer", letter=coords.TRAINER),
    EntityKind.PROP: KindTable("Objects", adds="object", letter=coords.ITEM),
    EntityKind.WARP: KindTable("Warps", adds="warp", letter=coords.WARP),
    EntityKind.SIGN: KindTable("Signposts", adds="signpost", letter=coords.SIGN),
    EntityKind.TRIGGER: KindTable("Triggers", adds="trigger", letter=coords.TRIGGER),
    EntityKind.CONNECTION: KindTable("Connections", adds="connection"),
    EntityKind.ROOF: KindTable("Roof", note=_ROOF_IS_READ_ONLY,
                               layout=Layout.FIELD_AND_VALUE, hidden_when_empty=True),
    EntityKind.WILD_SLOT: KindTable(
        "Wild", note=_WILD_IS_READ_ONLY,
        grouped=(FieldName("table"), FieldName("time"))),
    EntityKind.TEXT: KindTable("Text", layout=Layout.NO_TAB),
}

#: The kinds with a letter, the one that shows on a shared tile first.
LETTER_PRECEDENCE: tuple[EntityKind, ...] = (
    EntityKind.TRAINER, EntityKind.NPC, EntityKind.PROP, EntityKind.SIGN,
    EntityKind.TRIGGER, EntityKind.WARP)

#: The tab a map gets in place of the entries that cannot be read.
UNREADABLE_TITLE = "Unreadable"


def list_tab_titles(schemas: Sequence[EntitySchema]) -> tuple[str, ...]:
    """Every tab a tree with these schemas can show, in the order of the tab strip:
    the unreadable one stands after the connections, or last without them."""
    kinds: list[EntityKind] = [
        schema.kind for schema in schemas
        if KIND_TABLES[schema.kind].layout is not Layout.NO_TAB]
    titles: list[str] = [KIND_TABLES[kind].title for kind in kinds]
    unreadable_at: int = (kinds.index(EntityKind.CONNECTION) + 1
                          if EntityKind.CONNECTION in kinds else len(kinds))
    titles.insert(unreadable_at, UNREADABLE_TITLE)
    return tuple(titles)
