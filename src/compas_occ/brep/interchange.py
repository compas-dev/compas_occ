"""Translate shared COMPAS BRep JSON directly to and from native OCC topology."""

from itertools import groupby
from math import dist
from typing import TYPE_CHECKING
from typing import Literal
from typing import Union
from typing import cast
from typing import overload

from OCC.Core import Bnd
from OCC.Core import BndLib
from OCC.Core import BRep
from OCC.Core import BRepAdaptor
from OCC.Core import BRepBuilderAPI
from OCC.Core import BRepCheck
from OCC.Core import BRepClass3d
from OCC.Core import BRepTools
from OCC.Core import Geom
from OCC.Core import Geom2d
from OCC.Core import GeomAbs
from OCC.Core import GeomAdaptor
from OCC.Core import TColgp
from OCC.Core import TopAbs
from OCC.Core import TopExp
from OCC.Core import TopoDS
from OCC.Core import TopTools
from OCC.Core import gp

from compas.geometry.brep.errors import BrepInvalidError
from compas_occ.conversions.arrays import array1_from_floats1
from compas_occ.conversions.arrays import array1_from_integers1
from compas_occ.conversions.arrays import array2_from_floats2

if TYPE_CHECKING:
    from compas.geometry import BrepInterchangeData

_TOLERANCE = 1e-7


def _coordinates(native):
    return list(native.Coord())


def _shape_index(shape, kind):
    index = TopTools.TopTools_IndexedMapOfShape()
    TopExp.topexp.MapShapes(shape, kind, index)
    return index


def _shapes(index):
    return (index.FindKey(position) for position in range(1, index.Size() + 1))


def _children(shape):
    iterator = TopoDS.TopoDS_Iterator(shape)
    while iterator.More():
        yield iterator.Value()
        iterator.Next()


def _reversed(shape):
    orientation = shape.Orientation()
    if orientation not in (TopAbs.TopAbs_FORWARD, TopAbs.TopAbs_REVERSED):
        raise NotImplementedError("BRep interchange supports forward and reversed OCC topology.")
    return orientation == TopAbs.TopAbs_REVERSED


def _validate_shape(shape):
    if not BRepCheck.BRepCheck_Analyzer(shape, True, False, True).IsValid():
        raise BrepInvalidError("The OCC boundary representation is invalid.")


def _full_knots(count, knot, multiplicity):
    return [knot(index) for index in range(1, count + 1) for _ in range(multiplicity(index))]


def _split_knots(full_knots):
    groups = [(knot, sum(1 for _ in repeats)) for knot, repeats in groupby(full_knots)]
    return array1_from_floats1([knot for knot, _ in groups]), array1_from_integers1([count for _, count in groups])


def _surface_record(adaptor):
    kind = adaptor.GetType()
    if kind == GeomAbs.GeomAbs_Plane:
        axes = adaptor.Plane().Position()
        return {
            "type": "plane",
            "origin": _coordinates(axes.Location()),
            "xaxis": _coordinates(axes.XDirection()),
            "yaxis": _coordinates(axes.YDirection()),
        }
    if kind != GeomAbs.GeomAbs_BSplineSurface:
        raise NotImplementedError("OCC BRep interchange supports planar and B-spline surfaces.")

    surface = adaptor.BSpline()
    periodic = [surface.IsUPeriodic(), surface.IsVPeriodic()]
    if any(periodic):
        # The pythonocc runtime exposes DownCast on its generated handle wrappers.
        surface = Geom.Geom_BSplineSurface.DownCast(surface.Copy())  # pyright: ignore[reportAttributeAccessIssue]
    if periodic[0]:
        surface.SetUNotPeriodic()
    if periodic[1]:
        surface.SetVNotPeriodic()
    u_indices = range(1, surface.NbUPoles() + 1)
    v_indices = range(1, surface.NbVPoles() + 1)
    return {
        "type": "nurbs",
        "degrees": [surface.UDegree(), surface.VDegree()],
        "knots": [
            _full_knots(surface.NbUKnots(), surface.UKnot, surface.UMultiplicity),
            _full_knots(surface.NbVKnots(), surface.VKnot, surface.VMultiplicity),
        ],
        "points": [[_coordinates(surface.Pole(u, v)) for u in u_indices] for v in v_indices],
        "weights": [[surface.Weight(u, v) for u in u_indices] for v in v_indices],
        "periodic": periodic,
    }


