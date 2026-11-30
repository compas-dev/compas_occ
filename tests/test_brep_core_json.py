import json
from contextlib import nullcontext
from math import pi

import pytest
from OCC.Core.BRep import BRep_Builder
from OCC.Core.TopoDS import TopoDS_Shape
from OCC.Core.TopoDS import TopoDS_Wire

import compas
from compas.geometry import Box
from compas.geometry import Brep
from compas.geometry import Point
from compas.geometry import Sphere
from compas.geometry import brep_json_context
from compas.geometry.brep.errors import BrepInvalidError
from compas_occ.brep import OCCBrep


@pytest.fixture
def box_brep():
    return Brep(native_brep=OCCBrep.from_box(Box(1, 2, 3)).native_brep, name="Asymmetric box", units="mm")


def _assert_box(original, restored):
    assert type(restored) is Brep
    assert restored.guid == original.guid
    assert restored.name == original.name
    assert restored.is_valid
    assert restored.is_solid
    assert restored.area == pytest.approx(22)
    assert restored.volume == pytest.approx(6)


def test_brep_json_file_uses_shared_occ_data_by_default(tmp_path, box_brep):
    path = tmp_path / "box.json"
    box_brep.to_json(path)
    assert box_brep.__data__["schema"] == "compas.brep"

    envelope = json.loads(path.read_text())
    assert envelope["dtype"] == "compas.geometry/Brep"
    assert envelope["data"]["schema"] == "compas.brep.interchange"
    assert envelope["data"]["version"] == 1
    assert envelope["data"]["units"] == "mm"
    assert "native" not in envelope["data"]

    with brep_json_context(backend="occ"):
        restored = Brep.from_json(path)
    _assert_box(box_brep, restored)
    assert restored.units == "mm"


def test_nested_compas_json_handles_portable_breps_and_other_data(tmp_path, box_brep):
    document = {"geometry": [{"solid": box_brep}, Point(2, 3, 4)]}
    path = tmp_path / "geometry.json"
    compas.json_dump(document, path)

    envelope = json.loads(path.read_text())["geometry"][0]["solid"]
    assert envelope["dtype"] == "compas.geometry/Brep"
    assert envelope["data"]["schema"] == "compas.brep.interchange"

    with brep_json_context(backend="occ"):
        geometry = compas.json_load(path)["geometry"]
    _assert_box(box_brep, geometry[0]["solid"])
    assert geometry[0]["solid"].units == "mm"
    assert geometry[1] == Point(2, 3, 4)


def test_document_units_supply_default_occ_codec_without_mutating_the_brep(box_brep):
    box_brep.units = None
    with brep_json_context(units="mm"):
        dumped = box_brep.to_jsonstring()

    assert json.loads(dumped)["data"]["schema"] == "compas.brep.interchange"
    assert box_brep.units is None
    with brep_json_context(backend="occ"):
        restored = Brep.from_jsonstring(dumped)
        redumped = restored.to_jsonstring()
    assert json.loads(redumped)["data"]["schema"] == "compas.brep.interchange"
    _assert_box(box_brep, restored)
    assert restored.units == "mm"


@pytest.mark.parametrize("units", [None, "cm"])
def test_unknown_or_unsupported_units_use_readable_occ_archive(tmp_path, box_brep, units):
    archive = tmp_path / "occ-v1.json"
    box_brep.units = units
    box_brep.to_json(archive)
    envelope = json.loads(archive.read_text())
    assert envelope["data"]["schema"] == "compas.brep"
    assert envelope["data"]["version"] == 1
    assert envelope["data"]["native"]["backend"] == "occ"
    assert envelope["data"]["units"] == units

    with brep_json_context(backend="occ", units="mm"):
        restored = Brep.from_json(archive)
    _assert_box(box_brep, restored)
    assert restored.units == units


@pytest.mark.parametrize("object_units, document_units", [("mm", None), (None, "mm")])
def test_unsupported_occ_geometry_uses_readable_native_archive(object_units, document_units):
    sphere = Brep(native_brep=OCCBrep.from_sphere(Sphere(2)).native_brep, units=object_units)
    with brep_json_context(units=document_units) if document_units else nullcontext():
        dumped = sphere.to_jsonstring()
    assert sphere.units == object_units
    envelope = json.loads(dumped)
    assert envelope["data"]["schema"] == "compas.brep"
    assert envelope["data"]["units"] == "mm"
    assert envelope["data"]["native"]["backend"] == "occ"

    restored = Brep.from_jsonstring(dumped)
    assert restored.is_valid
    assert restored.units == "mm"
    assert restored.volume == pytest.approx(32 * pi / 3)


def test_invalid_occ_shape_fails_default_shared_dump():
    invalid = Brep(native_brep=TopoDS_Shape(), units="mm")
    with pytest.raises(BrepInvalidError, match="null"):
        invalid.to_jsonstring()


@pytest.mark.parametrize("units", ["mm", "cm"])
def test_invalid_occ_wire_fails_before_default_shared_dump_falls_back(units):
    wire = TopoDS_Wire()
    BRep_Builder().MakeWire(wire)
    invalid = Brep(native_brep=wire, units=units)
    with pytest.raises(BrepInvalidError, match="invalid"):
        invalid.to_jsonstring()


def test_portable_context_preserves_the_older_occ_faces_reader(box_brep):
    # Faces contain COMPAS geometry objects when decoded by the COMPAS reader.
    old_data = {"faces": box_brep.__data__["topology"]["components"][0]["faces"]}
    with brep_json_context(backend="occ", units="mm"):
        old = OCCBrep.from_data(compas.json_loads(compas.json_dumps(old_data)), prefer_native=False, heal=True)

    assert old.is_valid
    assert old.is_solid
    assert old.volume == pytest.approx(6)
