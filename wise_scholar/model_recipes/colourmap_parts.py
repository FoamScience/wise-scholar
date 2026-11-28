# /// script
# requires-python = ">=3.10"
# dependencies = ["pyvista>=0.44", "trimesh>=4.0", "matplotlib>=3.5", "numpy>=1.21"]
# ///
"""A simulation field (a CFD or FEA result in a .vtu or .vtk file; OpenFOAM's foamToVTK writes one) painted with the
viridis colour map on the domain's boundary and on a slice through its middle, written as a GLB with vertex colours:
uv run colourmap_parts.py model.glb [result.vtu FIELD [min max]]
It prints the legend to pass add_model: the field, its unit and the range the colours span (the data's own unless
given)."""
import re
import sys

import matplotlib
import numpy as np
import pyvista as pv
import trimesh


def magnitude(values: np.ndarray) -> np.ndarray:
    return np.linalg.norm(values, axis=1) if values.ndim > 1 else values


def speed(points: np.ndarray) -> np.ndarray:
    x, y = points[:, 0], points[:, 1]
    r2 = np.maximum(x**2 + y**2, 1e-9)
    return np.hypot(1 + (y**2 - x**2) / r2**2, -2 * x * y / r2**2)


def node(name: str) -> str:
    """A part name as the guide asks: short, lowercase, no spaces."""
    return re.sub(r"[^a-z0-9_-]+", "_", name.lower()).strip("_")[:40] or "field"


def linear(srgb: np.ndarray) -> np.ndarray:
    """glTF vertex colours are linear; the viewer turns them back into the colour map's sRGB."""
    return np.where(srgb <= 0.04045, srgb / 12.92, ((srgb + 0.055) / 1.055) ** 2.4)


if len(sys.argv) not in (1, 2, 4, 6):
    sys.exit("usage: uv run colourmap_parts.py model.glb [result.vtu FIELD [min max]]; give min and max together")
if len(sys.argv) > 3:
    result, field, unit = pv.read(sys.argv[2]), sys.argv[3], None
    if field not in result.point_data and field not in result.cell_data:
        fields = sorted({*result.point_data.keys(), *result.cell_data.keys()})
        sys.exit(f"{sys.argv[2]} has no field {field!r}; its fields are: {', '.join(fields) or 'none'}")
    volume = result if field in result.point_data else result.cell_data_to_point_data()
    volume.point_data[field] = magnitude(volume.point_data[field])
    surfaces = {"boundary": volume.extract_surface(), f"{node(field)}_slice": volume.slice(normal="z")}
else:
    # Demo: potential flow past a cylinder of radius 1 in a uniform stream of 1 m/s along x.
    field, unit = "speed", "m/s"
    volume = pv.ImageData(dimensions=(81, 61, 11), spacing=(0.1, 0.1, 0.2), origin=(-4, -3, -1))
    volume[field] = np.where(volume.points[:, 0] ** 2 + volume.points[:, 1] ** 2 < 1, 0, speed(volume.points))
    walls = pv.Cylinder(center=(0, 0, 0), direction=(0, 0, 1), radius=1, height=2, resolution=64, capping=False)
    walls[field] = speed(walls.points)
    surfaces = {"cylinder": walls, "speed_slice": volume.slice(normal="z")}

surfaces = {name: s.triangulate().clean() for name, s in surfaces.items()}
surfaces = {name: s for name, s in surfaces.items() if s.n_faces_strict}
if not surfaces:
    sys.exit("the result has no surface to paint: neither its boundary nor a slice through its middle has a cell")
if len(sys.argv) == 6:
    low, high = float(sys.argv[4]), float(sys.argv[5])
else:
    low = min(float(s.point_data[field].min()) for s in surfaces.values())
    high = max(float(s.point_data[field].max()) for s in surfaces.values())
if not low < high:
    sys.exit(f"{field} spans no range ({low:g} to {high:g}): give a min below the max, or show the field another way")
viridis = matplotlib.colormaps["viridis"]

scene = trimesh.Scene()
for name, surface in surfaces.items():
    colours = linear(viridis(np.clip((surface.point_data[field] - low) / (high - low), 0, 1)))
    mesh = trimesh.Trimesh(surface.points, surface.regular_faces, vertex_colors=np.round(colours * 255).astype(np.uint8), process=False)
    scene.add_geometry(mesh, node_name=name, geom_name=name)
# glTF is Y-up: turn Z-up data so the model stands as it was computed.
scene.apply_transform(trimesh.transformations.rotation_matrix(-np.pi / 2, (1, 0, 0)))
scene.export(sys.argv[1] if len(sys.argv) > 1 else "model.glb")
print(f"legend: field={field} unit={unit or 'none'} min={low:g} max={high:g}")
if not unit:
    print(f"a result file names no unit: pass add_model the unit {field} is in")
