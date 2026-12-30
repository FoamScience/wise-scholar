import asyncio
import hashlib
import io
import json
import struct
import uuid
import zipfile
from pathlib import Path

import pytest
from fastapi import BackgroundTasks, HTTPException, UploadFile
from fastapi.testclient import TestClient
from test_bundle import places  # noqa: F401
from test_model_blocks import glb

from wise_scholar import app, bundle, db, figures, handout, hub, model_snapshot, models, tutor
from wise_scholar.routes import media
from wise_scholar.routes import sharing as sharing_routes
from wise_scholar.tools import lesson_flow

TEACHES = figures.Teaches(claim="Blades leave the hub at the eye.", notice="Pick a blade, then take the model apart.").model_dump()


@pytest.fixture
def machines(places, tmp_path, monkeypatch):  # noqa: F811
    """The author's and the reader's data/models folders, each switched to in turn as if on its own machine."""
    monkeypatch.setattr(app, "SOURCES", places["source_dir"])
    monkeypatch.setattr(app, "VERSIONS", places["store"])
    monkeypatch.setattr(tutor, "_needs_opening", lambda lesson: False)
    folders = {"author": tmp_path / "author-models", "reader": tmp_path / "reader-models"}
    return lambda who: monkeypatch.setattr(models, "MODELS", folders[who]) or folders[who]


def _show(lesson: int, raw: bytes, parts: dict[str, str]) -> dict:
    shown = [{"node": n, "label": label} for n, label in parts.items()]
    return db.add_block(lesson, "model", "Impeller", {"url": models.store(raw), "parts": shown, "alt": "an impeller", "teaches": TEACHES})


def _modelled(raw: bytes) -> tuple[int, dict[str, int]]:
    """A finished prepared course of two units, the first showing a model: the course and its lessons by title."""
    author = db.conn.execute("INSERT INTO profiles (name, mode) VALUES (?, 'teacher')", (f"Model author {uuid.uuid4().hex[:6]}",)).lastrowid
    course = db.create_course("Pumps", author)["id"]
    db.set_concepts(course, [{"title": "Pumps", "concepts": ["Impeller", "Volute"], "known": []}])
    lessons = {c["title"]: db.create_lesson(course, c["title"], "lesson", c["id"]) for c in db.concepts(course)}
    db.add_block(lessons["Impeller"], "prose", "The impeller turns.")
    _show(lessons["Impeller"], raw, {"hub": "Hub", "blade": "Blade"})
    db.add_block(lessons["Volute"], "prose", "The volute gathers the flow.")
    for lesson in lessons.values():
        assert not asyncio.run(lesson_flow.finish_lesson(lesson, "Done.")).startswith(("error", "refused"))
    return course, lessons


def _import(data: bytes) -> int:
    reader = db.conn.execute("INSERT INTO profiles (name) VALUES (?)", (f"Model reader {uuid.uuid4().hex[:6]}",)).lastrowid
    return asyncio.run(sharing_routes.import_course(reader, UploadFile(io.BytesIO(data), filename="x.zip"), BackgroundTasks()))["id"]


def _models(course: int) -> dict[str, dict]:
    return {x["title"]: b["data"] for x in db.rows("SELECT id, title FROM lessons WHERE course_id = ? AND phase = 'lesson'", course)
            for b in db.blocks(x["id"]) if b["kind"] == "model"}


