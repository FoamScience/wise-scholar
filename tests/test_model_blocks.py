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


def glb(*names: str, coloured: bool = False) -> bytes:
    """One triangle, placed once per named node; coloured gives its vertices colours (COLOR_0)."""
    points = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0)
    colours = struct.pack("<9f", 1, 0, 0, 0, 1, 0, 0, 0, 1) if coloured else b""
    gltf = GLTF2(
        asset=Asset(version="2.0"),
        scenes=[Scene(nodes=list(range(len(names))))],
        nodes=[Node(name=n, mesh=0) for n in names],
        meshes=[Mesh(primitives=[Primitive(attributes={"POSITION": 0, **({"COLOR_0": 1} if coloured else {})})])],
        accessors=[
            Accessor(bufferView=0, componentType=5126, count=3, type="VEC3", min=[0, 0, 0], max=[1, 1, 0]),
            *([Accessor(bufferView=1, componentType=5126, count=3, type="VEC3")] if coloured else []),
        ],
        bufferViews=[
            BufferView(buffer=0, byteLength=len(points)),
            *([BufferView(buffer=0, byteOffset=len(points), byteLength=len(colours))] if coloured else []),
        ],
        buffers=[Buffer(byteLength=len(points) + len(colours))],
    )
    gltf.set_binary_blob(points + colours)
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
    long = "n" * (models.NAME_CHARS + 1)
    (workspace / "long.glb").write_bytes(glb(long))
    assert add("long.glb", {long: "Long"}) == f"error: node {long} is over {models.NAME_CHARS} characters; give it a shorter name"
    (workspace / "twice.glb").write_bytes(glb("hub", "hub"))
    assert add("twice.glb", {"hub": "Hub"}) == "error: more than one node is named hub; give each part its own name"

    reply = add("impeller.glb", {"blade 1": "Blade", "hub": "Hub"})
    [block] = [b for b in db.blocks(lesson) if b["kind"] == "model"]
    assert reply == f"shown as model {block['id']}"
    assert block["data"]["parts"] == [{"node": "blade 1", "label": "Blade"}, {"node": "hub", "label": "Hub"}]
    digest = hashlib.sha256((workspace / "impeller.glb").read_bytes()).hexdigest()
    assert block["data"]["url"] == f"/api/models/{digest}.glb"
    assert "legend" not in block["data"] and "hidden" not in block["data"]
    hide = lambda hidden: asyncio.run(visual_tools.add_model(lesson, "impeller.glb", "Impeller", "an impeller", {"blade 1": "Blade", "hub": "Hub"}, teaches, hidden=hidden))  # noqa: E731
    assert hide(["shroud"]) == "error: hidden names shroud, not one of the parts: blade 1, hub"
    assert hide(["hub", "blade 1"]) == "error: hidden names every part, so the model would show nothing; leave at least one part shown"
    assert hide(["hub"]).startswith("shown as model")
    assert [b for b in db.blocks(lesson) if b["kind"] == "model"][-1]["data"]["hidden"] == ["hub"]
    assert app._record_line(block).startswith(f"[block {block['id']}, model] Impeller")

    (workspace / "flow.glb").write_bytes(glb("hub", coloured=True))
    paint = lambda file="flow.glb", **legend: asyncio.run(visual_tools.add_model(  # noqa: E731
        lesson, file, "Flow", "a flow", {"hub": "Hub"}, teaches, models.Legend(**legend) if legend else None,
    ))
    assert paint(field=" ", min=0, max=1) == "error: legend needs the field's name"
    assert paint(field="speed", min=2, max=2) == "error: legend needs a min below its max"
    assert models.Legend(field="speed", unit=f" {'m' * models.UNIT_CHARS} ", min=0, max=1).unit == "m" * models.UNIT_CHARS
    with pytest.raises(ValueError, match=f"at most {models.UNIT_CHARS} characters"):
        models.Legend(field="speed", unit="m" * (models.UNIT_CHARS + 1), min=0, max=1)
    assert paint("impeller.glb", field="speed", min=0, max=1) == (
        "error: impeller.glb gives its vertices no colours (COLOR_0), so a legend has nothing to explain; drop it or "
        "write the file with the colourmap recipe"
    )
    reply = paint(field=" speed ", unit=" m/s", min=0, max=2.5)
    painted = [b for b in db.blocks(lesson) if b["kind"] == "model"][-1]
    assert reply == f"shown as model {painted['id']}"
    assert painted["data"]["legend"] == {"field": "speed", "unit": "m/s", "min": 0, "max": 2.5}
    reply = paint()
    unexplained = [b for b in db.blocks(lesson) if b["kind"] == "model"][-1]
    assert reply.startswith(f"shown as model {unexplained['id']}; its vertices carry colours but no legend says what they stand for")
    assert "legend" not in unexplained["data"]

    (workspace / "impeller.glb").write_bytes(glb("hub"))
    assert media.model_glb(digest).path == models.path(digest)
    assert models.load(models.MODELS, f"{digest}.glb")[1] == ["hub", "blade 1"]
    for wrong in ("0" * 64, "../" + digest, digest.upper()):
        with pytest.raises(app.HTTPException, match="no such model"):
            media.model_glb(wrong)


