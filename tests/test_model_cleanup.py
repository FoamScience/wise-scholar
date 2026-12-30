import logging
import threading
import uuid
from pathlib import Path

import pytest
from fastapi import BackgroundTasks
from test_bundle import places  # noqa: F401
from test_model_blocks import glb
from test_model_bundle import TEACHES, _import, _modelled, _models, _show, machines  # noqa: F401

from wise_scholar import db, models
from wise_scholar.routes import blocks as blocks_routes, courses as courses_routes, learner as learner_routes, sharing as sharing_routes


def _files(url: str) -> list[Path]:
    """The model's GLB and its picture, drawn here as a stand-in."""
    glb_file = models.path(Path(url).stem)
    glb_file.with_suffix(".png").write_bytes(b"picture")
    return [glb_file, glb_file.with_suffix(".png")]


def _unique() -> bytes:
    """A model no other test shows: blocks of every test share one database, and the files go by what blocks name."""
    return glb("hub", "blade", uuid.uuid4().hex)


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(models, "MODELS", tmp_path)


def _lesson(mode: str = "learner") -> int:
    who = db.conn.execute("INSERT INTO profiles (name) VALUES (?)", (f"Model {mode} {uuid.uuid4().hex[:6]}",)).lastrowid
    learner_routes.set_mode(who, learner_routes.ProfileMode(mode=mode))
    return db.create_lesson(db.create_course("Pumps", who)["id"], "Impeller", "lesson", None)


def test_a_removed_block_takes_its_model_only_when_no_other_block_shows_it(folder):
    raw = _unique()
    shown, again, elsewhere = _show(_lesson("teacher"), raw, {"hub": "Hub"}), _show(_lesson("teacher"), raw, {"hub": "Hub"}), _show(_lesson(), raw, {"blade": "Blade"})
    files = _files(shown["data"]["url"])

    blocks_routes.remove_block(shown["id"])
    blocks_routes.remove_block(again["id"])
    assert all(f.exists() for f in files)
    db.delete_block(elsewhere["id"])
    models.remove_unnamed({elsewhere["data"]["url"]})
    assert not any(f.exists() for f in files)


def test_a_picture_goes_with_the_last_block_hiding_the_same_parts(folder):
    raw = _unique()
    whole, opened, twin = (_show(_lesson("teacher"), raw, {"hub": "Hub", "blade": "Blade"}) for _ in range(3))
    for block in (opened, twin):
        block["data"] = db.set_block_data(block["id"], {**block["data"], "hidden": ["blade"]})["data"]
    glb_file, whole_png = _files(whole["data"]["url"])
    open_png = models.MODELS / f"{models.picture_name(opened['data'])}.png"
    open_png.write_bytes(b"open")

    blocks_routes.remove_block(opened["id"])
    assert open_png.exists()
    blocks_routes.remove_block(twin["id"])
    assert not open_png.exists() and whole_png.exists() and glb_file.exists()
    open_png.write_bytes(b"left")
    blocks_routes.remove_block(whole["id"])
    assert not list(models.MODELS.iterdir())


def test_a_model_shown_while_a_cleanup_runs_keeps_its_file(folder, monkeypatch):
    raw = _unique()
    files = _files(models.store(raw))
    store, cleanups = models.store, []

    def store_then_clean(raw: bytes) -> str:
        """The file is on disk already, so store writes nothing; a delete's cleanup comes in before the block is added."""
        url = store(raw)
        cleanups.append(threading.Thread(target=models.remove_unnamed, args=({url},)))
        cleanups[0].start()
        cleanups[0].join(0.5)
        return url

    monkeypatch.setattr(models, "store", store_then_clean)
    block = models.add(_lesson(), "Impeller", raw, {"parts": [{"node": "hub", "label": "Hub"}], "alt": "an impeller", "teaches": TEACHES})
    cleanups[0].join()
    assert block["data"]["url"] == f"/api/models/{files[0].stem}.glb" and all(f.exists() for f in files)


def test_a_cleanup_that_fails_leaves_the_delete_done_and_no_transaction_open(folder, caplog):
    url = models.store(_unique())
    stuck = models.path(Path(url).stem).with_suffix(".png")
    stuck.mkdir()
    with caplog.at_level(logging.WARNING, logger="wise_scholar.models"):
        models.remove_unnamed({url})
    assert not models.path(Path(url).stem).exists() and stuck.is_dir()
    assert not db.conn.in_transaction and f"model files of {url} not removed" in caplog.text


def test_a_deleted_course_leaves_the_models_its_copy_still_shows(folder):
    course, _ = _modelled(_unique())
    copy = db.copy_course(course, "Pumps copied")["id"]
    [url] = {m["url"] for m in _models(copy).values()}
    files = _files(url)

    courses_routes.delete_course(course)
    assert all(f.exists() for f in files)
    courses_routes.delete_course(copy)
    assert not any(f.exists() for f in files)


def test_an_upgrade_that_drops_a_model_removes_it_once_no_course_shows_it(places, machines):  # noqa: F811
    old, new = _unique(), _unique()
    machines("author")
    course, lessons = _modelled(old)
    v1 = sharing_routes.publish_version(course, sharing_routes.Publish())
    [shown] = [b for b in db.blocks(lessons["Impeller"]) if b["kind"] == "model"]
    db.delete_block(shown["id"])
    _show(lessons["Impeller"], new, {"hub": "Hub"})
    v2 = sharing_routes.publish_version(course, sharing_routes.Publish())

    machines("reader")
    first, second = (_import((places["store"] / f"{v1['hash']}.zip").read_bytes()) for _ in range(2))
    files = _files(_models(first)["Impeller"]["url"])
    done = sharing_routes.upgrade_course(first, sharing_routes.Upgrade(hash=v2["hash"]), BackgroundTasks())["upgraded"]
    assert done["restarted"] == [db.concepts(course)[0]["key"]]
    assert all(f.exists() for f in files) and models.path(Path(_models(first)["Impeller"]["url"]).stem).exists()

    sharing_routes.upgrade_course(second, sharing_routes.Upgrade(hash=v2["hash"]), BackgroundTasks())
    assert not any(f.exists() for f in files) and models.path(Path(_models(second)["Impeller"]["url"]).stem).exists()