def _curve_record(adaptor, reversed_trim=False):
    start, end = adaptor.FirstParameter(), adaptor.LastParameter()
    kind = adaptor.GetType()
    if kind == GeomAbs.GeomAbs_Line:
        points = [_coordinates(adaptor.Value(parameter)) for parameter in (start, end)]
        if reversed_trim:
            points.reverse()
        return {"type": "line", "points": points}, [0.0, dist(*points)]
    if kind != GeomAbs.GeomAbs_BSplineCurve:
        raise NotImplementedError("OCC BRep interchange supports linear and B-spline curves.")

    curve = adaptor.BSpline()
    if curve.IsPeriodic():
        raise NotImplementedError("Periodic OCC edge and trim curves are unsupported.")
    knots = _full_knots(curve.NbKnots(), curve.Knot, curve.Multiplicity)
    points = [_coordinates(curve.Pole(index)) for index in range(1, curve.NbPoles() + 1)]
    weights = [curve.Weight(index) for index in range(1, curve.NbPoles() + 1)]
    if reversed_trim:
        start, end = curve.ReversedParameter(end), curve.ReversedParameter(start)
        knots = [curve.ReversedParameter(knot) for knot in reversed(knots)]
        points.reverse()
        weights.reverse()
    return {
        "type": "nurbs",
        "degree": curve.Degree(),
        "knots": knots,
        "points": points,
        "weights": weights,
    }, [start, end]


def _edge_record(edge, vertex_index, vertices):
    start = vertex_index.FindIndex(TopExp.topexp.FirstVertex(edge)) - 1
    end = vertex_index.FindIndex(TopExp.topexp.LastVertex(edge)) - 1
    curve, domain = _curve_record(BRepAdaptor.BRepAdaptor_Curve(edge))
    if curve["type"] == "line":
        # Lines use a canonical length interval measured between topological vertices.
        curve["points"] = [list(vertices[start]), list(vertices[end])]
        domain = [0.0, dist(*curve["points"])]
    return {"vertices": [start, end], "curve": curve, "domain": domain}


def _pole_index(edge, vertex_index):
    first, last = TopExp.topexp.FirstVertex(edge), TopExp.topexp.LastVertex(edge)
    if first.IsNull() or not first.IsSame(last) or BRep.BRep_Tool.Curve(edge)[0] is not None:
        raise NotImplementedError("The OCC degenerated edge must have one pole vertex and no 3D curve.")
    return vertex_index.FindIndex(first) - 1


def _uv_bounds(box):
    u_min, v_min, u_max, v_max = box.Get()
    return [[u_min, u_max], [v_min, v_max]]


def _face_record(shape, vertex_index, edge_index, edge_ids, edges):
    face = TopoDS.topods.Face(shape.Oriented(TopAbs.TopAbs_FORWARD))
    surface = _surface_record(BRepAdaptor.BRepAdaptor_Surface(face))
    outer = BRepTools.breptools.OuterWire(face)
    uv_box = Bnd.Bnd_Box2d()
    loops = []
    for child in _children(face):
        wire = TopoDS.topods.Wire(child)
        trims = []
        explorer = BRepTools.BRepTools_WireExplorer(wire, face)
        while explorer.More():
            edge = explorer.Current()
            adaptor = BRepAdaptor.BRepAdaptor_Curve2d(edge, face)
            BndLib.BndLib_Add2dCurve.AddOptimal(adaptor.Curve(), adaptor.FirstParameter(), adaptor.LastParameter(), 0.0, uv_box)
            reversed_trim = _reversed(edge)
            curve, domain = _curve_record(adaptor, reversed_trim)
            if BRep.BRep_Tool.Degenerated(edge):
                topology = {"edge": None, "vertex": _pole_index(edge, vertex_index)}
            else:
                edge_id = edge_ids[edge_index.FindIndex(edge)]
                topology = {"edge": edge_id, "reversed": reversed_trim}
                if curve["type"] == "line" and edges[edge_id]["curve"]["type"] == "line":
                    if abs(domain[1] - edges[edge_id]["domain"][1]) > _TOLERANCE:
                        raise NotImplementedError("The OCC line and trim use different parameter scales.")
                    domain = edges[edge_id]["domain"]
            trims.append({**topology, "curve": curve, "domain": domain})
            explorer.Next()
        if len(trims) != wire.NbChildren():
            raise BrepInvalidError("Could not traverse all OCC edge uses in a face loop.")
        loops.append({"role": "outer" if wire.IsSame(outer) else "inner", "trims": trims})
    return {"surface": surface, "uv_bounds": _uv_bounds(uv_box), "reversed": _reversed(shape), "loops": loops}


