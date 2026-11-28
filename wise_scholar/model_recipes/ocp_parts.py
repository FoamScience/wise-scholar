# /// script
# requires-python = ">=3.10"
# dependencies = ["cadquery-ocp>=7.8"]
# ///
"""Shapes built with OCCT through OCP, one named node per part, written as a GLB: uv run ocp_parts.py model.glb"""
import math
import sys

from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax1, gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf
from OCP.Message import Message_ProgressRange
from OCP.RWGltf import RWGltf_CafWriter
from OCP.RWMesh import RWMesh_CoordinateSystem
from OCP.TCollection import TCollection_AsciiString, TCollection_ExtendedString
from OCP.TDataStd import TDataStd_Name
from OCP.TDocStd import TDocStd_Document
from OCP.XCAFDoc import XCAFDoc_DocumentTool

try:  # cadquery-ocp 8 moved the writer's file-info map
    from OCP.OCP.collections import IndexedDataMap_TCollection_AsciiString_TCollection_AsciiString as FileInfo
except ImportError:  # cadquery-ocp 7, which CadQuery 2 installs
    from OCP.TColStd import TColStd_IndexedDataMapOfStringString as FileInfo


def rotated(shape, angle):
    turn = gp_Trsf()
    turn.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), angle)
    return BRepBuilderAPI_Transform(shape, turn, True).Shape()


hub = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), 30, 20).Shape()
bore = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, -1), gp_Dir(0, 0, 1)), 8, 22).Shape()
parts = [("hub", BRepAlgoAPI_Cut(hub, bore).Shape())]
blade = BRepPrimAPI_MakeBox(gp_Pnt(28, -2, 2), 52, 4, 16).Shape()
parts += [(f"blade_{k + 1}", rotated(blade, k * math.pi / 2)) for k in range(4)]

# Each part is a label in an XCAF document; TDataStd_Name on the label becomes the node's name in the GLB.
doc = TDocStd_Document(TCollection_ExtendedString("XmlOcaf"))
shapes = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
for name, shape in parts:
    BRepMesh_IncrementalMesh(shape, 0.1, False, 0.2, True)
    TDataStd_Name.Set_s(shapes.AddShape(shape, False), TCollection_ExtendedString(name))

writer = RWGltf_CafWriter(TCollection_AsciiString(sys.argv[1] if len(sys.argv) > 1 else "model.glb"), True)
units = writer.ChangeCoordinateSystemConverter()
units.SetInputLengthUnit(0.001)  # the shapes are in mm, glTF is in m
units.SetInputCoordinateSystem(RWMesh_CoordinateSystem.RWMesh_CoordinateSystem_Zup)  # glTF is Y-up
writer.Perform(doc, FileInfo(), Message_ProgressRange())
