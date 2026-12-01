import json

import pytest
from OCC.Core.BRep import BRep_Tool

from compas.geometry import Box
from compas.geometry import Brep
from compas.geometry import Sphere
from compas.geometry import Translation
from compas.geometry import brep_json_context
from compas_occ.brep import OCCBrep


def _box():
    brep = Brep.from_box(Box(3))
    brep.units = "mm"
    return brep


def _point_keys(vertices):
    return tuple(sorted({tuple(vertex.point) for vertex in vertices}))


def _element_positions(brep):
    return (
        {vertex.guid: tuple(vertex.point) for vertex in brep.vertices},
        {edge.guid: _point_keys(edge.vertices) for edge in brep.edges},
        {face.guid: _point_keys(face.vertices) for face in brep.faces},
    )


def _reverse_topology_tables(component):
    def remap(domain, index):
        return len(component[domain]) - 1 - index

    for domain in ("vertices", "edges", "faces"):
        component[domain].reverse()
        for record in component["element_data"][domain]:
            record["index"] = remap(domain, record["index"])
    for edge in component["edges"]:
        edge["vertices"] = [remap("vertices", index) for index in edge["vertices"]]
    for face in component["faces"]:
        for loop in face["loops"]:
            for trim in loop["trims"]:
                trim["edge"] = remap("edges", trim["edge"])
    for shell in component["shells"]:
        shell["faces"] = [remap("faces", index) for index in shell["faces"]]


def test_element_attributes_follow_topology_when_wire_tables_are_permuted():
    brep = _box()
    assert "element_data" not in brep.__data__["components"][0]
    positions = _element_positions(brep)
    metadata = {}
    for elements in (brep.vertices, brep.edges, brep.faces):
        for index, element in enumerate(elements):
            if index % 2 == 0:
                element.attributes.update({"label": str(element.guid), "nested": {"dtype": "business-tag", "data": [index, True, None]}})
            metadata[element.guid] = element.attributes.copy()

    envelope = json.loads(brep.to_jsonstring())
    _reverse_topology_tables(envelope["data"]["components"][0])
    with brep_json_context(backend="occ"):
        restored = Brep.from_jsonstring(json.dumps(envelope))
        assert restored.is_valid
        assert _element_positions(restored) == positions
        restored = Brep.from_jsonstring(restored.to_jsonstring())

    for elements in (restored.vertices, restored.edges, restored.faces):
        for element in elements:
            assert element.attributes == metadata[element.guid]


def test_face_loop_and_edge_queries_share_element_dictionaries():
    brep = _box()
    edge = brep.edges[0]
    uses = [item for face in brep.faces for item in face.outerloop.edges if item.guid == edge.guid]
    assert len(uses) == 2
    uses[0].attributes["role"] = "crease"
    assert uses[1].attributes is edge.attributes
    assert brep.edges[0].attributes["role"] == "crease"

    vertex = uses[1].first_vertex
    top_level = next(item for item in brep.vertices if item.guid == vertex.guid)
    assert vertex.attributes is top_level.attributes
    face = brep.faces[0]
    assert brep.solids[0].faces[0].attributes is face.attributes


def test_occ_adjacency_queries_share_element_dictionaries():
    brep = _box()
    native = OCCBrep.from_native(brep.native_brep)
    vertex = native.vertices[0]
    edge = native.edges[0]
    expected = {item.guid: item.attributes for item in (*brep.vertices, *brep.edges, *brep.faces)}
    for items, count in (
        (native.vertex_neighbors(vertex), 3),
        (native.vertex_edges(vertex), 3),
        (native.vertex_faces(vertex), 3),
        (native.edge_faces(edge), 2),
    ):
        assert len(items) == count
        assert all(item.attributes is expected[item.guid] for item in items)
    loops = native.edge_loops(edge)
    assert len(loops) == 2
    for loop in loops:
        (use,) = [item for item in loop.edges if item.guid == edge.guid]
        assert use.attributes is edge.attributes


def test_overlap_faces_share_attributes_with_their_own_brep():
    first, second = _box(), _box()
    second.transform(Translation.from_vector([1.5, 0, 0]))
    first_faces, second_faces = first.overlap(second)
    for owner, faces in ((first, first_faces), (second, second_faces)):
        assert faces
        expected = {item.guid: item.attributes for item in owner.faces}
        for face in faces:
            face.attributes["intersection"] = True
            assert face.attributes is expected[face.guid]


def test_a_seam_uses_one_edge_identity_and_pole_edges_report_unsupported_attributes():
    brep = Brep.from_sphere(Sphere(2))
    brep.units = "mm"
    native_edges = brep.faces[0].outerloop.edges
    seam = [edge for edge in native_edges if not BRep_Tool.Degenerated(edge.native_edge)]
    assert len(seam) == 2
    assert seam[0].guid == seam[1].guid
    assert seam[0].attributes is seam[1].attributes
    seam[0].attributes["part"] = "meridian"
    with brep_json_context(backend="occ"):
        restored = Brep.from_jsonstring(brep.to_jsonstring())
    (seam_restored,) = [edge for edge in restored.edges if not BRep_Tool.Degenerated(edge.native_edge)]
    assert seam_restored.guid == seam[0].guid
    assert seam_restored.attributes == {"part": "meridian"}

    next(edge for edge in restored.edges if BRep_Tool.Degenerated(edge.native_edge)).attributes["color"] = "blue"
    with pytest.raises(NotImplementedError, match="degenerate pole edge"):
        restored.to_jsonstring()


def test_copy_and_transform_keep_metadata_bound_to_the_corresponding_native_elements():
    brep = _box()
    vertex = brep.vertices[0]
    vertex.attributes["values"] = [1]
    copied = brep.copy()
    peer = next(item for item in copied.vertices if item.attributes)
    assert peer.point == vertex.point
    assert peer.guid != vertex.guid
    assert peer.attributes == vertex.attributes
    peer.attributes["values"].append(2)
    assert vertex.attributes["values"] == [1]

    brep.transform(Translation.from_vector([5, 0, 0]))
    moved = next(item for item in brep.vertices if item.guid == vertex.guid)
    assert tuple(moved.point) == (vertex.point.x + 5, vertex.point.y, vertex.point.z)
    assert moved.attributes is vertex.attributes
    with brep_json_context(backend="occ"):
        restored = Brep.from_jsonstring(brep.to_jsonstring())
    assert next(item for item in restored.vertices if item.guid == vertex.guid).attributes == {"values": [1]}