def _shell_records(shape, face_index):
    outer = BRepClass3d.brepclass3d.OuterShell(TopoDS.topods.Solid(shape))
    if outer.IsNull():
        raise BrepInvalidError("The OCC solid has no identifiable outer shell.")
    return [
        {
            "role": "outer" if shell.IsSame(outer) else "inner",
            "faces": [face_index.FindIndex(face) - 1 for face in _shapes(_shape_index(shell, TopAbs.TopAbs_FACE))],
        }
        for shell in _children(shape)
    ]


def _component_record(shape):
    vertex_index = _shape_index(shape, TopAbs.TopAbs_VERTEX)
    vertices = [_coordinates(BRep.BRep_Tool.Pnt(TopoDS.topods.Vertex(vertex))) for vertex in _shapes(vertex_index)]
    edge_index = _shape_index(shape, TopAbs.TopAbs_EDGE)
    edge_ids = {}
    edges = []
    for native_index, item in enumerate(_shapes(edge_index), 1):
        edge = TopoDS.topods.Edge(item)
        if not BRep.BRep_Tool.Degenerated(edge):
            edge_ids[native_index] = len(edges)
            edges.append(_edge_record(edge, vertex_index, vertices))
    face_index = _shape_index(shape, TopAbs.TopAbs_FACE)
    faces = [_face_record(face, vertex_index, edge_index, edge_ids, edges) for face in _shapes(face_index)]
    if shape.ShapeType() == TopAbs.TopAbs_FACE:
        return {"kind": "face", "vertices": vertices, "edges": edges, "faces": faces}
    return {"kind": "solid", "vertices": vertices, "edges": edges, "faces": faces, "shells": _shell_records(shape, face_index)}


def write_brep(native: object, *, units: str) -> "BrepInterchangeData":
    """Extract indexed geometry and topology from an OCC face or solid assembly."""
    if not isinstance(native, TopoDS.TopoDS_Shape):
        raise TypeError("OCC BRep interchange requires a native TopoDS_Shape.")
    if native.IsNull():
        raise BrepInvalidError("Cannot export a null OCC boundary representation.")
    _validate_shape(native)
    if units != "mm":
        raise NotImplementedError("The OCC interchange codec currently supports millimetres.")

    kind = native.ShapeType()
    if kind == TopAbs.TopAbs_COMPOUND:
        solids = list(_children(native))
        if len(solids) < 2 or any(shape.ShapeType() != TopAbs.TopAbs_SOLID for shape in solids):
            raise NotImplementedError("OCC interchange compounds require at least two direct solid children.")
        label = "compound"
    elif kind in (TopAbs.TopAbs_FACE, TopAbs.TopAbs_SOLID):
        solids = [native]
        label = "face" if kind == TopAbs.TopAbs_FACE else "solid"
    else:
        raise NotImplementedError("OCC BRep interchange supports faces, solids, and compounds of solids.")

    model_tolerance = max(
        _TOLERANCE,
        *(BRep.BRep_Tool.MaxTolerance(native, cast(TopAbs.TopAbs_ShapeEnum, kind)) for kind in (TopAbs.TopAbs_VERTEX, TopAbs.TopAbs_EDGE, TopAbs.TopAbs_FACE)),
    )
    data = {
        "schema": "compas.brep.interchange",
        "version": 1,
        "kind": label,
        "units": units,
        "tolerances": {"model": model_tolerance, "uv": _TOLERANCE},
        "components": [_component_record(shape) for shape in solids],
    }
    # The Core entry point checks the full record structure on return.
    return cast("BrepInterchangeData", data)


def _make_surface(record):
    if record["type"] == "plane":
        xaxis, yaxis = gp.gp_Vec(*record["xaxis"]), gp.gp_Vec(*record["yaxis"])
        axes = gp.gp_Ax3(gp.gp_Pnt(*record["origin"]), gp.gp_Dir(xaxis.Crossed(yaxis)), gp.gp_Dir(xaxis))
        return Geom.Geom_Plane(axes)

    points = record["points"]
    poles = TColgp.TColgp_Array2OfPnt(1, len(points[0]), 1, len(points))
    for v, row in enumerate(points, 1):
        for u, point in enumerate(row, 1):
            poles.SetValue(u, v, gp.gp_Pnt(*point))
    u_knots, u_mults = _split_knots(record["knots"][0])
    v_knots, v_mults = _split_knots(record["knots"][1])
    u_degree, v_degree = record["degrees"]
    surface = Geom.Geom_BSplineSurface(poles, array2_from_floats2(record["weights"]), u_knots, v_knots, u_mults, v_mults, u_degree, v_degree, False, False)
    if record["periodic"][0]:
        surface.SetUPeriodic()
    if record["periodic"][1]:
        surface.SetVPeriodic()
    if any(record["periodic"]) and _surface_record(GeomAdaptor.GeomAdaptor_Surface(surface)) != record:
        raise BrepInvalidError("OCC could not restore periodicity with the declared poles and knots.")
    return surface