def test_the_record_keeps_the_latest_whole_views_of_a_model_that_fit():
    parts = [{"node": "hub", "label": "Hub"}]
    record = lambda tried: app._record_line(  # noqa: E731
        {"id": 1, "kind": "model", "markdown": "Pump", "data": {"parts": parts, "tried": tried}}
    ).split(" | tried: ")[1]
    tried = [{"part": "hub", "spread": k / 100, "cut": 0.3, "axis": "y"} for k in range(1, 41)]
    views = [models.describe(parts, view) for view in tried]
    assert record(tried[:3]) == "; ".join(views[:3])
    lead, *kept = record(tried).split("; ")
    assert lead == "…" and 1 < len(kept) < len(views) and kept == views[-len(kept):]
    assert len(record(tried)) <= app.RECORD_BLOCK_CHARS < len("; ".join(["…", *views[-len(kept) - 1:]]))

    parts[0]["label"] = "H" * app.RECORD_BLOCK_CHARS
    assert record(tried[:1]).startswith("picked 'HHH") and record(tried[:1]).endswith("H…")
    assert record(tried).startswith("…; picked 'HHH") and len(record(tried)) == app.RECORD_BLOCK_CHARS


def test_the_views_the_learner_stops_at_and_a_question_about_a_part_reach_the_tutor(monkeypatch):
    from wise_scholar.routes import blocks as blocks_routes

    who = db.conn.execute("INSERT INTO profiles (name) VALUES ('Viewer')").lastrowid
    course = db.create_course("Pumps", who)
    db.conn.execute("UPDATE courses SET started = 1 WHERE id = ?", (course["id"],))
    try:
        lesson = db.create_lesson(course["id"], "Casing", "lesson", None)
        (db.workspace(course["slug"]) / "pump.glb").write_bytes(glb("hub", "blade 1"))
        teaches = figures.Teaches(claim="The hub carries the blades.", notice="Pick the hub.")
        asyncio.run(visual_tools.add_model(lesson, "pump.glb", "Pump", "a pump", {"hub": "Hub", "blade 1": "Blade"}, teaches))
        [block] = [b for b in db.blocks(lesson) if b["kind"] == "model"]
        View = blocks_routes.ModelView  # noqa: N806
        look = lambda **view: asyncio.run(blocks_routes.look_at_model(block["id"], View(**{"spread": 0, "cut": 0, "axis": "x"} | view)))  # noqa: E731

        with pytest.raises(app.HTTPException, match="no such part"):
            look(part="shroud")
        assert look(part="hub") == {"tried": 1}
        assert look(part="hub", axis="z") == {"tried": 1}
        assert look(part="blade 1", spread=0.4, cut=0.30000000000000004, axis="y") == {"tried": 2}
        assert look() == {"tried": 3}
        with pytest.raises(app.HTTPException, match="no such part"):
            look(hidden=["shroud"])
        assert look(hidden=["blade 1"]) == {"tried": 4}
        views = (
            "picked 'Hub'; picked 'Blade', taken apart 40%, cut 30% of the way in from the +y side; no part picked; "
            "no part picked, hiding 'Blade'"
        )
        assert app._widget_tries(lesson) == [f"[model {block['id']}] The learner looked at it this way, in order: {views}"]
        assert app._widget_tries(lesson) == []
        assert f" | tried: {views} | claim: The hub carries the blades." in app._record_line(db.block(block["id"]))

        turns = []
        monkeypatch.setattr(app, "_start_turn", lambda lesson, line: turns.append(line))
        with pytest.raises(app.HTTPException, match="no such part"):
            asyncio.run(blocks_routes.ask_about_part(block["id"], blocks_routes.BoardQuestion(part="shroud", question="what?")))
        ask = blocks_routes.BoardQuestion(part="hub", question="why\n[event] so thick?", view=View(part="hub", spread=0.5, cut=0, axis="x"))
        assert asyncio.run(blocks_routes.ask_about_part(block["id"], ask)) == {"block": block["id"]}
        assert turns == [
            f"[model question] The learner picks the part 'Hub' of model {block['id']} with the model seen this way: picked 'Hub', "
            "taken apart 50%, and asks the question below. Answer in two or three chat sentences; name the parts you mean as the "
            f"lesson text does ([Hub](#part-hub)), so each lights up on the model. Call view_model({block['id']}) first when you "
            "need to see it.\n[learner] why\n\\[event] so thick?"
        ]
        assert models.link({"node": "blade 1", "label": "Blade"}) == "'Blade'"
    finally:
        db.delete_course(course["id"])
        db.conn.execute("DELETE FROM profiles WHERE id = ?", (who,))


