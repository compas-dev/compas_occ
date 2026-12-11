"""Translate shared COMPAS BRep JSON directly to and from native OCC topology."""

from itertools import groupby
from math import atan2
from math import cos
from math import dist
from math import hypot
from math import pi
from math import sin
from typing import TYPE_CHECKING
from typing import cast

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

from compas.geometry import Arc
from compas.geometry import Circle
from compas.geometry import ConicalSurface
from compas.geometry import CylindricalSurface
from compas.geometry import Frame
from compas.geometry import Line
from compas.geometry import PlanarSurface
from compas.geometry import SphericalSurface
from compas.geometry import ToroidalSurface
from compas.geometry.brep.errors import BrepInvalidError
from compas_occ.conversions.arrays import array1_from_floats1
from compas_occ.conversions.arrays import array1_from_integers1
from compas_occ.conversions.arrays import array2_from_floats2
from compas_occ.conversions.geometry import frame_to_occ_ax2
from compas_occ.conversions.geometry import frame_to_occ_ax3

from ._element_attributes import _attach_element_attributes
from ._element_attributes import _ElementAttributes
from ._element_attributes import _get_element_attributes

if TYPE_CHECKING:
    from compas.geometry import BrepInterchangeData

_TOLERANCE = 1e-7
_PERIOD = 2 * pi
_IDENTITY_UV = ((1.0, 0.0), (1.0, 0.0))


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


def _parametric_knots(count, knot, multiplicity):
    indices = range(1, count + 1)
    return [knot(index) for index in indices], [multiplicity(index) for index in indices]


def _frame(axes, *, flip_y=False, offset=0.0):
    xaxis = _coordinates(axes.XDirection())
    yaxis = _coordinates(axes.YDirection())
    if flip_y:
        yaxis = [-value for value in yaxis]
    point = axes.Location().Translated(gp.gp_Vec(axes.Direction()).Multiplied(offset))
    return Frame(_coordinates(point), xaxis, yaxis)


def _uv_point(point, chart):
    return [scale * coordinate + shift for coordinate, (scale, shift) in zip(point, chart)]


def _uv_reflected(chart):
    return chart[0][0] * chart[1][0] < 0


def _inverse_chart(chart):
    return tuple((1 / scale, -shift / scale) for scale, shift in chart)


def _surface_record(adaptor):
    kind = adaptor.GetType()
    if kind == GeomAbs.GeomAbs_Plane:
        plane = PlanarSurface(1, 1, frame=_frame(adaptor.Plane().Position()))
        return {"type": "plane", "data": plane.__data__}, _IDENTITY_UV
    if kind == GeomAbs.GeomAbs_Sphere:
        native = adaptor.Sphere()
        sphere = SphericalSurface(native.Radius(), frame=_frame(native.Position()))
        axis_sign = 1 if native.Position().Direct() else -1
        return {"type": "sphere", "data": sphere.__data__}, ((1 / _PERIOD, 0.0), (-axis_sign / pi, 0.5))
    if kind == GeomAbs.GeomAbs_Cylinder:
        native = adaptor.Cylinder()
        cylinder = CylindricalSurface(native.Radius(), frame=_frame(native.Position()))
        axis_sign = 1 if native.Position().Direct() else -1
        return {"type": "cylinder", "data": cylinder.__data__}, ((1 / _PERIOD, 0.0), (axis_sign, 0.0))
    if kind == GeomAbs.GeomAbs_Cone:
        native = adaptor.Cone()
        angle = native.SemiAngle()
        base = adaptor.FirstVParameter() if angle < 0 else adaptor.LastVParameter()
        radius = native.RefRadius() + base * sin(angle)
        slant = abs(radius / sin(angle))
        v_scale = (1 if angle < 0 else -1) / slant
        flip_y = (angle > 0) == native.Position().Direct()
        frame = _frame(native.Position(), flip_y=flip_y, offset=base * cos(angle))
        cone = ConicalSurface(radius, slant * cos(angle), frame=frame)
        return {"type": "cone", "data": cone.__data__}, (((-1 if flip_y else 1) / _PERIOD, 0.0), (v_scale, -base * v_scale))
    if kind == GeomAbs.GeomAbs_Torus:
        native = adaptor.Torus()
        torus = ToroidalSurface(native.MajorRadius(), native.MinorRadius(), frame=_frame(native.Position()))
        axis_sign = 1 if native.Position().Direct() else -1
        return {"type": "torus", "data": torus.__data__}, ((1 / _PERIOD, 0.0), (axis_sign / _PERIOD, 0.0))
    if kind != GeomAbs.GeomAbs_BSplineSurface:
        raise NotImplementedError("The OCC support surface has no exact COMPAS interchange representation.")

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
    knots_u, mults_u = _parametric_knots(surface.NbUKnots(), surface.UKnot, surface.UMultiplicity)
    knots_v, mults_v = _parametric_knots(surface.NbVKnots(), surface.VKnot, surface.VMultiplicity)
    return {
        "type": "nurbs",
        "data": {
            "degree_u": surface.UDegree(),
            "degree_v": surface.VDegree(),
            "knots_u": knots_u,
            "knots_v": knots_v,
            "mults_u": mults_u,
            "mults_v": mults_v,
            "control_points": [[_coordinates(surface.Pole(u, v)) for u in u_indices] for v in v_indices],
            "weights": [[surface.Weight(u, v) for u in u_indices] for v in v_indices],
            "is_periodic_u": periodic[0],
            "is_periodic_v": periodic[1],
        },
    }, _IDENTITY_UV


