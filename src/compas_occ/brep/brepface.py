from collections.abc import Sequence
from typing import Literal
from typing import Optional
from typing import cast

from OCC.Core import BRepAdaptor
from OCC.Core import BRepAlgo
from OCC.Core import BRepBuilderAPI
from OCC.Core import BRepGProp
from OCC.Core import BRepTools
from OCC.Core import GeomAbs
from OCC.Core import GeomConvert
from OCC.Core import GProp
from OCC.Core import ShapeFix
from OCC.Core import TopAbs
from OCC.Core import TopoDS
from OCC.Core import gp

import compas.geometry
import compas_occ.conversions
from compas.geometry import Brep
from compas.geometry import BrepEdge
from compas.geometry import BrepFace
from compas.geometry import BrepLoop
from compas.geometry import BrepVertex
from compas.geometry import Cone
from compas.geometry import Cylinder
from compas.geometry import Frame
from compas.geometry import NurbsSurface
from compas.geometry import Plane
from compas.geometry import Polygon
from compas.geometry import Sphere
from compas.geometry import SurfaceType
from compas.geometry import Torus
from compas_occ.conversions import cone_to_occ
from compas_occ.conversions import cylinder_to_compas
from compas_occ.conversions import cylinder_to_occ
from compas_occ.conversions import plane_to_compas
from compas_occ.conversions import plane_to_occ
from compas_occ.conversions import point_to_compas
from compas_occ.conversions import sphere_to_compas
from compas_occ.conversions import sphere_to_occ
from compas_occ.conversions import torus_to_occ
from compas_occ.geometry import OCCNurbsSurface
from compas_occ.geometry import OCCSurface
from compas_occ.occ import occ_shape_find_edges
from compas_occ.occ import occ_shape_find_loops
from compas_occ.occ import occ_shape_find_vertices

from ._element_attributes import _ElementAttributes
from .brepedge import CurveType
from .brepedge import OCCBrepEdge
from .breploop import OCCBrepLoop
from .brepvertex import OCCBrepVertex