def test_a_model_ships_as_an_asset_and_comes_back_on_install_upgrade_and_copy(places, machines):
    raw, volute = glb("hub", "blade"), glb("casing", "tongue")
    machines("author")
    course, lessons = _modelled(raw)
    digest = hashlib.sha256(raw).hexdigest()

    v1 = sharing_routes.publish_version(course, sharing_routes.Publish())
    data = (places["store"] / f"{v1['hash']}.zip").read_bytes()
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        assert z.read(f"assets/{digest}") == raw
        sent = json.loads(z.read("manifest.json"))
    assert [b["data"] for x in sent["lessons"] for b in x["blocks"] if b["kind"] == "model"] == [
        {"glb": digest, "parts": [{"node": "hub", "label": "Hub"}, {"node": "blade", "label": "Blade"}], "alt": "an impeller", "teaches": TEACHES}]

    reader = machines("reader")
    mine = _import(data)
    assert _models(mine) == {"Impeller": {"url": f"/api/models/{digest}.glb", "parts": [{"node": "hub", "label": "Hub"}, {"node": "blade", "label": "Blade"}],
                                          "alt": "an impeller", "teaches": TEACHES, "imported": True}}
    assert (reader / f"{digest}.glb").read_bytes() == raw

    machines("author")
    _show(lessons["Volute"], volute, {"casing": "Casing"})
    v2 = sharing_routes.publish_version(course, sharing_routes.Publish())
    machines("reader")
    done = sharing_routes.upgrade_course(mine, sharing_routes.Upgrade(hash=v2["hash"]), BackgroundTasks())["upgraded"]
    assert (done["kept"], done["restarted"]) == ([db.concepts(course)[0]["key"]], [db.concepts(course)[1]["key"]])
    assert _models(mine)["Volute"]["url"] == f"/api/models/{hashlib.sha256(volute).hexdigest()}.glb"
    assert (reader / f"{hashlib.sha256(volute).hexdigest()}.glb").read_bytes() == volute

    machines("author")
    copy = db.copy_course(course, "Pumps again")["id"]
    assert _models(copy) == _models(course) and set(_models(copy)) == {"Impeller", "Volute"}
    assert [models.path(Path(m["url"]).stem).read_bytes() for m in _models(copy).values()] == [raw, volute]


def test_an_install_that_cannot_write_its_models_adds_no_course(places, machines, monkeypatch):
    machines("author")
    course, _ = _modelled(glb("hub", "blade"))
    data = (places["store"] / f"{sharing_routes.publish_version(course, sharing_routes.Publish())['hash']}.zip").read_bytes()
    machines("reader")
    before = db.row("SELECT COUNT(*) AS n FROM courses")["n"]

    def full(raw):
        raise OSError("disk full")

    monkeypatch.setattr(models, "store", full)
    with pytest.raises(OSError):
        bundle.install(db.conn.execute("INSERT INTO profiles (name) VALUES ('Full disk')").lastrowid, *bundle.unpack(data), places["source_dir"])
    assert db.row("SELECT COUNT(*) AS n FROM courses")["n"] == before


def test_a_stored_model_is_rewritten_when_the_file_there_is_not_its_bytes(machines):
    folder, raw = machines("reader"), glb("hub")
    digest = hashlib.sha256(raw).hexdigest()
    folder.mkdir()
    models.path(digest).write_bytes(raw[:10])
    assert models.store(raw) == f"/api/models/{digest}.glb" and models.path(digest).read_bytes() == raw
    assert [p.name for p in folder.iterdir()] == [f"{digest}.glb"]


@pytest.mark.parametrize("lost", ["file gone", "no url"])
def test_a_model_whose_file_is_lost_stops_the_publish_and_its_text_is_checked_without_its_file_and_nodes(places, machines, lost):
    author = machines("author")
    course, lessons = _modelled(glb("hub", "blade"))
    manifest, assets, _ = bundle.build(course, notes="", licence="CC-BY-4.0", forkable=True, sources=[], source_dir=places["source_dir"])
    [model] = [b for x in manifest["lessons"] for b in x["blocks"] if b["kind"] == "model"]
    assert bundle.texts(manifest, assets)["block", model["key"]].split("\n") == ["Impeller", "Hub", "Blade", "an impeller", *TEACHES.values()]

    if lost == "file gone":
        (author / f"{model['data']['glb']}.glb").rename(author / "gone")
    else:
        [block] = [b for b in db.blocks(lessons["Impeller"]) if b["kind"] == "model"]
        db.set_block_data(block["id"], {k: v for k, v in block["data"].items() if k != "url"})
    with pytest.raises(bundle.Unpublishable, match="the 3D model 'Impeller' in the lesson 'Impeller' has lost its file"):
        bundle.build(course, notes="", licence="CC-BY-4.0", forkable=True, sources=[], source_dir=places["source_dir"])
    with pytest.raises(HTTPException) as refused:
        sharing_routes.publish_version(course, sharing_routes.Publish())
    assert refused.value.status_code == 409 and not db.rows("SELECT 1 FROM versions WHERE course_id = ?", course)