def _circle_record(adaptor, reversed_curve, chart):
    native = adaptor.Circle()
    start, end = adaptor.FirstParameter(), adaptor.LastParameter()
    angle = end if reversed_curve else start
    xaxis = _coordinates(native.XAxis().Direction())
    yaxis = _coordinates(native.YAxis().Direction())
    tangent = [-x * sin(angle) + y * cos(angle) for x, y in zip(xaxis, yaxis)]
    radial = [x * cos(angle) + y * sin(angle) for x, y in zip(xaxis, yaxis)]
    if reversed_curve:
        tangent = [-value for value in tangent]
    center = _coordinates(native.Location())
    if len(center) == 2:
        # Circular pcurves require a uniform scaling to remain circular.
        scales = [scale for scale, _ in chart]
        if abs(abs(scales[0]) - abs(scales[1])) > _TOLERANCE:
            raise NotImplementedError("A circular pcurve cannot be converted to a nonuniform UV chart.")
        center = [*_uv_point(center, chart), 0.0]
        radial = [*(value * scale for value, scale in zip(radial, scales)), 0.0]
        tangent = [*(value * scale for value, scale in zip(tangent, scales)), 0.0]
        radius = native.Radius() * abs(scales[0])
    else:
        radius = native.Radius()
    frame = Frame(center, radial, tangent)
    sweep = end - start
    if abs(sweep - _PERIOD) < _TOLERANCE:
        return {"type": "circle", "data": Circle(radius, frame=frame).__data__}, [0.0, _PERIOD]
    return {"type": "arc", "data": Arc(radius, 0.0, sweep, frame=frame).__data__}, [0.0, sweep]


