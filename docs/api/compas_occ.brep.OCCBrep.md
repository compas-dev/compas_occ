# ::: compas_occ.brep.OCCBrep
      options:
        heading: OCCBrep

## Shared BRep JSON interchange

Use a COMPAS Core build that includes the BRep interchange API. The
registered OCC codec uses that API to write the shared JSON payload and
read it with `brep_json_context(backend="occ")`.

Call `to_interchange_data(backend="occ", units="mm")` and
`Brep.from_interchange_data(data, backend="occ")` on the COMPAS `Brep`
API. The codec exchanges planes and NURBS support surfaces, straight and
B-spline curves, shared and singular trim topology, cavity shells, and
ordered native compounds of solids. It currently uses millimetres and
requires matching effective intervals for regular 3D edges and UV trims.
Linear edges and trims use canonical length intervals starting at zero.

COMPAS JSON selects the OCC codec for supported `Brep` objects with a
native OCC shape and declared millimetre units. Set `brep.units = "mm"`
when the model coordinates are in millimetres. The legacy OCC payload is
available for BReps whose units or geometry fall outside the shared codec's
capabilities. That payload retains the declared units when known.

The `OCCBrep` persistence API continues to read and write the existing
`compas.brep` payload and optional native BREP data.

