import asyncio
import hashlib
import os
import struct
import tempfile

os.environ.setdefault("WISE_SCHOLAR_DB", os.path.join(tempfile.mkdtemp(), "test.db"))

import pytest  # noqa: E402
from pygltflib import GLTF2, Accessor, Asset, Buffer, BufferView, Mesh, Node, Primitive, Scene  # noqa: E402

from wise_scholar import app, db, figures, models  # noqa: E402
from wise_scholar.routes import media  # noqa: E402
from wise_scholar.tools import visuals as visual_tools  # noqa: E402


def glb(*names: str) -> bytes:
    """One triangle, placed once per named node."""
    points = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0)
    gltf = GLTF2(
        asset=Asset(version="2.0"),
        scenes=[Scene(nodes=list(range(len(names))))],
        nodes=[Node(name=n, mesh=0) for n in names],
        meshes=[Mesh(primitives=[Primitive(attributes={"POSITION": 0})])],
        accessors=[Accessor(bufferView=0, componentType=5126, count=3, type="VEC3", min=[0, 0, 0], max=[1, 1, 0])],
        bufferViews=[BufferView(buffer=0, byteLength=len(points))],
        buffers=[Buffer(byteLength=len(points))],
    )
    gltf.set_binary_blob(points)
    return b"".join(gltf.save_to_bytes())


def test_the_tool_shows_the_named_parts_and_keeps_its_own_copy():
    who = db.conn.execute("INSERT INTO profiles (name) VALUES ('Model')").lastrowid
    course = db.create_course("Impellers", who)
    db.conn.execute("UPDATE courses SET started = 1 WHERE id = ?", (course["id"],))
    lesson = db.create_lesson(course["id"], "Blades", "lesson", None)
    workspace = db.workspace(course["slug"])
    (workspace / "impeller.glb").write_bytes(glb("hub", "blade 1"))
    (workspace / "notes.txt").write_text("not a model")
    teaches = figures.Teaches(claim="Blades leave the hub at the eye.", notice="Pick a blade, then take the model apart.")
    add = lambda file, parts, alt="an impeller": asyncio.run(visual_tools.add_model(lesson, file, "Impeller", alt, parts, teaches))  # noqa: E731

    assert add("impeller.glb", {"hub": "Hub"}, alt=" ") == "error: alt text is required"
    assert add("../impeller.glb", {"hub": "Hub"}) == "error: ../impeller.glb is not a file in the workspace"
    assert add("notes.txt", {"hub": "Hub"}).startswith("error: notes.txt is not a binary glTF (.glb)")
    assert add("impeller.glb", {"shroud": "Shroud"}) == "error: no node named shroud; the file's named nodes are: hub, blade 1"
    assert add("impeller.glb", {"hub": " "}) == "error: node hub needs a label"
    (workspace / "twice.glb").write_bytes(glb("hub", "hub"))
    assert add("twice.glb", {"hub": "Hub"}) == "error: more than one node is named hub; give each part its own name"

    reply = add("impeller.glb", {"blade 1": "Blade", "hub": "Hub"})
    [block] = [b for b in db.blocks(lesson) if b["kind"] == "model"]
    assert reply == f"shown as model {block['id']}"
    assert block["data"]["parts"] == [{"node": "blade 1", "label": "Blade"}, {"node": "hub", "label": "Hub"}]
    digest = hashlib.sha256((workspace / "impeller.glb").read_bytes()).hexdigest()
    assert block["data"]["url"] == f"/api/models/{digest}.glb"
    assert app._record_line(block).startswith(f"[block {block['id']}, model] Impeller")

    (workspace / "impeller.glb").write_bytes(glb("hub"))
    assert media.model_glb(digest).path == models.path(digest)
    assert models.load(models.MODELS, f"{digest}.glb")[1] == ["hub", "blade 1"]
    for wrong in ("0" * 64, "../" + digest, digest.upper()):
        with pytest.raises(app.HTTPException, match="no such model"):
            media.model_glb(wrong)