def _curve_record(adaptor, *, chart=None, reversed_trim=False):
    start, end = adaptor.FirstParameter(), adaptor.LastParameter()
    kind = adaptor.GetType()
    if kind == GeomAbs.GeomAbs_Line:
        points = [_coordinates(adaptor.Value(parameter)) for parameter in (start, end)]
        if reversed_trim:
            points.reverse()
        if chart is not None:
            points = [_uv_point(point, chart) for point in points]
            return {"type": "line", "points": points}, [0.0, dist(*points)]
        first, last = points
        return {"type": "line", "data": Line(first, last).__data__}, [0.0, dist(first, last)]
    if kind == GeomAbs.GeomAbs_Circle:
        return _circle_record(adaptor, reversed_trim, chart)
    if kind != GeomAbs.GeomAbs_BSplineCurve:
        raise NotImplementedError("The OCC boundary curve has no exact COMPAS interchange representation.")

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
    if chart is not None:
        return {
            "type": "nurbs",
            "degree": curve.Degree(),
            "points": [_uv_point(point, chart) for point in points],
            "weights": weights,
            "knots": knots,
        }, [start, end]
    distinct = [(knot, sum(1 for _ in group)) for knot, group in groupby(knots)]
    return {
        "type": "nurbs",
        "data": {
            "degree": curve.Degree(),
            "points": points,
            "weights": weights,
            "knots": [knot for knot, _ in distinct],
            "multiplicities": [mult for _, mult in distinct],
            "is_periodic": False,
        },
    }, [start, end]


def _edge_record(edge, vertex_index, vertices):
    start = vertex_index.FindIndex(TopExp.topexp.FirstVertex(edge)) - 1
    end = vertex_index.FindIndex(TopExp.topexp.LastVertex(edge)) - 1
    curve, domain = _curve_record(BRepAdaptor.BRepAdaptor_Curve(edge))
    if curve["type"] == "line":
        # Lines use a canonical length interval measured between topological vertices.
        curve["data"] = Line(vertices[start], vertices[end]).__data__
        domain = [0.0, dist(vertices[start], vertices[end])]
    return {"vertices": [start, end], "curve": curve, "domain": domain}


def _pole_index(edge, vertex_index):
    first, last = TopExp.topexp.FirstVertex(edge), TopExp.topexp.LastVertex(edge)
    if first.IsNull() or not first.IsSame(last) or BRep.BRep_Tool.Curve(edge)[0] is not None:
        raise NotImplementedError("The OCC degenerated edge must have one pole vertex and no 3D curve.")
    return vertex_index.FindIndex(first) - 1


def _uv_bounds(box, chart):
    u_min, v_min, u_max, v_max = box.Get()
    return [sorted((lo * scale + shift, hi * scale + shift)) for (lo, hi), (scale, shift) in zip(((u_min, u_max), (v_min, v_max)), chart)]


def _face_record(shape, vertex_index, edge_index, edge_ids):
    face = TopoDS.topods.Face(shape.Oriented(TopAbs.TopAbs_FORWARD))
    surface, chart = _surface_record(BRepAdaptor.BRepAdaptor_Surface(face))
    reflected = _uv_reflected(chart)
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
            reversed_trim = _reversed(edge) != reflected
            curve, domain = _curve_record(adaptor, chart=chart, reversed_trim=reversed_trim)
            if BRep.BRep_Tool.Degenerated(edge):
                topology = {"edge": None, "vertex": _pole_index(edge, vertex_index)}
            else:
                edge_id = edge_ids[edge_index.FindIndex(edge)]
                topology = {"edge": edge_id, "reversed": reversed_trim}
            trims.append({**topology, "curve": curve, "domain": domain})
            explorer.Next()
        if len(trims) != wire.NbChildren():
            raise BrepInvalidError("Could not traverse all OCC edge uses in a face loop.")
        if reflected:
            trims.reverse()
        loops.append({"role": "outer" if wire.IsSame(outer) else "inner", "trims": trims})
    return {"surface": surface, "uv_bounds": _uv_bounds(uv_box, chart), "reversed": _reversed(shape) != reflected, "loops": loops}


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


