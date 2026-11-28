# /// script
# requires-python = ">=3.10"
# dependencies = ["pyvista>=0.44", "trimesh>=4.0", "numpy"]
# ///
"""A simulation field (a CFD or FEA result in a .vtu or .vtk file; OpenFOAM's foamToVTK writes one) shown as named
iso-surfaces at chosen levels inside the domain's boundary, written as a GLB:
uv run field_parts.py model.glb [result.vtu FIELD level ...]
The viewer paints every part in one colour, so a field is shown by shape (where the field reaches a level), and the
lesson names each level as a part."""
import sys

import numpy as np
import pyvista as pv
import trimesh


def triangles(surface: pv.PolyData) -> trimesh.Trimesh:
    surface = surface.triangulate().clean()
    return trimesh.Trimesh(surface.points, surface.regular_faces, process=False)


if len(sys.argv) > 4:
    result = pv.read(sys.argv[2])
    field, levels = sys.argv[3], [float(v) for v in sys.argv[4:]]
    volume = result if field in result.point_data else result.cell_data_to_point_data()
    wall_name, walls = "boundary", result.extract_surface()
    if volume.point_data[field].ndim > 1:
        volume.point_data[field] = np.linalg.norm(volume.point_data[field], axis=1)
else:
    # Demo: potential flow past a cylinder of radius 1 in a uniform stream of 1 m/s along x.
    volume = pv.ImageData(dimensions=(81, 61, 11), spacing=(0.1, 0.1, 0.2), origin=(-4, -3, -1))
    x, y = volume.points[:, 0], volume.points[:, 1]
    r2 = np.maximum(x**2 + y**2, 1e-9)
    u = 1 + (y**2 - x**2) / r2**2
    v = -2 * x * y / r2**2
    volume["speed"] = np.where(r2 < 1, 0, np.hypot(u, v))
    field, levels = "speed", [0.5, 1.5]
    wall_name, walls = "cylinder", pv.Cylinder(center=(0, 0, 0), direction=(0, 0, 1), radius=1, height=2, resolution=64)

scene = trimesh.Scene()
scene.add_geometry(triangles(walls), node_name=wall_name, geom_name=wall_name)
for level in levels:
    surface = volume.contour([level], scalars=field)
    if surface.n_points:
        name = f"{field}_{level:g}"
        scene.add_geometry(triangles(surface), node_name=name, geom_name=name)
# glTF is Y-up: turn Z-up data so the model stands as it was computed.
scene.apply_transform(trimesh.transformations.rotation_matrix(-np.pi / 2, (1, 0, 0)))
scene.export(sys.argv[1] if len(sys.argv) > 1 else "model.glb")