@pytest.mark.parametrize("wrong", ["missing", "not a glb", "no such node", "parts not labels", "a node twice", "hidden no part", "hidden every part", "hidden not a list"])
def test_a_bundle_with_a_broken_model_is_refused(places, machines, wrong):
    machines("author")
    course, _ = _modelled(glb("hub", "blade"))
    manifest, assets, _ = bundle.build(course, notes="", licence="CC-BY-4.0", forkable=True, sources=[], source_dir=places["source_dir"])
    [model] = [b["data"] for x in manifest["lessons"] for b in x["blocks"] if b["kind"] == "model"]
    if wrong == "missing":
        del assets[model["glb"]]
    elif wrong == "not a glb":
        del assets[model["glb"]]
        model["glb"] = bundle.sha(b"text")
        assets[model["glb"]] = b"text"
    elif wrong == "no such node":
        model["parts"] = [{"node": "shroud", "label": "Shroud"}]
    elif wrong == "parts not labels":
        model["parts"] = ["hub"]
    elif wrong.startswith("hidden"):
        model["hidden"] = {"hidden no part": ["shroud"], "hidden every part": ["hub", "blade"], "hidden not a list": "hub"}[wrong]
    else:
        model["parts"] = [{"node": "hub", "label": "Hub"}, {"node": "hub", "label": "Centre"}]
    with pytest.raises(ValueError):
        bundle.unpack(bundle.pack(manifest, assets)[1])
    with pytest.raises(HTTPException) as refused:
        _import(bundle.pack(manifest, assets)[1])
    assert refused.value.status_code == 422