def _component_record(shape, attributes):
    vertex_index = _shape_index(shape, TopAbs.TopAbs_VERTEX)
    native_vertices = list(_shapes(vertex_index))
    vertices = [_coordinates(BRep.BRep_Tool.Pnt(TopoDS.topods.Vertex(vertex))) for vertex in native_vertices]
    edge_index = _shape_index(shape, TopAbs.TopAbs_EDGE)
    edge_ids = {}
    edges, native_edges = [], []
    for native_index, item in enumerate(_shapes(edge_index), 1):
        edge = TopoDS.topods.Edge(item)
        if BRep.BRep_Tool.Degenerated(edge):
            if attributes is not None and attributes.has_attributes(edge):
                raise NotImplementedError("OCC degenerate pole edge attributes have no matching interchange edge.")
            continue
        edge_ids[native_index] = len(edges)
        edges.append(_edge_record(edge, vertex_index, vertices))
        native_edges.append(edge)
    face_index = _shape_index(shape, TopAbs.TopAbs_FACE)
    native_faces = list(_shapes(face_index))
    faces = [_face_record(face, vertex_index, edge_index, edge_ids) for face in native_faces]
    face_only = shape.ShapeType() == TopAbs.TopAbs_FACE
    record = {"kind": "face" if face_only else "solid", "vertices": vertices, "edges": edges, "faces": faces}
    if not face_only:
        record["shells"] = _shell_records(shape, face_index)
    if attributes is not None:
        tables = {}
        for domain, elements in (("vertices", native_vertices), ("edges", native_edges), ("faces", native_faces)):
            records = attributes.export(elements)
            if records:
                tables[domain] = records
        if tables:
            record["element_data"] = tables
    return record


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
    attributes = _get_element_attributes(native)
    data = {
        "schema": "compas.brep.interchange",
        "version": 1,
        "kind": label,
        "units": units,
        "tolerances": {"model": model_tolerance, "uv": _TOLERANCE},
        "components": [_component_record(shape, attributes) for shape in solids],
    }
    # The Core entry point checks the full record structure on return.
    return cast("BrepInterchangeData", data)


def _make_surface(record):
    kind = record["type"]
    data = record["data"]
    if kind != "nurbs":
        axes = frame_to_occ_ax3(Frame.__from_data__(data["frame"]))
        if kind == "plane":
            return Geom.Geom_Plane(axes), _IDENTITY_UV
        if kind == "sphere":
            return Geom.Geom_SphericalSurface(axes, data["radius"]), ((1 / _PERIOD, 0.0), (-1 / pi, 0.5))
        if kind == "cylinder":
            return Geom.Geom_CylindricalSurface(axes, data["radius"]), ((1 / _PERIOD, 0.0), (1.0, 0.0))
        if kind == "cone":
            radius, height = data["radius"], data["height"]
            angle = -atan2(radius, height)
            return Geom.Geom_ConicalSurface(axes, angle, radius), ((1 / _PERIOD, 0.0), (1 / hypot(radius, height), 0.0))
        if kind == "torus":
            return Geom.Geom_ToroidalSurface(axes, data["radius_axis"], data["radius_pipe"]), ((1 / _PERIOD, 0.0), (1 / _PERIOD, 0.0))
        raise NotImplementedError("The declared COMPAS surface is unsupported by OCC BRep interchange.")

    points = data["control_points"]
    poles = TColgp.TColgp_Array2OfPnt(1, len(points[0]), 1, len(points))
    for v, row in enumerate(points, 1):
        for u, point in enumerate(row, 1):
            poles.SetValue(u, v, gp.gp_Pnt(*point))
    u_knots, v_knots = array1_from_floats1(data["knots_u"]), array1_from_floats1(data["knots_v"])
    u_mults, v_mults = array1_from_integers1(data["mults_u"]), array1_from_integers1(data["mults_v"])
    surface = Geom.Geom_BSplineSurface(poles, array2_from_floats2(data["weights"]), u_knots, v_knots, u_mults, v_mults, data["degree_u"], data["degree_v"], False, False)
    if data["is_periodic_u"]:
        surface.SetUPeriodic()
    if data["is_periodic_v"]:
        surface.SetVPeriodic()
    if (data["is_periodic_u"] or data["is_periodic_v"]) and _surface_record(GeomAdaptor.GeomAdaptor_Surface(surface))[0] != record:
        raise BrepInvalidError("OCC could not restore periodicity with the declared poles and knots.")
    return surface, _IDENTITY_UV