@overload
def _make_curve(record, dimension: Literal[2], *, reversed_trim: bool = False) -> tuple[Geom2d.Geom2d_Curve, list[float]]: ...


@overload
def _make_curve(record, dimension: Literal[3], *, reversed_trim: bool = False) -> tuple[Geom.Geom_Curve, list[float]]: ...


def _make_curve(record, dimension: Literal[2, 3], *, reversed_trim: bool = False) -> tuple[Union[Geom2d.Geom2d_Curve, Geom.Geom_Curve], list[float]]:
    curve, domain = record["curve"], record["domain"]
    if curve["type"] == "line":
        first, last = curve["points"]
        if reversed_trim:
            first, last = last, first
        length = dist(first, last)
        if length <= 0:
            raise BrepInvalidError("A linear OCC curve cannot have coincident endpoints.")
        if domain[0] != 0 or abs(domain[1] - length) > _TOLERANCE:
            raise NotImplementedError("OCC linear curves require length parameter intervals starting at zero.")
        direction = [(end - start) / length for start, end in zip(first, last)]
        if dimension == 2:
            return Geom2d.Geom2d_Line(gp.gp_Pnt2d(*first), gp.gp_Dir2d(*direction)), domain
        return Geom.Geom_Line(gp.gp_Pnt(*first), gp.gp_Dir(*direction)), domain

    points = curve["points"]
    weights = array1_from_floats1(curve["weights"])
    knots, multiplicities = _split_knots(curve["knots"])
    if dimension == 2:
        poles2d = TColgp.TColgp_Array1OfPnt2d(1, len(points))
        for index, point in enumerate(points, 1):
            poles2d.SetValue(index, gp.gp_Pnt2d(*point))
        native = Geom2d.Geom2d_BSplineCurve(poles2d, weights, knots, multiplicities, curve["degree"], False)
    else:
        poles3d = TColgp.TColgp_Array1OfPnt(1, len(points))
        for index, point in enumerate(points, 1):
            poles3d.SetValue(index, gp.gp_Pnt(*point))
        native = Geom.Geom_BSplineCurve(poles3d, weights, knots, multiplicities, curve["degree"], False)
    if reversed_trim:
        domain = [native.ReversedParameter(domain[1]), native.ReversedParameter(domain[0])]
        native.Reverse()
    return native, domain


def _check_lift(surface, pcurve, domain, point_at, tolerance):
    start, end = domain
    for step in range(9):
        parameter = start + (end - start) * (step / 8)
        uv = pcurve.Value(parameter)
        if surface.Value(uv.X(), uv.Y()).Distance(point_at(parameter)) > tolerance:
            raise BrepInvalidError("The OCC UV trim does not lift to its associated edge or pole.")


def _make_singular_edge(builder, face, vertex, pcurve, domain, tolerance):
    edge = TopoDS.TopoDS_Edge()
    builder.MakeEdge(edge)
    builder.Add(edge, vertex.Oriented(TopAbs.TopAbs_FORWARD))
    builder.Add(edge, vertex.Oriented(TopAbs.TopAbs_REVERSED))
    builder.UpdateEdge(edge, pcurve, face, tolerance)
    builder.Range(edge, face, *domain)
    builder.Degenerated(edge, True)
    builder.SameRange(edge, True)
    builder.SameParameter(edge, True)
    return edge


