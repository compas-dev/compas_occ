import json

import pytest
from OCC.Core.BRep import BRep_Builder
from OCC.Core.BRepPrimAPI import BRepPrimAPI_MakeCone
from OCC.Core.BRepPrimAPI import BRepPrimAPI_MakeCylinder
from OCC.Core.BRepPrimAPI import BRepPrimAPI_MakeSphere
from OCC.Core.BRepPrimAPI import BRepPrimAPI_MakeTorus
from OCC.Core.TopoDS import TopoDS_Shape
from OCC.Core.TopoDS import TopoDS_Wire
from OCC.Core.gp import gp_Ax2
from OCC.Core.gp import gp_Dir
from OCC.Core.gp import gp_Pnt

import compas
from compas.geometry import Box
from compas.geometry import Brep
from compas.geometry import ConicalSurface
from compas.geometry import CylindricalSurface
from compas.geometry import Point
from compas.geometry import SphericalSurface
from compas.geometry import ToroidalSurface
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

    envelope = json.loads(path.read_text())
    assert envelope["dtype"] == "compas.geometry/Brep"
    assert envelope["data"] == box_brep.__data__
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


def test_unknown_units_require_a_declaration(box_brep):
    box_brep.units = None
    with pytest.raises(ValueError, match="Declare model units"):
        box_brep.to_jsonstring()


def test_unsupported_units_fail_shared_writing(box_brep):
    box_brep.units = "cm"
    with pytest.raises(NotImplementedError, match="millimetres"):
        box_brep.to_jsonstring()


@pytest.mark.parametrize(
    "factory,args,kind,surface_type,faces,edges",
    [
        (BRepPrimAPI_MakeSphere, (2,), "sphere", SphericalSurface, 1, 1),
        (BRepPrimAPI_MakeCylinder, (2, 3), "cylinder", CylindricalSurface, 3, 3),
        (BRepPrimAPI_MakeCone, (2, 0, 3), "cone", ConicalSurface, 2, 2),
        (BRepPrimAPI_MakeTorus, (4, 1), "torus", ToroidalSurface, 1, 2),
    ],
)
def test_analytic_occ_solids_round_trip_standard_json(tmp_path, factory, args, kind, surface_type, faces, edges):
    axes = gp_Ax2(gp_Pnt(1, -2, 0.5), gp_Dir(0.64, -0.48, 0.6), gp_Dir(0.6, 0.8, 0))
    original = Brep(native_brep=factory(axes, *args).Solid(), name=kind, units="mm")
    path = tmp_path / f"{kind}.json"
    original.to_json(path)
    envelope = json.loads(path.read_text())
    assert envelope["data"] == original.__data__
    part = envelope["data"]["components"][0]
    assert len(part["faces"]) == faces
    assert len(part["edges"]) == edges
    (analytic,) = [face["surface"]["data"] for face in part["faces"] if face["surface"]["type"] == kind]
    surface = surface_type.__from_data__(analytic)
    assert surface.frame.point == Point(1, -2, 0.5)

    with brep_json_context(backend="occ"):
        restored = Brep.from_json(path)
    assert restored.is_valid and restored.is_solid
    assert restored.volume == pytest.approx(original.volume)
    assert restored.area == pytest.approx(original.area)
    assert restored.guid == original.guid
    assert restored.name == original.name
    assert restored.units == "mm"


def test_core_reader_rejects_pre_interchange_occ_payload(box_brep):
    legacy = OCCBrep.from_native(box_brep.native_brep).to_data(include_native=True, units="mm")
    payload = json.dumps({"dtype": "compas.geometry/Brep", "data": legacy}, cls=compas.data.DataEncoder)
    with brep_json_context(backend="occ"), pytest.raises(ValueError, match="schema|fields"):
        Brep.from_jsonstring(payload)


def test_invalid_occ_shape_fails_default_shared_dump():
    invalid = Brep(native_brep=TopoDS_Shape(), units="mm")
    with pytest.raises(BrepInvalidError, match="null"):
        invalid.to_jsonstring()


@pytest.mark.parametrize("units", ["mm", "cm"])
def test_invalid_occ_wire_fails_shared_writing(units):
    wire = TopoDS_Wire()
    BRep_Builder().MakeWire(wire)
    invalid = Brep(native_brep=wire, units=units)
    with pytest.raises(BrepInvalidError, match="invalid"):
        invalid.to_jsonstring()