class OCCBrepFace(BrepFace):
    """
    Class representing a face in the BRep of a geometric shape.

    Parameters
    ----------
    occ_face
        An OCC BRep face.

    Attributes
    ----------
    vertices
        List of BRep vertices.
    edges
        List of BRep edges.
    loops
        List of BRep loops.
    surface
        Surface geometry from the adaptor.

    """

    _occ_face: TopoDS.TopoDS_Face

    @property
    def __data__(self) -> dict:
        loops = []
        for loop in self.loops:
            loop = cast(OCCBrepLoop, loop)
            edges = []
            for edge in loop.edges:
                edge = cast(OCCBrepEdge, edge)
                edgedata = {
                    "type": edge.type,
                    "curve": edge.curve,
                    "domain": edge.domain,
                    "start": edge.first_vertex.point,
                    "end": edge.last_vertex.point,
                    "orientation": edge.orientation,
                    "dimension": 3,
                }
                if edge.type == CurveType.CURVE2D:
                    adaptor2 = BRepAdaptor.BRepAdaptor_Curve2d(edge.occ_edge, self.occ_face)
                    type2 = adaptor2.GetType()

                    if type2 == GeomAbs.GeomAbs_CurveType.GeomAbs_Line:
                        ctype = CurveType.LINE
                        curve = compas_occ.conversions.line2d_to_compas(adaptor2.Line())

                    elif type2 == GeomAbs.GeomAbs_CurveType.GeomAbs_Circle:
                        ctype = CurveType.CIRCLE
                        curve = compas_occ.conversions.circle2d_to_compas(adaptor2.Circle())

                    elif type2 == GeomAbs.GeomAbs_CurveType.GeomAbs_Ellipse:
                        ctype = CurveType.ELLIPSE
                        curve = compas_occ.conversions.ellipse2d_to_compas(adaptor2.Ellipse())

                    elif type2 == GeomAbs.GeomAbs_CurveType.GeomAbs_Hyperbola:
                        ctype = CurveType.HYPERBOLA
                        curve = compas_occ.conversions.hyperbola2d_to_compas(adaptor2.Hyperbola())

                    elif type2 == GeomAbs.GeomAbs_CurveType.GeomAbs_Parabola:
                        ctype = CurveType.PARABOLA
                        curve = compas_occ.conversions.parabola2d_to_compas(adaptor2.Parabola())

                    else:
                        raise NotImplementedError

                    edgedata["type"] = ctype
                    edgedata["curve"] = curve
                    edgedata["domain"] = [adaptor2.FirstParameter(), adaptor2.LastParameter()]
                    edgedata["dimension"] = 2

                edges.append(edgedata)
            loops.append(edges)

        data = {
            "type": self.type,
            "surface": self.surface,
            "domain_u": self.domain_u,
            "domain_v": self.domain_v,
            "frame": Frame.worldXY(),
            "loops": loops,
            "orientation": self.orientation,
        }
        return data

    @classmethod
    def __from_data__(cls, data: dict) -> "OCCBrepFace":
        """Construct an object of this type from the provided data.

        Parameters
        ----------
        data
            The data dictionary.

        Returns
        -------
        OCCBrepFace
            An instance of this object type if the data contained in the dict has the correct schema.

        """
        raise NotImplementedError

    def __init__(self, occ_face: TopoDS.TopoDS_Face, *, _attributes: Optional[_ElementAttributes] = None) -> None:
        super().__init__()
        self.precision = 1e-6
        self._surface = None
        self._nurbssurface = None
        self._occ_adaptor = None
        self._occ_face = occ_face
        self._attributes_owner = _attributes
        if _attributes is not None:
            _attributes.bind(self, occ_face)

    def __eq__(self, other: object) -> bool:
        return self.is_equal(other)

    def is_same(self, other: object) -> bool:
        """Check if this face is the same as another face.

        Two faces are the same if they have the same location.

        Parameters
        ----------
        other
            The other face.

        Returns
        -------
        bool
            ``True`` if the faces are the same, ``False`` otherwise.

        """
        if not isinstance(other, OCCBrepFace):
            return False
        return self.occ_face.IsSame(other.occ_face)

    def is_equal(self, other: object) -> bool:
        """Check if this face is equal to another face.

        Two faces are equal if they have the same location and orientation.

        Parameters
        ----------
        other
            The other face.

        Returns
        -------
        bool
            ``True`` if the faces are equal, ``False`` otherwise.

        """
        if not isinstance(other, OCCBrepFace):
            return False
        return self.occ_face.IsEqual(other.occ_face)

    def as_brep(self) -> Brep:
        """Return a backend-neutral BRep containing only this face.

        Returns
        -------
        Brep
            A stable COMPAS wrapper around the native single-face shape.

        """
        from .brep import OCCBrep

        brep = OCCBrep.from_brepfaces([self], solid=False)
        return Brep(native_brep=brep.native_brep)

    # ==============================================================================
    # OCC Properties
    # ==============================================================================

    @property
    def occ_shape(self) -> TopoDS.TopoDS_Face:
        return self.occ_face

    @property
    def occ_face(self) -> TopoDS.TopoDS_Face:
        return self._occ_face

    @property
    def native_face(self) -> TopoDS.TopoDS_Face:
        return self._occ_face

    @occ_face.setter
    def occ_face(self, face: TopoDS.TopoDS_Face) -> None:
        self._occ_adaptor = None
        self._surface = None
        self._nurbssurface = None
        self._occ_face = face

    @property
    def occ_adaptor(self) -> BRepAdaptor.BRepAdaptor_Surface:
        if not self._occ_adaptor:
            self._occ_adaptor = BRepAdaptor.BRepAdaptor_Surface(self.occ_face)
        return self._occ_adaptor

    @property
    def orientation(self) -> TopAbs.TopAbs_Orientation:
        return self.occ_face.Orientation()

    # remove this if possible
    @property
    def nurbssurface(self) -> NurbsSurface:
        if not self._nurbssurface:
            occ_surface = self.occ_adaptor.BSpline()
            self._nurbssurface = OCCNurbsSurface(occ_surface)
        return cast(NurbsSurface, self._nurbssurface)

    @property
    def surface(self):
        if self.is_plane:
            return self.to_plane()
        if self.is_cylinder:
            return self.to_cylinder()
        if self.is_cone:
            return self.to_cone()
        if self.is_sphere:
            return self.to_sphere()
        if self.is_torus:
            return self.to_torus()
        if self.is_bspline:
            return self.to_nurbs()
        raise NotImplementedError

    # ==============================================================================
    # Properties
    # ==============================================================================

    @property
    def type(self) -> Literal[0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10]:
        return cast(Literal[0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10], self.occ_adaptor.GetType())

    @property
    def is_plane(self) -> bool:
        return self.type == SurfaceType.PLANE

    @property
    def is_cylinder(self) -> bool:
        return self.type == SurfaceType.CYLINDER

    @property
    def is_sphere(self) -> bool:
        return self.type == SurfaceType.SPHERE

    @property
    def is_torus(self) -> bool:
        return self.type == SurfaceType.TORUS

    @property
    def is_cone(self) -> bool:
        return self.type == SurfaceType.CONE

    @property
    def is_bezier(self) -> bool:
        return self.type == SurfaceType.BEZIER_SURFACE

    @property
    def is_bspline(self) -> bool:
        return self.type == SurfaceType.BSPLINE_SURFACE

    # other types of surfaces:
    # -----------------------
    # revolved
    # extruded
    # offset
    # other

    @property
    def vertices(self) -> list[BrepVertex]:
        return [OCCBrepVertex(vertex, _attributes=self._attributes_owner) for vertex in occ_shape_find_vertices(self.occ_face)]

    @property
    def edges(self) -> list[BrepEdge]:
        return [OCCBrepEdge(edge, _attributes=self._attributes_owner) for edge in occ_shape_find_edges(self.occ_face)]

    @property
    def loops(self) -> list[BrepLoop]:
        outerloop = self.outerloop
        loops: list[BrepLoop] = [outerloop]
        for wire in occ_shape_find_loops(self.occ_face):
            loop = OCCBrepLoop(wire, _attributes=self._attributes_owner)
            if not loop.is_same(outerloop):
                loops.append(loop)
        return loops

    @property
    def outerloop(self) -> OCCBrepLoop:
        wire = BRepTools.breptools.OuterWire(self.occ_face)
        return OCCBrepLoop(wire, _attributes=self._attributes_owner)

    @property
    def innerloops(self) -> list[OCCBrepLoop]:
        outerloop = self.outerloop
        inner = []
        for loop in self.loops:
            loop = cast(OCCBrepLoop, loop)
            if not loop.is_same(outerloop):
                inner.append(loop)
        return inner

    @property
    def area(self) -> float:
        props = GProp.GProp_GProps()
        BRepGProp.brepgprop.SurfaceProperties(self.occ_shape, props)
        return props.Mass()

    @property
    def centroid(self) -> compas.geometry.Point:
        props = GProp.GProp_GProps()
        BRepGProp.brepgprop.VolumeProperties(self.occ_shape, props)
        pnt = props.CentreOfMass()
        return point_to_compas(pnt)

    @property
    def domain_u(self) -> tuple[float, float]:
        return self.occ_adaptor.FirstUParameter(), self.occ_adaptor.LastUParameter()

    @property
    def domain_v(self) -> tuple[float, float]:
        return self.occ_adaptor.FirstVParameter(), self.occ_adaptor.LastVParameter()

    # ==============================================================================
    # Constructors
    # ==============================================================================

    @classmethod
    def from_polygon(
        cls,
        points: Polygon,
        holes: Optional[list[OCCBrepLoop]] = None,
    ) -> "OCCBrepFace":
        """
        Construct a BRep face from a polygon.

        Parameters
        ----------
        points : Polygon
            The boundary polygon.
        holes : list[OCCBrepLoop], optional
            Inner boundary loops.

        Returns
        -------
        OCCBrepFace

        """
        polygon = BRepBuilderAPI.BRepBuilderAPI_MakePolygon()
        for point in points:
            polygon.Add(gp.gp_Pnt(*point))
        polygon.Close()
        wire = polygon.Wire()
        return cls._from_builder(BRepBuilderAPI.BRepBuilderAPI_MakeFace(wire), holes=holes)

    @classmethod
    def from_plane(
        cls,
        plane: Plane,
        domain_u: Optional[tuple[float, float]] = None,
        domain_v: Optional[tuple[float, float]] = None,
        loop: Optional[OCCBrepLoop] = None,
        inside: bool = True,
        holes: Optional[list[OCCBrepLoop]] = None,
        boundary: Optional[OCCBrepLoop] = None,
    ) -> "OCCBrepFace":
        """
        Construct a face from a plane.

        Parameters
        ----------
        plane
            The plane.
        domain_u : tuple[float, float], optional
            U parameter minimum and maximum.
        domain_v : tuple[float, float], optional
            V parameter minimum and maximum.
        loop : OCCBrepLoop, optional
            A boundary loop.
        inside : bool, optional
            If True, the face is inside the boundary loop.
        holes : list[OCCBrepLoop], optional
            Inner boundary loops.
        boundary : OCCBrepLoop, optional
            The external boundary loop. This is the preferred name for
            the legacy `loop` parameter.

        Returns
        -------
        OCCBrepFace

        """
        loop = cls._select_boundary(loop, boundary)
        cls._validate_boundary_options(domain_u, domain_v, loop)
        occ_plane: gp.gp_Pln = plane_to_occ(plane)
        if domain_u is not None and domain_v is not None:
            min_u, max_u = domain_u
            min_v, max_v = domain_v
            builder = BRepBuilderAPI.BRepBuilderAPI_MakeFace(occ_plane, min_u, max_u, min_v, max_v)
        elif loop:
            builder = BRepBuilderAPI.BRepBuilderAPI_MakeFace(occ_plane, loop.occ_wire, inside)
        else:
            builder = BRepBuilderAPI.BRepBuilderAPI_MakeFace(occ_plane)
        return cls._from_builder(builder, holes=holes)

    @classmethod
    def from_cylinder(
        cls,
        cylinder: Cylinder,
        loop: Optional[OCCBrepLoop] = None,
        inside: bool = True,
        holes: Optional[list[OCCBrepLoop]] = None,
        boundary: Optional[OCCBrepLoop] = None,
    ) -> "OCCBrepFace":
        """
        Construct a face from a cylinder.

        Parameters
        ----------
        cylinder
            The cylinder.
        loop : OCCBrepLoop, optional
            A boundary loop.
        inside : bool, optional
            If True, the face is inside the boundary loop.
        holes : list[OCCBrepLoop], optional
            Inner boundary loops.
        boundary : OCCBrepLoop, optional
            The external boundary loop. This is the preferred name for
            the legacy `loop` parameter.

        Returns
        -------
        OCCBrepFace

        """
        loop = cls._select_boundary(loop, boundary)
        if loop:
            builder = BRepBuilderAPI.BRepBuilderAPI_MakeFace(
                cylinder_to_occ(cylinder),
                loop.occ_wire,
                inside,
            )
        else:
            builder = BRepBuilderAPI.BRepBuilderAPI_MakeFace(cylinder_to_occ(cylinder))
        return cls._from_builder(builder, holes=holes)

    @classmethod
    def from_cone(
        cls,
        cone: Cone,
        loop: Optional[OCCBrepLoop] = None,
        inside: bool = True,
        holes: Optional[list[OCCBrepLoop]] = None,
        boundary: Optional[OCCBrepLoop] = None,
    ) -> "OCCBrepFace":
        """
        Construct a face from a cone.

        Parameters
        ----------
        cone
            The cone.
        loop : OCCBrepLoop, optional
            A boundary loop.
        inside : bool, optional
            If True, the face is inside the boundary loop.
        holes : list[OCCBrepLoop], optional
            Inner boundary loops.
        boundary : OCCBrepLoop, optional
            The external boundary loop. This is the preferred name for
            the legacy `loop` parameter.

        Returns
        -------
        OCCBrepFace

        """
        loop = cls._select_boundary(loop, boundary)
        if loop:
            builder = BRepBuilderAPI.BRepBuilderAPI_MakeFace(
                cone_to_occ(cone),
                loop.occ_wire,
                inside,
            )
        else:
            builder = BRepBuilderAPI.BRepBuilderAPI_MakeFace(cone_to_occ(cone))
        return cls._from_builder(builder, holes=holes)

    @classmethod
    def from_sphere(
        cls,
        sphere: Sphere,
        loop: Optional[OCCBrepLoop] = None,
        inside: bool = True,
        holes: Optional[list[OCCBrepLoop]] = None,
        boundary: Optional[OCCBrepLoop] = None,
    ) -> "OCCBrepFace":
        """
        Construct a face from a sphere.

        Parameters
        ----------
        sphere
            The sphere.
        loop : OCCBrepLoop, optional
            A boundary loop.
        inside : bool, optional
            If True, the face is inside the boundary loop.
        holes : list[OCCBrepLoop], optional
            Inner boundary loops.
        boundary : OCCBrepLoop, optional
            The external boundary loop. This is the preferred name for
            the legacy `loop` parameter.

        Returns
        -------
        OCCBrepFace

        """
        loop = cls._select_boundary(loop, boundary)
        if loop:
            builder = BRepBuilderAPI.BRepBuilderAPI_MakeFace(sphere_to_occ(sphere), loop.occ_wire, inside)
        else:
            builder = BRepBuilderAPI.BRepBuilderAPI_MakeFace(sphere_to_occ(sphere))
        return cls._from_builder(builder, holes=holes)

    @classmethod
    def from_torus(
        cls,
        torus: Torus,
        loop: Optional[OCCBrepLoop] = None,
        inside: bool = True,
        holes: Optional[list[OCCBrepLoop]] = None,
        boundary: Optional[OCCBrepLoop] = None,
    ) -> "OCCBrepFace":
        """
        Construct a face from a torus.

        Parameters
        ----------
        torus
            The torus.
        loop : OCCBrepLoop, optional
            A boundary loop.
        inside : bool, optional
            If True, the face is inside the boundary loop.
        holes : list[OCCBrepLoop], optional
            Inner boundary loops.
        boundary : OCCBrepLoop, optional
            The external boundary loop. This is the preferred name for
            the legacy `loop` parameter.

        Returns
        -------
        OCCBrepFace

        """
        loop = cls._select_boundary(loop, boundary)
        if loop:
            builder = BRepBuilderAPI.BRepBuilderAPI_MakeFace(torus_to_occ(torus), loop.occ_wire, inside)
        else:
            builder = BRepBuilderAPI.BRepBuilderAPI_MakeFace(torus_to_occ(torus))
        return cls._from_builder(builder, holes=holes)

    @classmethod
    def from_surface(
        cls,
        surface: compas.geometry.Surface,
        domain_u: Optional[tuple[float, float]] = None,
        domain_v: Optional[tuple[float, float]] = None,
        precision: float = 1e-6,
        loop: Optional[OCCBrepLoop] = None,
        inside: bool = True,
        holes: Optional[list[OCCBrepLoop]] = None,
        boundary: Optional[OCCBrepLoop] = None,
    ) -> "OCCBrepFace":
        """
        Construct a face from a surface.

        Parameters
        ----------
        surface
            The torus.
        domain_u
            U parameter minimum and maximum.
        domain_v
            V parameter minimum and maximum.
        precision
            Precision for face construction.
        loop
            A boundary loop.
        inside
            If True, the face is inside the boundary loop.
        holes
            Inner boundary loops.
        boundary
            The external boundary loop. This is the preferred name for
            the legacy `loop` parameter.

        Returns
        -------
        OCCBrepFace

        """
        loop = cls._select_boundary(loop, boundary)
        cls._validate_boundary_options(domain_u, domain_v, loop)
        if not isinstance(surface, OCCSurface):
            native_surface = getattr(surface, "native_surface", None)
            if native_surface is None:
                raise TypeError("The surface should expose OCC geometry through native_surface.")
            surface = OCCSurface.from_native(native_surface)
        if domain_u is not None and domain_v is not None:
            min_u, max_u = domain_u
            min_v, max_v = domain_v
            builder = BRepBuilderAPI.BRepBuilderAPI_MakeFace(surface.occ_surface, min_u, max_u, min_v, max_v, precision)
        elif loop:
            builder = BRepBuilderAPI.BRepBuilderAPI_MakeFace(surface.occ_surface, loop.occ_wire, inside)
        else:
            builder = BRepBuilderAPI.BRepBuilderAPI_MakeFace(surface.occ_surface, precision)
        face = cls._from_builder(builder, holes=holes)
        face.precision = precision
        return face

    # ==============================================================================
    # Conversions
    # ==============================================================================

    def to_polygon(self) -> Polygon:
        """
        Convert the face to a polygon without underlying geometry.

        Returns
        -------
        Polygon

        """
        return self.outerloop.to_polygon()

    def to_polygons(self) -> list[Polygon]:
        """
        Convert the face to polygons without underlying geometry.

        Returns
        -------
        list[Polygon]

        """
        return [cast(OCCBrepLoop, loop).to_polygon() for loop in self.loops]

    def to_plane(self) -> Plane:
        """
        Convert the face surface geometry to a plane.

        Returns
        -------
        Plane

        """
        if not self.is_plane:
            raise Exception("Face is not a plane.")

        plane = self.occ_adaptor.Plane()
        return plane_to_compas(plane)

    def to_cylinder(self) -> Cylinder:
        """
        Convert the face surface geometry to a cylinder.

        Returns
        -------
        Cylinder

        """
        if not self.is_cylinder:
            raise Exception("Face is not a cylinder.")

        cylinder = self.occ_adaptor.Cylinder()
        return cylinder_to_compas(cylinder)

    def to_cone(self) -> Cone:
        """
        Convert the face surface geometry to a cone.

        Returns
        -------
        Cone

        """
        raise NotImplementedError

    def to_sphere(self) -> Sphere:
        """
        Convert the face surface geometry to a sphere.

        Returns
        -------
        Sphere

        """
        if not self.is_sphere:
            raise Exception("Face is not a sphere.")

        sphere = self.occ_adaptor.Sphere()
        return sphere_to_compas(sphere)

    def to_torus(self) -> Torus:
        """
        Convert the face surface geometry to a torus.

        Returns
        -------
        Torus

        """
        raise NotImplementedError

    def to_nurbs(self) -> NurbsSurface:
        """
        Convert the face surface geometry to a torus.

        Returns
        -------
        NurbsSurface

        """
        if not self.is_bspline:
            raise Exception("Face is not a nurbs surface.")

        bspline = self.occ_adaptor.BSpline()
        return NurbsSurface.from_native(bspline)

    # ==============================================================================
    # Methods
    # ==============================================================================

    def try_get_nurbssurface(
        self,
        precision=1e-3,
        continuity_u=None,
        continuity_v=None,
        maxdegree_u=5,
        maxdegree_v=5,
        maxsegments_u=1,
        maxsegments_v=1,
    ) -> NurbsSurface | None:
        """
        Try to convert the underlying geometry to a Nurbs surface.

        """
        try:
            occ_surface = self.occ_adaptor.BSpline()
        except Exception:
            convert = GeomConvert.GeomConvert_ApproxSurface(
                self.occ_adaptor.Surface().Surface(),
                precision,
                GeomAbs.GeomAbs_Shape(GeomAbs.GeomAbs_C1),
                GeomAbs.GeomAbs_Shape(GeomAbs.GeomAbs_C1),
                maxdegree_u,
                maxdegree_v,
                maxsegments_u,
                maxsegments_v,
            )
            occ_surface = convert.Surface()
        return cast(NurbsSurface, OCCNurbsSurface(occ_surface))

    @property
    def is_valid(self) -> bool:
        """
        Verify that the face is valid.

        Returns
        -------
        bool

        """
        return BRepAlgo.brepalgo.IsValid(self.occ_face)

    def fix(self) -> None:
        """
        Try to fix the face.

        Returns
        -------
        None

        """
        fixer = ShapeFix.ShapeFix_Face(self.occ_face)
        fixer.Perform()
        self.occ_face = fixer.Face()

    def add_loop(self, loop: BrepLoop, *args: object, **kwargs: object) -> None:
        """
        Add an inner loop to the face.

        Parameters
        ----------
        loop
            The additional loop.

        Notes
        -----
        The backend-specific ``reverse`` option may be supplied positionally
        or by keyword to force the loop orientation. By default, the valid
        orientation for an inner boundary is selected automatically.

        Returns
        -------
        None

        """
        reverse = self._reverse_option(args, kwargs)
        self.occ_face = self._face_with_inner_loop(self.occ_face, loop, reverse)

    def add_loops(
        self,
        loops: Sequence[BrepLoop],
        *args: object,
        **kwargs: object,
    ) -> None:
        """
        Add an inner loop to the face.

        Parameters
        ----------
        loops
            The additional loops.

        Notes
        -----
        The backend-specific ``reverse`` option may be supplied positionally
        or by keyword to force the loop orientation. By default, the valid
        orientation for every inner boundary is selected automatically.

        Returns
        -------
        None

        """
        reverse = self._reverse_option(args, kwargs)
        face = self.occ_face
        for loop in loops:
            face = self._face_with_inner_loop(face, loop, reverse)
        self.occ_face = face

    @staticmethod
    def _reverse_option(args: tuple[object, ...], kwargs: dict[str, object]) -> Optional[bool]:
        if len(args) > 1 or any(key != "reverse" for key in kwargs) or (args and "reverse" in kwargs):
            raise TypeError("Only the backend-specific 'reverse' option is supported.")
        reverse = args[0] if args else kwargs.get("reverse")
        if reverse is not None and not isinstance(reverse, bool):
            raise TypeError("The 'reverse' option must be a bool or None.")
        return reverse

    @staticmethod
    def _face_with_inner_loop(
        face: TopoDS.TopoDS_Face,
        loop: BrepLoop,
        reverse: Optional[bool],
    ) -> TopoDS.TopoDS_Face:
        orientations = [reverse] if reverse is not None else [False, True]
        for should_reverse in orientations:
            builder = BRepBuilderAPI.BRepBuilderAPI_MakeFace(face)
            native_loop = cast(TopoDS.TopoDS_Wire, loop.native_loop)
            wire = TopoDS.topods.Wire(native_loop.Reversed()) if should_reverse else native_loop
            builder.Add(wire)
            if builder.IsDone():
                candidate = builder.Face()
                if BRepAlgo.brepalgo.IsValid(candidate):
                    return candidate
        raise ValueError("The loop cannot be added as a valid inner boundary of this face.")

    @classmethod
    def _from_builder(
        cls,
        builder: BRepBuilderAPI.BRepBuilderAPI_MakeFace,
        holes: Optional[list[OCCBrepLoop]] = None,
    ) -> "OCCBrepFace":
        if not builder.IsDone():
            raise ValueError("The external boundary does not define a face on the surface.")
        face = cls(builder.Face())
        if not face.is_valid:
            raise ValueError("The external boundary does not define a valid face on the surface.")
        if holes:
            face.add_loops(holes)
        return face

    @staticmethod
    def _validate_boundary_options(
        domain_u: Optional[tuple[float, float]],
        domain_v: Optional[tuple[float, float]],
        loop: Optional[OCCBrepLoop],
    ) -> None:
        if (domain_u is None) != (domain_v is None):
            raise ValueError("Both domain_u and domain_v are required to bound a face by parameter domains.")
        if loop is not None and domain_u is not None:
            raise ValueError("A face cannot be bounded by both parameter domains and an external loop.")

    @staticmethod
    def _select_boundary(
        loop: Optional[OCCBrepLoop],
        boundary: Optional[OCCBrepLoop],
    ) -> Optional[OCCBrepLoop]:
        if loop is not None and boundary is not None:
            raise ValueError("Use either boundary or the legacy loop parameter, not both.")
        return boundary if boundary is not None else loop
