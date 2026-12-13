import asyncio
import os
import tempfile
import uuid

os.environ.setdefault("WISE_SCHOLAR_DB", os.path.join(tempfile.mkdtemp(), "test.db"))

import pytest  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from wise_scholar import app as application, db  # noqa: E402
from wise_scholar.routes import courses as courses_routes, learner as learner_routes, sharing as sharing_routes  # noqa: E402


@pytest.fixture
def learner():
    who = db.conn.execute("INSERT INTO profiles (name) VALUES (?)", (f"Reader {uuid.uuid4().hex[:6]}",)).lastrowid
    made = []
    yield who, made
    for course_id in made:
        db.delete_course(course_id)
    db.conn.execute("DELETE FROM profiles WHERE id = ?", (who,))


@pytest.fixture
def stored(monkeypatch, tmp_path):
    monkeypatch.setattr(application, "SOURCES", tmp_path)

    async def nothing(*args):
        pass

    monkeypatch.setattr(courses_routes, "_process_source", nothing)


def _create(who: int, made: list, kind: str = "topic") -> dict:
    course = asyncio.run(courses_routes.create_course(courses_routes.NewCourse(topic="Wetting of rough walls", profile_id=who, kind=kind)))
    made.append(course["id"])
    return course


def test_a_course_is_on_a_topic_unless_made_from_papers(learner):
    who, made = learner
    assert "kind" in {c["name"] for c in db.rows("PRAGMA table_info(courses)")}
    assert db.row("PRAGMA user_version")["user_version"] == len(db.MIGRATIONS)
    assert _create(who, made)["kind"] == "topic"
    research = _create(who, made, "research")
    assert research["kind"] == "research"
    copy = db.copy_course(research["id"], "Copy")
    made.append(copy["id"])
    assert copy["kind"] == "research"


def test_research_courses_are_made_in_learner_mode_only(learner):
    who, made = learner
    learner_routes.set_mode(who, learner_routes.ProfileMode(mode="teacher"))
    with pytest.raises(HTTPException) as refused:
        _create(who, made, "research")
    assert refused.value.status_code == 422
    assert _create(who, made)["kind"] == "topic"


def test_a_research_course_takes_more_files_than_a_course_on_a_topic(learner, stored):
    who, made = learner
    topic, research = _create(who, made)["id"], _create(who, made, "research")["id"]

    async def fill():
        for n in range(20):
            courses_routes._store_source(topic, f"{n}.txt", b"x")
        with pytest.raises(HTTPException, match="at most 20 files"):
            courses_routes._store_source(topic, "over.txt", b"x")
        for n in range(30):
            courses_routes._store_source(research, f"{n}.txt", b"x")
        with pytest.raises(HTTPException, match="at most 30 files"):
            courses_routes._store_source(research, "over.txt", b"x")

    asyncio.run(fill())


def test_a_research_course_holds_600_mb_of_files(learner, stored, monkeypatch):
    who, made = learner
    topic, research = _create(who, made)["id"], _create(who, made, "research")["id"]
    assert application.SOURCE_LIMITS["research"][1] == 600 * 1024 * 1024
    assert courses_routes.room_full(*application.SOURCE_LIMITS["research"])[1] == "a course holds at most 600 MB of files"
    monkeypatch.setitem(application.SOURCE_LIMITS, "topic", (20, 10))
    monkeypatch.setitem(application.SOURCE_LIMITS, "research", (30, 30))

    async def fill():
        courses_routes._store_source(topic, "a.txt", b"12345678")
        with pytest.raises(HTTPException) as refused:
            courses_routes._store_source(topic, "b.txt", b"12345")
        assert refused.value.status_code == 413
        courses_routes._store_source(research, "a.txt", b"x" * 20)
        courses_routes._store_source(research, "b.txt", b"x" * 10)
        with pytest.raises(HTTPException) as refused:
            courses_routes._store_source(research, "c.txt", b"x")
        assert refused.value.status_code == 413

    asyncio.run(fill())


def test_an_upload_past_a_research_course_limits_is_refused(learner, stored, monkeypatch):
    who, made = learner
    full, roomy = _create(who, made, "research")["id"], _create(who, made, "research")["id"]
    for n in range(30):
        db.add_source(full, f"{n}.pdf", 1)
    client = TestClient(application.app, base_url="http://127.0.0.1:8321", raise_server_exceptions=False)
    refused = client.post(f"/api/courses/{full}/sources", files={"file": ("over.pdf", b"x")})
    assert refused.status_code == 409 and refused.json()["detail"] == "a course holds at most 30 files"
    monkeypatch.setitem(application.SOURCE_LIMITS, "research", (30, 30))
    assert client.post(f"/api/courses/{roomy}/sources", files={"file": ("a.pdf", b"x" * 30)}).status_code == 200
    refused = client.post(f"/api/courses/{roomy}/sources", files={"file": ("b.pdf", b"x")})
    assert refused.status_code == 413


def test_the_tutor_is_told_of_every_paper_a_research_course_holds(learner):
    who, made = learner

    def told(kind: str) -> int:
        course = _create(who, made, kind)["id"]
        for n in range(25):
            db.add_source(course, f"paper-{n}.pdf", 1)
        interview = db.lesson(db.row("SELECT id FROM lessons WHERE course_id = ?", course)["id"])
        line = next(k for k in application._known_lines(interview) if "paper-0.pdf" in k)
        return line.count("paper-")

    assert told("research") == 25
    assert told("topic") == 20


def test_a_research_course_is_never_published(learner):
    who, made = learner
    research = _create(who, made, "research")["id"]
    for refuse in (
        lambda: sharing_routes.publish_preview(research),
        lambda: sharing_routes.publish_version(research, sharing_routes.Publish()),
        lambda: asyncio.run(sharing_routes.start_publish_check(research)),
    ):
        with pytest.raises(HTTPException) as refused:
            refuse()
        assert refused.value.status_code == 409 and "papers" in refused.value.detail
