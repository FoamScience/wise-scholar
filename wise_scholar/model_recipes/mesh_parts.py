# /// script
# requires-python = ">=3.10"
# dependencies = ["trimesh>=4.0", "numpy", "fast-simplification"]
# ///
"""Triangle meshes (STL, OBJ, PLY, OFF files, or meshes made here), one named node per part, written as a GLB:
uv run mesh_parts.py model.glb [name=file.stl ...]"""
import sys

import numpy as np
import trimesh

given = dict(arg.split("=", 1) for arg in sys.argv[2:])
if given:
    meshes = {name: trimesh.load_mesh(path) for name, path in given.items()}
else:
    meshes = {"base": trimesh.creation.box(extents=(80, 50, 6)), "column": trimesh.creation.cylinder(radius=6, height=60)}
    meshes["column"].apply_translation((0, 0, 33))
    arm = trimesh.creation.box(extents=(50, 8, 8))
    arm.apply_translation((25, 0, 59))
    meshes["arm"] = arm

# A GLB over 20 MB is refused: about 400 000 triangles in all.
FACES = 200_000
scene = trimesh.Scene()
for name, mesh in meshes.items():
    if len(mesh.faces) > FACES:
        mesh = mesh.simplify_quadric_decimation(face_count=FACES)
    scene.add_geometry(mesh, node_name=name, geom_name=name)
# glTF is Y-up: turn Z-up data so the model stands on its base.
scene.apply_transform(trimesh.transformations.rotation_matrix(-np.pi / 2, (1, 0, 0)))
scene.export(sys.argv[1] if len(sys.argv) > 1 else "model.glb")
