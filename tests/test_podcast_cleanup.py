import asyncio
import logging
import uuid

import pytest
from fastapi import BackgroundTasks
from test_bundle import places  # noqa: F401
from test_model_blocks import glb
from test_model_bundle import _import, _modelled, _show, machines  # noqa: F401

from wise_scholar import bundle, db, models, speech
from wise_scholar.routes import blocks as blocks_routes, courses as courses_routes, learner as learner_routes, sharing as sharing_routes
from wise_scholar.tools import language


@pytest.fixture(autouse=True)
def audio(tmp_path, monkeypatch):
    monkeypatch.setattr(speech, "AUDIO", tmp_path / "audio")
    monkeypatch.setattr(models, "MODELS", tmp_path / "models")
    (tmp_path / "models").mkdir()
    (tmp_path / "audio" / "podcasts").mkdir(parents=True)
    return tmp_path / "audio" / "podcasts"


def _lesson() -> int:
    who = db.conn.execute("INSERT INTO profiles (name) VALUES (?)", (f"Cast {uuid.uuid4().hex[:6]}",)).lastrowid
    learner_routes.set_mode(who, learner_routes.ProfileMode(mode="teacher"))
    return db.create_lesson(db.create_course("German B1", who)["id"], "Unit", "lesson", None)


def _cast(lesson: int, text: str = "Hallo", turns: int = 1) -> int:
    lines = [language.Line(speaker="Anna", text=text), language.Line(speaker="Ben", text="Tag")] * turns
    return db.add_block(lesson, "podcast", "Im Café", language._cast_data("de", ["Anna", "Ben"], lines, []))["id"]


def _file(audio, block: int):
    path = audio / f"{block}.opus"
    path.write_bytes(b"cast")
    return path


def _render(block: int, monkeypatch, during_tts=lambda: None, during_concat=lambda: None) -> list[str]:
    said = []

    async def tts(text, lang, voice="a"):
        said.append(text)
        during_tts()
        return speech.AUDIO / "clip.wav"

    async def concat(parts, out, gap=0.5):
        out.write_bytes(b"rendered")
        during_concat()
        return {"starts": [0.0, 1.0], "duration": 2.0}

    monkeypatch.setattr(speech, "tts", tts)
    monkeypatch.setattr(speech, "concat", concat)
    asyncio.run(language._render_cast(block))
    return said


def test_a_removed_podcast_block_takes_only_its_own_audio(audio):
    lesson = _lesson()
    gone, kept, unowned = _file(audio, _cast(lesson)), _file(audio, _cast(lesson)), _file(audio, 987654321)
    blocks_routes.remove_block(int(gone.stem))
    assert not gone.exists() and kept.exists() and unowned.exists()


def test_a_deleted_course_takes_the_audio_of_all_its_podcasts(audio):
    lesson = _lesson()
    course = db.lesson(lesson)["course_id"]
    second = db.create_lesson(course, "Unit 2", "lesson", None)
    gone = [_file(audio, _cast(lesson)), _file(audio, _cast(second))]
    kept, unowned = _file(audio, _cast(_lesson())), _file(audio, 987654321)
    courses_routes.delete_course(course)
    assert not any(f.exists() for f in gone) and kept.exists() and unowned.exists()