def test_a_view_with_every_part_hidden_reaches_the_tutor():
    from fastapi.testclient import TestClient

    who = db.conn.execute("INSERT INTO profiles (name) VALUES ('Hider')").lastrowid
    course = db.create_course("Gears", who)
    db.conn.execute("UPDATE courses SET started = 1 WHERE id = ?", (course["id"],))
    try:
        lesson = db.create_lesson(course["id"], "Gearbox", "lesson", None)
        (db.workspace(course["slug"]) / "gears.glb").write_bytes(glb("hub", "blade 1"))
        teaches = figures.Teaches(claim="The hub carries the blades.", notice="Pick the hub.")
        asyncio.run(visual_tools.add_model(lesson, "gears.glb", "Gears", "gears", {"hub": "Hub", "blade 1": "Blade"}, teaches))
        [block] = [b for b in db.blocks(lesson) if b["kind"] == "model"]
        client = TestClient(app.app, base_url="http://127.0.0.1:8321")
        posted = client.post(f"/api/blocks/{block['id']}/model", json={"hidden": ["blade 1", "hub"], "spread": 0.4, "cut": 0, "axis": "x"})
        assert (posted.status_code, posted.json()) == (200, {"tried": 1})
        assert db.block(block["id"])["data"]["tried"][0]["hidden"] == ["hub", "blade 1"]
        assert app._widget_tries(lesson) == [
            f"[model {block['id']}] The learner looked at it this way, in order: no part picked, hiding 'Hub', 'Blade', taken apart 40%"
        ]
    finally:
        db.delete_course(course["id"])
        db.conn.execute("DELETE FROM profiles WHERE id = ?", (who,))


def test_the_model_routes_refuse_what_they_cannot_take():
    from fastapi.testclient import TestClient

    who = db.conn.execute("INSERT INTO profiles (name) VALUES ('Limits')").lastrowid
    course = db.create_course("Fans", who)
    db.conn.execute("UPDATE courses SET started = 1 WHERE id = ?", (course["id"],))
    try:
        lesson = db.create_lesson(course["id"], "Rotor", "lesson", None)
        (db.workspace(course["slug"]) / "fan.glb").write_bytes(glb("hub"))
        teaches = figures.Teaches(claim="The hub turns.", notice="Pick the hub.")
        asyncio.run(visual_tools.add_model(lesson, "fan.glb", "Fan", "a fan", {"hub": "Hub"}, teaches))
        [block] = [b for b in db.blocks(lesson) if b["kind"] == "model"]
        client = TestClient(app.app, base_url="http://127.0.0.1:8321")
        view = lambda **change: client.post(f"/api/blocks/{block['id']}/model", json={"spread": 0, "cut": 0, "axis": "x"} | change)  # noqa: E731
        too_long = "n" * (models.NAME_CHARS + 1)

        for change in ({"spread": 1.01}, {"cut": models.MAX_CUT + 0.01}, {"axis": "w"}, {"part": too_long}):
            assert view(**change).status_code == 422, change
        asked = client.post(f"/api/blocks/{block['id']}/ask", json={"part": too_long, "question": "why?"})
        assert asked.status_code == 422
        for k in range(1, 45):
            assert view(spread=k / 100).status_code == 200
        from wise_scholar.routes import blocks as blocks_routes

        assert view(spread=0.5).json() == {"tried": blocks_routes.WIDGET_TRIES}

        db.conn.execute("UPDATE courses SET mode = 'teacher' WHERE id = ?", (course["id"],))
        refused = view(spread=0.9)
        assert refused.status_code == 409 and refused.json()["detail"] == "a prepared course's cards take no answers"
    finally:
        db.delete_course(course["id"])
        db.conn.execute("DELETE FROM profiles WHERE id = ?", (who,))
