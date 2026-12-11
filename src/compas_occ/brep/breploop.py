from collections.abc import Sequence
from typing import Optional

from OCC.Core import BRepAlgo
from OCC.Core import BRepBuilderAPI
from OCC.Core import BRepTools
from OCC.Core import ShapeFix
from OCC.Core import TopoDS

from compas.geometry import BrepEdge
from compas.geometry import BrepLoop
from compas.geometry import BrepVertex
from compas.geometry import Curve
from compas.geometry import Polygon
from compas.geometry import Polyline
from compas.geometry import Surface
from compas.itertools import pairwise

from ._element_attributes import _ElementAttributes
from .brepedge import OCCBrepEdge
from .brepvertex import OCCBrepVertex


def wire_from_edges(edges: Sequence[BrepEdge]) -> TopoDS.TopoDS_Wire:
    """Construct a wire from a list of edges.

    Parameters
    ----------
    edges
        The edges.

    Returns
    -------
    TopoDS.TopoDS_Wire

    """
    builder = BRepBuilderAPI.BRepBuilderAPI_MakeWire()
    for edge in edges:
        builder.Add(edge.native_edge)
    return builder.Wire()


class OCCBrepLoop(BrepLoop):
    """Class representing an edge loop in the BRep of a geometric shape.

    Parameters
    ----------
    occ_wire
        An OCC BRep wire.

    Attributes
    ----------
    vertices
        List of BRep vertices.
    edges
        List of BRep edges.

    """

    _occ_wire: TopoDS.TopoDS_Wire

    @property
    def __data__(self) -> dict:
        raise NotImplementedError

    @classmethod
    def __from_data__(cls, data: dict) -> "OCCBrepLoop":
        raise NotImplementedError

    def __init__(self, occ_wire: TopoDS.TopoDS_Wire, *, _attributes: Optional[_ElementAttributes] = None) -> None:
        super().__init__()
        self._occ_wire = occ_wire
        self._attributes_owner = _attributes

    def __eq__(self, other: object) -> bool:
        return self.is_equal(other)

    def is_same(self, other: object) -> bool:
        """Check if this loop is the same as another loop.

        Two loops are the same if they have the same location.

        Parameters
        ----------
        other
            The other loop.

        Returns
        -------
        bool
            ``True`` if the loops are the same, ``False`` otherwise.

        """
        if not isinstance(other, OCCBrepLoop):
            return False
        return self.occ_wire.IsSame(other.occ_wire)

    def is_equal(self, other: object) -> bool:
        """Check if this loop is equal to another loop.

        Two loops are equal if they have the same location and orientation.

        Parameters
        ----------
        other
            The other loop.

        Returns
        -------
        bool
            ``True`` if the loops are equal, ``False`` otherwise.

        """
        if not isinstance(other, OCCBrepLoop):
            return False
        return self.occ_wire.IsEqual(other.occ_wire)

    # ==============================================================================
    # OCC Properties
    # ==============================================================================

    @property
    def occ_shape(self) -> TopoDS.TopoDS_Wire:
        return self._occ_wire

    @property
    def occ_wire(self) -> TopoDS.TopoDS_Wire:
        return self._occ_wire

    @property
    def native_loop(self) -> TopoDS.TopoDS_Wire:
        return self._occ_wire

    @occ_wire.setter
    def occ_wire(self, loop: TopoDS.TopoDS_Wire) -> None:
        self._occ_wire = loop

    # ==============================================================================
    # Properties
    # ==============================================================================

    @property
    def is_valid(self) -> bool:
        return BRepAlgo.brepalgo.IsValid(self.occ_wire)

    @property
    def vertices(self) -> list[BrepVertex]:
        vertices: list[BrepVertex] = []
        explorer = BRepTools.BRepTools_WireExplorer(self.occ_wire)
        while explorer.More():
            vertex = explorer.CurrentVertex()
            vertices.append(OCCBrepVertex(vertex, _attributes=self._attributes_owner))
            explorer.Next()
        return vertices

    @property
    def edges(self) -> list[BrepEdge]:
        edges: list[BrepEdge] = []
        explorer = BRepTools.BRepTools_WireExplorer(self.occ_wire)
        while explorer.More():
            edge = explorer.Current()
            edges.append(OCCBrepEdge(edge, _attributes=self._attributes_owner))
            explorer.Next()
        return edges

    @edges.setter
    def edges(self, edges: list[BrepEdge]) -> None:
        self.occ_wire = wire_from_edges(edges)

    # ==============================================================================
    # Constructors
    # ==============================================================================

    @classmethod
    def from_edges(cls, edges: Sequence[BrepEdge]) -> "OCCBrepLoop":
        """Construct a loop from a collection of edges.

        Parameters
        ----------
        edges
            The edges.

        Returns
        -------
        OCCBrepLoop

        """
        return cls(wire_from_edges(edges))

    @classmethod
    def from_curves_and_surface(cls, curves: list[Curve], surface: Surface) -> "OCCBrepLoop":
        """Construct a loop by projecting and embedding curves on a surface.

        Parameters
        ----------
        curves
            The ordered boundary curves.
        surface
            The surface on which to project and embed the curves.

        Returns
        -------
        OCCBrepLoop
            The embedded boundary loop.

        """
        edges = [OCCBrepEdge.from_curve_and_surface(curve, surface) for curve in curves]
        loop = cls.from_edges(edges)
        if not loop.is_valid:
            raise ValueError("The embedded curves do not form a valid loop.")
        return loop

    @classmethod
    def from_polyline(cls, polyline: Polyline) -> "OCCBrepLoop":
        """Construct a loop from a polyline.

        Parameters
        ----------
        polyline
            The polyline.

        Returns
        -------
        OCCBrepLoop

        """
        edges = []
        for a, b in pairwise(polyline.points):
            edge = OCCBrepEdge.from_point_point(a, b)
            edges.append(edge)
        return cls(wire_from_edges(edges))

    @classmethod
    def from_polygon(cls, polygon: Polygon) -> "OCCBrepLoop":
        """Construct a loop from a polygon.

        Parameters
        ----------
        polygon
            The polygon.

        Returns
        -------
        OCCBrepLoop

        """
        edges = []
        for a, b in pairwise(polygon.points + polygon.points[:1]):
            edge = OCCBrepEdge.from_point_point(a, b)
            edges.append(edge)
        return cls(wire_from_edges(edges))

    # ==============================================================================
    # Conversions
    # ==============================================================================

    def to_polyline(self) -> Polyline:
        """Convert the loop to a polyline.

        Returns
        -------
        Polyline

        """
        points = []
        for vertex in self.vertices:
            points.append(vertex.point)
        return Polyline(points)

    def to_polygon(self) -> Polygon:
        """Convert the loop to a simple polygon without underlying geometry.

        Returns
        -------
        Polygon

        """
        points = []
        for vertex in self.vertices:
            points.append(vertex.point)
        return Polygon(points)

    # ==============================================================================
    # Methods
    # ==============================================================================

    def fix(self) -> None:
        """Try to fix the loop.

        Returns
        -------
        None

        """
        fixer = ShapeFix.ShapeFix_Wire()
        fixer.Load(self.occ_wire)
        fixer.Perform()
        self.occ_wire = fixer.Wire()