@pytest.mark.parametrize("disk_full", [False, True])
def test_an_upgrade_takes_the_audio_of_the_lessons_it_drops(audio, places, machines, monkeypatch, disk_full):  # noqa: F811
    def fresh() -> bytes:
        return glb("hub", "blade", uuid.uuid4().hex)

    machines("author")
    course, lessons = _modelled(fresh())
    v1 = sharing_routes.publish_version(course, sharing_routes.Publish())
    [shown] = [b for b in db.blocks(lessons["Impeller"]) if b["kind"] == "model"]
    db.delete_block(shown["id"])
    _show(lessons["Impeller"], fresh(), {"hub": "Hub"})
    v2 = sharing_routes.publish_version(course, sharing_routes.Publish())

    machines("reader")
    mine, other = (_import((places["store"] / f"{v1['hash']}.zip").read_bytes()) for _ in range(2))

    def impeller(c: int) -> int:
        return db.row("SELECT id FROM lessons WHERE course_id = ? AND title = 'Impeller'", c)["id"]

    gone, kept = _file(audio, _cast(impeller(mine))), _file(audio, _cast(impeller(other)))
    upgrade = lambda: sharing_routes.upgrade_course(mine, sharing_routes.Upgrade(hash=v2["hash"]), BackgroundTasks())  # noqa: E731
    if disk_full:
        def full(files):
            raise OSError("no space left on device")

        monkeypatch.setattr(bundle, "_write_sources", full)
        with pytest.raises(OSError, match="no space"):
            upgrade()
    else:
        upgrade()
    assert not db.block(int(gone.stem)) and not gone.exists() and kept.exists()


def test_a_cast_still_there_when_rendered_keeps_its_audio(audio, monkeypatch):
    block = _cast(_lesson())
    _render(block, monkeypatch)
    data = db.block(block)["data"]
    assert data["status"] == "ready" and data["audio"] == f"/api/audio/podcasts/{block}.opus"
    assert (audio / f"{block}.opus").read_bytes() == b"rendered"


def test_a_cast_still_there_when_its_encoding_fails_says_why(audio, monkeypatch):
    block = _cast(_lesson())

    def stopped():
        raise RuntimeError("the speech worker stopped")

    _render(block, monkeypatch, during_concat=stopped)
    data = db.block(block)["data"]
    assert (data["status"], data["error"], data["audio"]) == ("failed", "the speech worker stopped", None)


def test_a_rendering_cast_counts_its_lines_every_five(audio, monkeypatch):
    block, seen = _cast(_lesson(), turns=6), []
    _render(block, monkeypatch, during_tts=lambda: seen.append(db.block(block)["data"]["done"]))
    assert seen == [0] * 5 + [5] * 5 + [10] * 2 and db.block(block)["data"]["done"] == 12


def test_a_cast_removed_while_its_file_is_written_leaves_none(audio, monkeypatch):
    block = _cast(_lesson())
    _render(block, monkeypatch, during_concat=lambda: db.delete_block(block))
    assert not list(audio.iterdir())


def test_a_cast_removed_before_its_encoding_fails_leaves_no_file(audio, monkeypatch):
    block = _cast(_lesson())

    def stopped():
        (audio / f"{block}.opus.wav").write_bytes(b"raw")
        db.delete_block(block)
        raise RuntimeError("the speech worker stopped")

    _render(block, monkeypatch, during_concat=stopped)
    assert not list(audio.iterdir())


def test_a_removed_podcast_takes_the_wav_a_stopped_worker_left(audio):
    block = _cast(_lesson())
    (audio / f"{block}.opus.wav").write_bytes(b"raw")
    blocks_routes.remove_block(block)
    assert not list(audio.iterdir())


def test_a_render_stops_when_its_id_went_to_another_cast(audio, monkeypatch):
    lesson = _lesson()
    block = _cast(lesson)

    def replace():
        db.delete_block(block)
        assert _cast(lesson, "Neu") == block
        _file(audio, block)

    assert _render(block, monkeypatch, during_tts=replace) == ["Hallo"]
    assert (audio / f"{block}.opus").read_bytes() == b"cast" and db.block(block)["data"]["status"] == "rendering"


def test_audio_that_cannot_be_removed_does_not_fail_the_delete(audio, caplog):
    block = _cast(_lesson())
    (audio / f"{block}.opus").mkdir()
    with caplog.at_level(logging.WARNING, logger="wise_scholar.speech"):
        blocks_routes.remove_block(block)
    assert not db.block(block) and f"audio of podcast {block} not removed" in caplog.text