def _make_curve3d(record) -> tuple[Geom.Geom_Curve, list[float]]:
    curve, domain = record["curve"], record["domain"]
    data = curve["data"]
    if curve["type"] == "line":
        first, last = data["start"], data["end"]
        length = dist(first, last)
        if abs(domain[0]) > _TOLERANCE or abs(domain[1] - length) > _TOLERANCE:
            raise NotImplementedError("OCC linear edges require length parameter intervals starting at zero.")
        direction = [end - start for start, end in zip(first, last)]
        return Geom.Geom_Line(gp.gp_Pnt(*first), gp.gp_Dir(*direction)), domain
    if curve["type"] in ("arc", "circle"):
        axes = frame_to_occ_ax2(Frame.__from_data__(data["frame"]))
        return Geom.Geom_Circle(axes, data["radius"]), domain
    if data["is_periodic"]:
        raise NotImplementedError("Periodic OCC B-spline edges are unsupported.")
    points = data["points"]
    poles = TColgp.TColgp_Array1OfPnt(1, len(points))
    for index, point in enumerate(points, 1):
        poles.SetValue(index, gp.gp_Pnt(*point))
    native = Geom.Geom_BSplineCurve(
        poles,
        array1_from_floats1(data["weights"]),
        array1_from_floats1(data["knots"]),
        array1_from_integers1(data["multiplicities"]),
        data["degree"],
        False,
    )
    return native, domain


def _make_circle2d(data, source, target, chart, reversed_curve):
    if abs((source[1] - source[0]) - (target[1] - target[0])) > _TOLERANCE:
        raise NotImplementedError("An OCC circular pcurve requires a radian interval.")
    scales = [scale for scale, _ in chart]
    if abs(abs(scales[0]) - abs(scales[1])) > _TOLERANCE:
        raise NotImplementedError("A circular pcurve cannot be converted from a nonuniform UV chart.")
    frame = data["frame"]
    sign = -1 if reversed_curve else 1
    angle = source[1] + target[0] if reversed_curve else source[0] - target[0]
    radial, tangent = [], []
    for x, y, scale in zip(frame["xaxis"], frame["yaxis"], scales):
        radial.append((x * cos(angle) + y * sin(angle)) * scale)
        tangent.append((-x * sin(angle) + y * cos(angle)) * scale * sign)
    center = _uv_point(frame["point"][:2], chart)
    axes = gp.gp_Ax22d(gp.gp_Pnt2d(*center), gp.gp_Dir2d(*radial), gp.gp_Dir2d(*tangent))
    return Geom2d.Geom2d_Circle(gp.gp_Circ2d(axes, data["radius"] * abs(scales[0])))