def _make_face(builder, record, vertices, native_edges, native_curves, edges, tolerances):
    model_tolerance = tolerances["model"]
    surface = _make_surface(record["surface"])
    face = TopoDS.TopoDS_Face()
    builder.MakeFace(face, surface, model_tolerance)
    uses = {}
    uv_box = Bnd.Bnd_Box2d()
    declared_outer = None
    for loop in record["loops"]:
        wire = TopoDS.TopoDS_Wire()
        builder.MakeWire(wire)
        for trim in loop["trims"]:
            edge_id = trim["edge"]
            reversed_trim = trim.get("reversed", False)
            pcurve, domain = _make_curve(trim, 2, reversed_trim=reversed_trim)
            BndLib.BndLib_Add2dCurve.AddOptimal(pcurve, domain[0], domain[1], 0.0, uv_box)
            if edge_id is None:
                vertex = vertices[trim["vertex"]]
                point = BRep.BRep_Tool.Pnt(vertex)
                _check_lift(surface, pcurve, domain, lambda _: point, model_tolerance)
                edge = _make_singular_edge(builder, face, vertex, pcurve, domain, model_tolerance)
            else:
                if domain != edges[edge_id]["domain"]:
                    raise NotImplementedError("OCC interchange requires matching effective intervals on each edge and its UV trims.")
                _check_lift(surface, pcurve, domain, native_curves[edge_id].Value, model_tolerance)
                uses.setdefault(edge_id, {})[reversed_trim] = pcurve
                edge = native_edges[edge_id]
            builder.Add(wire, edge.Reversed() if reversed_trim else edge)
        wire.Closed(True)
        builder.Add(face, wire)
        if loop["role"] == "outer":
            declared_outer = wire

    for index, pcurves in uses.items():
        edge = native_edges[index]
        if len(pcurves) == 2:
            # OCC orders a face's two pcurves by forward, then reversed edge use.
            builder.UpdateEdge(edge, pcurves[False], pcurves[True], face, model_tolerance)
        else:
            builder.UpdateEdge(edge, next(iter(pcurves.values())), face, model_tolerance)
        builder.Range(edge, face, *edges[index]["domain"])
    if declared_outer is None or not BRepTools.breptools.OuterWire(face).IsSame(declared_outer):
        raise ValueError("The declared outer loop differs from the native OCC outer wire.")
    for measured, declared in zip(_uv_bounds(uv_box), record["uv_bounds"]):
        if any(abs(actual - expected) > tolerances["uv"] for actual, expected in zip(measured, declared)):
            raise ValueError("Face uv_bounds do not match the trim extents.")
    if record["reversed"]:
        face.Reverse()
    return face


def _make_solid(builder, faces, shell_records):
    solid = TopoDS.TopoDS_Solid()
    builder.MakeSolid(solid)
    declared_outer = None
    for record in shell_records:
        shell = TopoDS.TopoDS_Shell()
        builder.MakeShell(shell)
        for index in record["faces"]:
            builder.Add(shell, faces[index])
        shell.Closed(True)
        builder.Add(solid, shell)
        if record["role"] == "outer":
            declared_outer = shell
    if declared_outer is None or not BRepClass3d.brepclass3d.OuterShell(solid).IsSame(declared_outer):
        raise BrepInvalidError("The declared outer shell differs from the native OCC outer shell.")
    return solid


def _make_component(builder, record, tolerances):
    tolerance = tolerances["model"]
    vertices = []
    for point in record["vertices"]:
        vertex = TopoDS.TopoDS_Vertex()
        builder.MakeVertex(vertex, gp.gp_Pnt(*point), tolerance)
        vertices.append(vertex)
    native_edges, native_curves = [], []
    for edge_record in record["edges"]:
        curve, domain = _make_curve(edge_record, 3)
        start, end = edge_record["vertices"]
        for parameter, vertex in zip(domain, (vertices[start], vertices[end])):
            if curve.Value(parameter).Distance(BRep.BRep_Tool.Pnt(vertex)) > tolerance:
                raise BrepInvalidError("The OCC edge curve does not meet its declared vertex.")
        edge = BRepBuilderAPI.BRepBuilderAPI_MakeEdge(curve, vertices[start], vertices[end], *domain).Edge()
        builder.UpdateEdge(edge, tolerance)
        native_edges.append(edge)
        native_curves.append(curve)
    faces = [_make_face(builder, face, vertices, native_edges, native_curves, record["edges"], tolerances) for face in record["faces"]]
    for edge in native_edges:
        builder.SameRange(edge, True)
        builder.SameParameter(edge, True)
    if record["kind"] == "solid":
        return _make_solid(builder, faces, record["shells"])
    (face,) = faces
    return face


def read_brep(data: "BrepInterchangeData") -> TopoDS.TopoDS_Shape:
    """Reconstruct semantically validated COMPAS BRep JSON without sewing."""
    if data["units"] != "mm":
        raise NotImplementedError("The OCC interchange codec currently supports millimetres.")
    builder = BRep.BRep_Builder()
    try:
        parts = [_make_component(builder, component, data["tolerances"]) for component in data["components"]]
        if data["kind"] == "compound":
            shape = TopoDS.TopoDS_Compound()
            builder.MakeCompound(shape)
            for part in parts:
                builder.Add(shape, part)
        else:
            (shape,) = parts
        _validate_shape(shape)
    except NotImplementedError:
        raise
    except RuntimeError as error:
        raise BrepInvalidError(f"OCC could not reconstruct the boundary representation. {error}") from error
    return shape
