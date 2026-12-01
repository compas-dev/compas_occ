"""Keep element attributes attached to native topology identities."""

import json
from collections.abc import Sequence
from copy import deepcopy
from typing import TYPE_CHECKING
from typing import Any
from typing import Optional
from typing import Union
from uuid import UUID
from uuid import uuid4

from OCC.Core import BRepBuilderAPI
from OCC.Core import TopExp
from OCC.Core import TopoDS
from OCC.Core import TopTools

from compas.geometry.brep._interchange_validation import _encode_element_attributes

if TYPE_CHECKING:
    from compas.geometry import BrepEdge
    from compas.geometry import BrepFace
    from compas.geometry import BrepVertex
    from compas.geometry.brep.interchange import _ElementData


class _ElementAttributes:
    def __init__(self) -> None:
        # OCC compares the TShape and accumulated location, ignoring orientation.
        self._shapes = TopTools.TopTools_IndexedMapOfShape()
        self._entries: dict[int, tuple[UUID, dict[str, Any]]] = {}

    def bind(self, element: "Union[BrepVertex, BrepEdge, BrepFace]", shape: TopoDS.TopoDS_Shape) -> None:
        if shape.IsNull():
            return
        index = self._shapes.Add(shape)
        entry = self._entries.get(index)
        if entry is None:
            self._entries[index] = element.guid, element.attributes
        else:
            element._bind_attributes(*entry)

    def has_attributes(self, shape: TopoDS.TopoDS_Shape) -> bool:
        entry = self._entries.get(self._shapes.FindIndex(shape))
        return bool(entry and entry[1])

    def export(self, shapes: Sequence[TopoDS.TopoDS_Shape]) -> list["_ElementData"]:
        records: list["_ElementData"] = []
        for index, shape in enumerate(shapes):
            entry = self._entries.get(self._shapes.FindIndex(shape))
            if entry is None:
                continue
            identifier, attributes = entry
            record: "_ElementData" = {"index": index, "id": str(identifier)}
            if attributes:
                record["attributes_json"] = _encode_element_attributes(attributes)
            records.append(record)
        return records

    def restore(self, shapes: Sequence[TopoDS.TopoDS_Shape], records: Sequence["_ElementData"]) -> None:
        for record in records:
            shape_index = self._shapes.Add(shapes[record["index"]])
            self._entries[shape_index] = UUID(record["id"]), json.loads(record.get("attributes_json", "{}"))

    def remap(self, root: TopoDS.TopoDS_Shape, history: BRepBuilderAPI.BRepBuilderAPI_ModifyShape, *, copy: bool) -> "_ElementAttributes":
        source = TopTools.TopTools_IndexedMapOfShape()
        TopExp.topexp.MapShapes(root, source)
        result = _ElementAttributes()
        for index, (identifier, attributes) in self._entries.items():
            shape = self._shapes.FindKey(index)
            if source.Contains(shape):
                native_index = result._shapes.Add(history.ModifiedShape(shape))
                result._entries[native_index] = (uuid4(), deepcopy(attributes)) if copy else (identifier, attributes)
        return result


def _get_element_attributes(shape: TopoDS.TopoDS_Shape) -> Optional[_ElementAttributes]:
    return getattr(shape, "_compas_element_attributes", None)


def _attach_element_attributes(shape: TopoDS.TopoDS_Shape, attributes: _ElementAttributes) -> None:
    setattr(shape, "_compas_element_attributes", attributes)


def _require_element_attributes(shape: TopoDS.TopoDS_Shape) -> _ElementAttributes:
    attributes = _get_element_attributes(shape)
    if attributes is None:
        attributes = _ElementAttributes()
        _attach_element_attributes(shape, attributes)
    return attributes


def _remap_element_attributes(source: TopoDS.TopoDS_Shape, target: TopoDS.TopoDS_Shape, history: BRepBuilderAPI.BRepBuilderAPI_ModifyShape, *, copy: bool) -> None:
    attributes = _get_element_attributes(source)
    if attributes is not None:
        _attach_element_attributes(target, attributes.remap(source, history, copy=copy))
