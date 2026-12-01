# ::: compas_occ.brep.OCCBrep
      options:
        heading: OCCBrep

## Shared BRep JSON interchange

Use a COMPAS Core build that includes the BRep interchange API. The
registered OCC codec uses that API to write the shared JSON payload and
read it with `brep_json_context(backend="occ")`.

Set `brep.units = "mm"` for model coordinates in millimetres and call
`brep.to_json(path)` on the COMPAS `Brep`. Load with
`Brep.from_json(path)` inside `brep_json_context(backend="occ")`. For
applications exchanging the plain payload, use
`to_interchange_data(backend="occ", units="mm")` and
`Brep.from_interchange_data(data, backend="occ")`.

The codec uses COMPAS geometry data for planes, spheres, cylinders, cones,
tori, NURBS surfaces, and straight, circular, and B-spline edges. It exchanges
shared and singular trims, nested cavity shells, and ordered compounds of
solids. The OCC codec supports millimetres and validates model-space
correspondence between 3D edges and UV trims before attaching them to faces.
Circular intervals use radians. Linear 3D edges are parameterized by length.

## Vertex, edge, and face attributes

The COMPAS `Brep` exposes a mutable `attributes` dictionary and a `guid`
on each vertex, edge, and face. Repeated queries for the same OCC element
share that dictionary. This includes querying an edge through a face or
loop, and querying a shared seam from either side. The interchange JSON
preserves these GUIDs and attributes. Use JSON objects, arrays, strings,
finite numbers, booleans, and null values for attributes.

An in-place transform keeps element GUIDs and dictionaries. A copy gets
new element GUIDs and independent attribute dictionaries. Operations
such as booleans can create new elements. A degenerate OCC pole edge
represents a singular trim and has no edge entry in interchange JSON.
Attach pole attributes to the vertex.

The `OCCBrep` persistence API continues to read and write the existing
`compas.brep` payload and optional native BREP data.