def _make_curve2d(record, chart, domain, *, reversed_curve: bool) -> Geom2d.Geom2d_Curve:
    curve, source = record["curve"], record["domain"]
    if curve["type"] in ("arc", "circle"):
        return _make_circle2d(curve["data"], source, domain, chart, reversed_curve)
    points = [_uv_point(point, chart) for point in curve["points"]]
    if curve["type"] == "line":
        if reversed_curve:
            points.reverse()
        first, last = points
        length = dist(first, last)
        if abs(domain[1] - domain[0] - length) <= _TOLERANCE:
            direction = gp.gp_Dir2d(*(end - start for start, end in zip(first, last)))
            origin = gp.gp_Pnt2d(*first).Translated(gp.gp_Vec2d(direction).Multiplied(-domain[0]))
            return Geom2d.Geom2d_Line(origin, direction)
        # An exact degree-one spline supplies a different parameter speed.
        degree, knots, weights = 1, [domain[0]] * 2 + [domain[1]] * 2, [1.0, 1.0]
    else:
        degree, knots, weights = curve["degree"], curve["knots"], curve["weights"]
        if reversed_curve:
            points.reverse()
            weights = list(reversed(weights))
            knots = [source[0] + source[1] - knot for knot in reversed(knots)]
        scale = (domain[1] - domain[0]) / (source[1] - source[0])
        knots = [domain[0] + (knot - source[0]) * scale for knot in knots]
    poles = TColgp.TColgp_Array1OfPnt2d(1, len(points))
    for index, point in enumerate(points, 1):
        poles.SetValue(index, gp.gp_Pnt2d(*point))
    native_knots, multiplicities = _split_knots(knots)
    return Geom2d.Geom2d_BSplineCurve(poles, array1_from_floats1(weights), native_knots, multiplicities, degree, False)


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
    surface, chart = _make_surface(record["surface"])
    reflected = _uv_reflected(chart)
    wire_to_native = _inverse_chart(chart)
    face = TopoDS.TopoDS_Face()
    builder.MakeFace(face, surface, model_tolerance)
    uses = {}
    uv_box = Bnd.Bnd_Box2d()
    declared_outer = None
    for loop in record["loops"]:
        wire = TopoDS.TopoDS_Wire()
        builder.MakeWire(wire)
        for trim in reversed(loop["trims"]) if reflected else loop["trims"]:
            edge_id = trim["edge"]
            domain = trim["domain"] if edge_id is None else edges[edge_id]["domain"]
            reversed_trim = reflected if edge_id is None else trim["reversed"]
            pcurve = _make_curve2d(trim, wire_to_native, domain, reversed_curve=reversed_trim)
            BndLib.BndLib_Add2dCurve.AddOptimal(pcurve, domain[0], domain[1], 0.0, uv_box)
            if edge_id is None:
                vertex = vertices[trim["vertex"]]
                point = BRep.BRep_Tool.Pnt(vertex)
                _check_lift(surface, pcurve, domain, lambda _: point, model_tolerance)
                edge = _make_singular_edge(builder, face, vertex, pcurve, domain, model_tolerance)
            else:
                _check_lift(surface, pcurve, domain, native_curves[edge_id].Value, model_tolerance)
                uses.setdefault(edge_id, {})[reversed_trim != reflected] = pcurve
                edge = native_edges[edge_id]
            builder.Add(wire, edge.Reversed() if reversed_trim != reflected else edge)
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
    for measured, declared in zip(_uv_bounds(uv_box, chart), record["uv_bounds"]):
        if any(abs(actual - expected) > tolerances["uv"] for actual, expected in zip(measured, declared)):
            raise ValueError("Face uv_bounds do not match the trim extents.")
    if record["reversed"] != reflected:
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


def _make_component(builder, record, tolerances, attributes):
    tolerance = tolerances["model"]
    vertices = []
    for point in record["vertices"]:
        vertex = TopoDS.TopoDS_Vertex()
        builder.MakeVertex(vertex, gp.gp_Pnt(*point), tolerance)
        vertices.append(vertex)
    native_edges, native_curves = [], []
    for edge_record in record["edges"]:
        curve, domain = _make_curve3d(edge_record)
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
    if attributes is not None:
        tables = record.get("element_data", {})
        for domain, elements in (("vertices", vertices), ("edges", native_edges), ("faces", faces)):
            attributes.restore(elements, tables.get(domain, ()))
    if record["kind"] == "solid":
        return _make_solid(builder, faces, record["shells"])
    (face,) = faces
    return face


def read_brep(data: "BrepInterchangeData") -> TopoDS.TopoDS_Shape:
    """Reconstruct semantically validated COMPAS BRep JSON without sewing."""
    if data["units"] != "mm":
        raise NotImplementedError("The OCC interchange codec currently supports millimetres.")
    builder = BRep.BRep_Builder()
    attributes = _ElementAttributes() if any(record.get("element_data") for record in data["components"]) else None
    try:
        parts = [_make_component(builder, component, data["tolerances"], attributes) for component in data["components"]]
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
    if attributes is not None:
        _attach_element_attributes(shape, attributes)
    return shape
