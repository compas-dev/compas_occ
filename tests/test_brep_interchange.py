import json

from OCC.Core import BRep
from OCC.Core import BRepBuilderAPI
from OCC.Core import BRepClass3d
from OCC.Core import BRepGProp
from OCC.Core import BRepPrimAPI
from OCC.Core import GProp
from OCC.Core import TopAbs
from OCC.Core import TopoDS
from OCC.Core import gp
import pytest

from compas.geometry import Brep
from compas.geometry import Arc
from compas.geometry import brep_json_context
from compas.geometry.brep.errors import BrepInvalidError


def _box(minimum, maximum):
    return BRepPrimAPI.BRepPrimAPI_MakeBox(gp.gp_Pnt(*minimum), gp.gp_Pnt(*maximum)).Solid()


def _round_trip(brep):
    data = brep.to_interchange_data(backend="occ", units="mm")
    return data, Brep.from_interchange_data(json.loads(json.dumps(data, allow_nan=False)), backend="occ")


def test_shared_occ_interchange_and_standard_persistence():
    brep = Brep(native_brep=_box((0, 0, 0), (1, 2, 3)), units="mm")

    data, restored = _round_trip(brep)

    assert data["schema"] == "compas.brep.interchange"
    assert data["kind"] == "solid"
    assert len(data["components"][0]["edges"]) == 12
    assert type(restored) is Brep
    assert restored.is_valid
    assert restored.area == pytest.approx(22)
    assert restored.volume == pytest.approx(6)
    assert brep.__data__ == data
    with brep_json_context(backend="occ"):
        assert Brep.from_jsonstring(brep.to_jsonstring()).volume == pytest.approx(6)


def test_compound_preserves_distinct_solids_and_the_inner_shell():
    outer = _box((0, 0, 0), (8, 7, 6))
    cavity = _box((1, 1, 1), (4, 4, 3))
    disjoint = _box((10, 0, 0), (15, 4, 3))
    builder = BRep.BRep_Builder()
    nested = TopoDS.TopoDS_Solid()
    builder.MakeSolid(nested)
    builder.Add(nested, BRepClass3d.brepclass3d.OuterShell(outer))
    builder.Add(nested, BRepClass3d.brepclass3d.OuterShell(cavity).Reversed())
    assembly = TopoDS.TopoDS_Compound()
    builder.MakeCompound(assembly)
    builder.Add(assembly, nested)
    builder.Add(assembly, disjoint)

    data, restored = _round_trip(Brep(native_brep=assembly))

    assert data["kind"] == "compound"
    assert [len(part["shells"]) for part in data["components"]] == [2, 1]
    assert [shell["role"] for shell in data["components"][0]["shells"]] == ["outer", "inner"]
    assert restored.is_compound
    iterator = TopoDS.TopoDS_Iterator(restored.native_brep)
    first = iterator.Value()
    iterator.Next()
    second = iterator.Value()
    iterator.Next()
    assert not iterator.More()
    for solid, expected_volume in ((first, 318), (second, 60)):
        properties = GProp.GProp_GProps()
        BRepGProp.brepgprop.VolumeProperties(solid, properties, True)
        assert properties.Mass() == pytest.approx(expected_volume)
        classifier = BRepClass3d.BRepClass3d_SolidClassifier(solid)
        for void in ((2, 2, 2), (9, 2, 2)):
            classifier.Perform(gp.gp_Pnt(*void), 1e-7)
            assert classifier.State() == TopAbs.TopAbs_OUT


def test_occ_rejects_contradictory_uv_bounds_and_invalid_native_shapes():
    brep = Brep(native_brep=_box((0, 0, 0), (1, 2, 3)))
    data = brep.to_interchange_data(backend="occ", units="mm")
    data["components"][0]["faces"][0]["uv_bounds"] = [[100, 101], [102, 103]]
    with pytest.raises(ValueError, match="uv_bounds"):
        Brep.from_interchange_data(data, backend="occ")

    with pytest.raises(BrepInvalidError, match="null"):
        Brep(native_brep=TopoDS.TopoDS_Shape()).to_interchange_data(backend="occ", units="mm")


def test_occ_identifies_unsupported_topology_and_invalid_native_type():
    shell = BRepPrimAPI.BRepPrimAPI_MakeSphere(2).Shell()
    with pytest.raises(NotImplementedError, match="supports faces, solids"):
        Brep(native_brep=shell).to_interchange_data(backend="occ", units="mm")

    with pytest.raises(TypeError, match="TopoDS_Shape"):
        Brep(native_brep=object()).to_interchange_data(backend="occ", units="mm")


def test_trimmed_sphere_round_trip_retains_circular_arcs():
    brep = Brep(native_brep=BRepPrimAPI.BRepPrimAPI_MakeSphere(2, -1.3, 0.9, 1.83).Solid())
    data, restored = _round_trip(brep)
    arcs = [edge for edge in data["components"][0]["edges"] if edge["curve"]["type"] == "arc"]
    assert len(arcs) == 4
    for edge in arcs:
        arc = Arc.__from_data__(edge["curve"]["data"])
        assert arc.angle == pytest.approx(edge["domain"][1] - edge["domain"][0])
    assert restored.is_valid
    assert restored.volume == pytest.approx(brep.volume)


def test_occ_rejects_noncanonical_linear_parameter_intervals():
    brep = Brep(native_brep=_box((0, 0, 0), (1, 2, 3)))
    data = brep.to_interchange_data(backend="occ", units="mm")
    part = data["components"][0]
    for edge in part["edges"]:
        edge["domain"] = [value + 10 for value in edge["domain"]]
    for face in part["faces"]:
        for loop in face["loops"]:
            for trim in loop["trims"]:
                trim["domain"] = [value + 10 for value in trim["domain"]]

    with pytest.raises(NotImplementedError, match="starting at zero"):
        Brep.from_interchange_data(data, backend="occ")


def test_occ_rejects_contradictory_face_loop_roles():
    def wire(points):
        polygon = BRepBuilderAPI.BRepBuilderAPI_MakePolygon()
        for x, y in points:
            polygon.Add(gp.gp_Pnt(x, y, 0.0))
        polygon.Close()
        return polygon.Wire()

    outer = wire([(1, 2), (8, 2), (8, 7), (1, 7)])
    hole = wire([(2, 3), (2, 5), (4, 5), (4, 3)])
    face = BRepBuilderAPI.BRepBuilderAPI_MakeFace(gp.gp_Pln(gp.gp_Ax3()), outer, True)
    face.Add(hole)
    brep = Brep(native_brep=face.Face())
    data = brep.to_interchange_data(backend="occ", units="mm")
    loops = data["components"][0]["faces"][0]["loops"]
    loops[0]["role"], loops[1]["role"] = loops[1]["role"], loops[0]["role"]

    with pytest.raises(ValueError, match="declared outer loop"):
        Brep.from_interchange_data(data, backend="occ")
