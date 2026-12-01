from typing import Optional

from OCC.Core import BRep
from OCC.Core import BRepBuilderAPI
from OCC.Core import TopoDS

from compas.geometry import BrepVertex
from compas.geometry import Point
from compas_occ.conversions.geometry import point_to_occ

from ._element_attributes import _ElementAttributes


class OCCBrepVertex(BrepVertex):
    """Class representing a vertex in the BRep of a geometric shape.

    Parameters
    ----------
    occ_vertex
        An OCC topological vertex data structure.

    Attributes
    ----------
    point : Point
        The geometric point underlying the topological vertex.

    """

    _occ_vertex: TopoDS.TopoDS_Vertex

    @property
    def __data__(self) -> dict:
        return {"point": self.point}

    @classmethod
    def __from_data__(cls, data: dict) -> "OCCBrepVertex":
        raise NotImplementedError

    def __init__(self, occ_vertex: TopoDS.TopoDS_Vertex, *, _attributes: Optional[_ElementAttributes] = None) -> None:
        super().__init__()
        self._occ_vertex = occ_vertex
        if _attributes is not None:
            _attributes.bind(self, occ_vertex)

    def __eq__(self, other: object) -> bool:
        return self.is_equal(other)

    def is_same(self, other: object) -> bool:
        """Check if this vertex is the same as another vertex.

        Two vertices are the same if they have the same location.

        Parameters
        ----------
        other
            The other vertex.

        Returns
        -------
        bool
            ``True`` if the vertices are the same, ``False`` otherwise.

        """
        if not isinstance(other, OCCBrepVertex):
            return False
        return self.occ_vertex.IsSame(other.occ_vertex)

    def is_equal(self, other: object) -> bool:
        """Check if this vertex is equal to another vertex.

        Two vertices are equal if they have the same location and orientation.

        Parameters
        ----------
        other
            The other vertex.

        Returns
        -------
        bool
            ``True`` if the vertices are equal, ``False`` otherwise.

        """
        if not isinstance(other, OCCBrepVertex):
            return False
        return self.occ_vertex.IsEqual(other.occ_vertex)

    # ==============================================================================
    # OCC Properties
    # ==============================================================================

    @property
    def occ_vertex(self) -> TopoDS.TopoDS_Vertex:
        return self._occ_vertex

    @property
    def native_vertex(self) -> TopoDS.TopoDS_Vertex:
        return self._occ_vertex

    @occ_vertex.setter
    def occ_vertex(self, occ_vertex: TopoDS.TopoDS_Vertex) -> None:
        self._occ_vertex = occ_vertex

    # ==============================================================================
    # Properties
    # ==============================================================================

    @property
    def point(self) -> Point:
        p = BRep.BRep_Tool.Pnt(self.occ_vertex)
        return Point(p.X(), p.Y(), p.Z())

    @point.setter
    def point(self, point: Point) -> None:
        builder = BRepBuilderAPI.BRepBuilderAPI_MakeVertex(point_to_occ(point))
        self._occ_vertex = builder.Vertex()

    # ==============================================================================
    # Constructors
    # ==============================================================================

    @classmethod
    def from_point(cls, point: Point) -> "BrepVertex":
        """Construct a vertex from a point.

        Parameters
        ----------
        point
            The point.

        Returns
        -------
        BrepVertex
            The vertex.

        """
        builder = BRepBuilderAPI.BRepBuilderAPI_MakeVertex(point_to_occ(point))
        return cls(builder.Vertex())

    # ==============================================================================
    # Conversions
    # ==============================================================================

    def to_point(self) -> Point:
        """Convert the vertex to a point.

        Returns
        -------
        Point
            The point.

        """
        return self.point
