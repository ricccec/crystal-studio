"""What the vanilla writer, and polished's on top of it, adds to open a form by
intent: the maps, the words on one of them, and the single form over the several
object adders."""

from __future__ import annotations

from abc import abstractmethod
from pathlib import Path

from crystal_studio_sdk.contract import EntityKind, Form, MapConst, MapLabel, TextRef
from crystal_studio_sdk.record_entities import BridgedForm, BridgedWrites
from . import catalog, events
from .objectform import ObjectForm


class VanillaOpenForms(BridgedWrites):
    """The part of the vanilla writer that `open_form` needs on top of the writer's
    named methods."""

    @abstractmethod
    def locate_map_file(self, label: str) -> Path: ...

    def list_maps(self) -> dict[MapLabel, MapConst]:
        attributes: dict[str, catalog.Attr] = catalog.attrs(self.root)
        return {MapLabel(label): MapConst(attr.const)
                for label, attr in attributes.items()}

    def list_texts(self, label: MapLabel) -> list[TextRef]:
        path: Path = self.root / self.locate_map_file(label)
        return events.texts(path)

    def combine_adders(self, kind: EntityKind, adders: tuple[BridgedForm, ...]) -> Form:
        """Only objects have several adders here."""
        return ObjectForm(adders)