def test_models_count_in_the_size_a_version_may_have(places, machines, monkeypatch):
    raw = glb("hub", "blade")
    machines("author")
    course, _ = _modelled(raw)
    manifest, assets, _ = bundle.build(course, notes="", licence="CC-BY-4.0", forkable=True, sources=[], source_dir=places["source_dir"])
    unpacked = len(bundle.canonical(manifest)) + sum(map(len, assets.values()))
    monkeypatch.setattr(bundle, "UNPACKED_LIMIT", unpacked - len(raw) // 2)
    with pytest.raises(HTTPException) as refused:
        sharing_routes.publish_version(course, sharing_routes.Publish())
    assert refused.value.status_code == 413 and not db.rows("SELECT 1 FROM versions WHERE course_id = ?", course)
    assert not list(places["store"].glob("*.zip"))


def _drawing(monkeypatch, *outcomes) -> list[str]:
    """_draw answers with each outcome in turn (PNG bytes, or None for a model it could not draw); returns the pictures
    asked."""
    asked, left = [], list(outcomes)

    async def draw(data: dict) -> bytes | None:
        asked.append(models.picture_name(data))
        return left.pop(0)

    monkeypatch.setattr(model_snapshot, "_draw", draw)
    monkeypatch.setattr(model_snapshot, "_undrawable", set())
    return asked


def _told(monkeypatch) -> list[tuple[int, str]]:
    heard: list[tuple[int, str]] = []
    monkeypatch.setattr(hub, "_listeners", [lambda course, event: heard.append((course, event["type"]))])
    return heard


def _handout(course: int, title: str) -> str:
    return handout.markdown(db.row("SELECT id FROM lessons WHERE course_id = ? AND title = ?", course, title)["id"], solutions=False)


def test_models_installed_or_upgraded_from_a_bundle_are_drawn_after_the_answer(places, machines, monkeypatch):
    raw, volute = glb("hub", "blade"), glb("casing", "tongue")
    machines("author")
    course, lessons = _modelled(raw)
    v1 = (places["store"] / f"{sharing_routes.publish_version(course, sharing_routes.Publish())['hash']}.zip").read_bytes()
    machines("author")
    _show(lessons["Volute"], volute, {"casing": "Casing"})
    v2 = sharing_routes.publish_version(course, sharing_routes.Publish())["hash"]

    reader = machines("reader")
    asked, heard = _drawing(monkeypatch, b"impeller png", b"volute png"), _told(monkeypatch)
    client = TestClient(app.app, base_url="http://127.0.0.1:8321")
    profile = db.conn.execute("INSERT INTO profiles (name) VALUES ('Model reader drawn')").lastrowid
    mine = client.post(f"/api/import?profile={profile}", files={"file": ("v1.zip", v1)}).json()["id"]
    digest = hashlib.sha256(raw).hexdigest()
    assert asked == [digest] and (reader / f"{digest}.png").read_bytes() == b"impeller png"
    assert "data:image/png;base64," in _handout(mine, "Impeller") and (mine, "models.drawn") in heard

    heard.clear()
    assert client.post(f"/api/courses/{mine}/upgrade", json={"hash": v2}).json()["upgraded"]["restarted"]
    assert asked == [digest, hashlib.sha256(volute).hexdigest()], "a model drawn before is not drawn again"
    assert (reader / f"{hashlib.sha256(volute).hexdigest()}.png").read_bytes() == b"volute png"
    assert (mine, "models.drawn") in heard


def test_hidden_parts_ship_with_the_model_and_its_picture_is_drawn_without_them(places, machines, monkeypatch):
    raw = glb("hub", "blade")
    machines("author")
    course, lessons = _modelled(raw)
    [block] = [b for b in db.blocks(lessons["Impeller"]) if b["kind"] == "model"]
    db.set_block_data(block["id"], {**block["data"], "hidden": ["blade"]})
    manifest, assets, _ = bundle.build(course, notes="", licence="CC-BY-4.0", forkable=True, sources=[], source_dir=places["source_dir"])
    [model] = [b for x in manifest["lessons"] for b in x["blocks"] if b["kind"] == "model"]
    assert model["data"]["hidden"] == ["blade"]
    assert bundle.texts(manifest, assets)["block", model["key"]].split("\n") == ["Impeller", "Hub", "Blade", "an impeller", *TEACHES.values()]

    reader = machines("reader")
    asked = _drawing(monkeypatch, b"open png")
    mine = _import(bundle.pack(manifest, assets)[1])
    asyncio.run(model_snapshot.draw_course(mine))
    assert _models(mine)["Impeller"]["hidden"] == ["blade"]
    assert asked == [models.picture_name(block["data"] | {"hidden": ["blade"]})]
    assert (reader / f"{asked[0]}.png").read_bytes() == b"open png" and not (reader / f"{hashlib.sha256(raw).hexdigest()}.png").exists()


LEGEND = {"field": "speed", "unit": "m/s", "min": 0.0, "max": 2.5}


def _with_legend(coloured: bool = True) -> int:
    course, lessons = _modelled(glb("hub", "blade", coloured=coloured))
    [block] = [b for b in db.blocks(lessons["Impeller"]) if b["kind"] == "model"]
    db.set_block_data(block["id"], {**block["data"], "legend": LEGEND})
    return course


def _built(places, course: int, edits=()) -> tuple[dict, dict, dict, list[int]]:
    """The course's manifest and assets with the edits made, its one model's block and the ids of the stale edits."""
    manifest, assets, stale = bundle.build(
        course, notes="", licence="CC-BY-4.0", forkable=True, sources=[], source_dir=places["source_dir"], edits=edits)
    [model] = [b for x in manifest["lessons"] for b in x["blocks"] if b["kind"] == "model"]
    return manifest, assets, model, stale


def test_a_legend_ships_with_the_model_and_comes_back_on_install(places, machines):
    machines("author")
    manifest, assets, model, _ = _built(places, _with_legend())
    assert model["data"]["legend"] == LEGEND
    machines("reader")
    assert _models(_import(bundle.pack(manifest, assets)[1]))["Impeller"]["legend"] == LEGEND


@pytest.mark.parametrize("wrong", [
    None, "speed", {**LEGEND, "field": " "}, {**LEGEND, "unit": "m" * 17}, {**LEGEND, "min": 2.5}, {**LEGEND, "max": "high"}, {"field": "speed"},
    {**LEGEND, "min": float("nan")}, {**LEGEND, "max": float("nan")}, {**LEGEND, "min": float("-inf")}, {**LEGEND, "max": float("inf")},
])
def test_a_bundle_with_a_broken_legend_is_refused(places, machines, wrong):
    machines("author")
    manifest, assets, model, _ = _built(places, _with_legend())
    model["data"]["legend"] = wrong
    with pytest.raises(HTTPException) as refused:
        _import(bundle.pack(manifest, assets)[1])
    assert refused.value.status_code == 422


def test_a_bundle_with_a_legend_for_a_model_without_colours_is_refused(places, machines):
    machines("author")
    manifest, assets, _, _ = _built(places, _with_legend(coloured=False))
    with pytest.raises(ValueError, match="legend but its vertices have no colours"):
        bundle.unpack(bundle.pack(manifest, assets)[1])


@pytest.mark.parametrize("primitive", [{"attributes": {}}, {"attributes": None}, None])
def test_a_file_with_malformed_primitives_has_no_colours(primitive):
    body = json.dumps({"asset": {"version": "2.0"}, "meshes": [{"primitives": [primitive]}]}).encode()
    body += b" " * (-len(body) % 4)
    raw = struct.pack("<4sII", b"glTF", 2, 20 + len(body)) + struct.pack("<I4s", len(body), b"JSON") + body
    assert not bundle._coloured(raw)


@pytest.mark.parametrize("old, new, legend", [
    ("m/s", "km/h", {**LEGEND, "unit": "km/h"}), ("speed", "", None), ("m/s", "metres per second", None),
])
def test_an_accepted_edit_is_always_made_and_a_legend_it_breaks_is_left_out(places, machines, old, new, legend):
    machines("author")
    course = _with_legend()
    key = _built(places, course)[2]["key"]
    db.conn.execute("UPDATE blocks SET markdown = 'Impeller, speed in m/s' WHERE key = ?", (key,))
    manifest, assets, model, stale = _built(places, course, [{"id": 1, "target": "block", "ref": key, "old": old, "new": new}])
    assert (stale, model["markdown"], model["data"].get("legend")) == ([], "Impeller, speed in m/s".replace(old, new), legend)
    machines("reader")
    assert _models(_import(bundle.pack(manifest, assets)[1]))["Impeller"].get("legend") == legend


def test_a_model_not_drawn_at_install_keeps_its_alt_text_until_first_asked_for(places, machines, monkeypatch):
    raw = glb("hub", "blade")
    machines("author")
    course, _ = _modelled(raw)
    data = (places["store"] / f"{sharing_routes.publish_version(course, sharing_routes.Publish())['hash']}.zip").read_bytes()
    reader = machines("reader")
    asked, heard = _drawing(monkeypatch, None, b"later"), _told(monkeypatch)
    profile = db.conn.execute("INSERT INTO profiles (name) VALUES ('Model reader later')").lastrowid
    mine = TestClient(app.app, base_url="http://127.0.0.1:8321").post(f"/api/import?profile={profile}", files={"file": ("v.zip", data)}).json()["id"]
    digest = hashlib.sha256(raw).hexdigest()
    assert asked == [digest] and not (reader / f"{digest}.png").exists() and (mine, "models.drawn") not in heard
    assert "an impeller\n*Impeller*" in _handout(mine, "Impeller") and "data:image/png" not in _handout(mine, "Impeller")

    [shown] = db.rows("SELECT b.id FROM blocks b JOIN lessons l ON l.id = b.lesson_id WHERE l.course_id = ? AND b.kind = 'model'", mine)
    assert asyncio.run(media.model_png(shown["id"])).path.read_bytes() == b"later"
    assert "data:image/png;base64," in _handout(mine, "Impeller") and asked == [digest, digest]


def test_a_model_that_did_not_draw_is_not_tried_again_by_a_later_install(places, machines, monkeypatch):
    raw = glb("hub", "blade")
    machines("author")
    course, _ = _modelled(raw)
    data = (places["store"] / f"{sharing_routes.publish_version(course, sharing_routes.Publish())['hash']}.zip").read_bytes()
    machines("reader")
    asked = _drawing(monkeypatch, None)
    client = TestClient(app.app, base_url="http://127.0.0.1:8321")
    for n in range(2):
        profile = db.conn.execute("INSERT INTO profiles (name) VALUES (?)", (f"Model reader undrawable {n}",)).lastrowid
        assert client.post(f"/api/import?profile={profile}", files={"file": ("v.zip", data)}).status_code == 200
    assert asked == [hashlib.sha256(raw).hexdigest()]


def test_a_model_whose_url_names_no_stored_model_is_not_drawn(places, machines, monkeypatch):
    machines("reader")
    asked = _drawing(monkeypatch)
    who = db.conn.execute("INSERT INTO profiles (name) VALUES ('Model reader odd url')").lastrowid
    course = db.create_course("Odd", who)["id"]
    lesson = db.create_lesson(course, "Odd", "lesson")
    for url in ("/api/models/../../etc/passwd.glb", "/api/models/ABC.glb", "/elsewhere/x.glb"):
        db.add_block(lesson, "model", "Odd", {"url": url, "parts": [], "alt": "odd"})
    asyncio.run(model_snapshot.draw_course(course))
    assert asked == []
