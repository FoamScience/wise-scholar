# /// script
# requires-python = ">=3.10"
# dependencies = ["cadquery>=2.5"]
# ///
"""Solids built with CadQuery, one named node per part, written as a GLB: uv run cadquery_parts.py model.glb"""
import sys

import cadquery as cq

hub = cq.Workplane("XY").circle(30).circle(8).extrude(20)
blade = cq.Workplane("XY").center(55, 0).rect(50, 4).extrude(16).translate((0, 0, 2))

assembly = cq.Assembly(name="impeller")
assembly.add(hub, name="hub", color=cq.Color("gray"))
for k in range(4):
    assembly.add(blade, name=f"blade_{k + 1}", loc=cq.Location((0, 0, 0), (0, 0, 1), 90 * k))

# The GLB's node names are the names given to add().
assembly.export(sys.argv[1] if len(sys.argv) > 1 else "model.glb", tolerance=0.1, angularTolerance=0.2)
