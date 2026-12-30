"""A replay's practice unit whose units are all marked known: Today and the course's finish pass it by, and nothing else
about it changes."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from test_course_map import MARKED_MAP, _mark, _placed, imported  # noqa: F401

from wise_scholar import app, db, recap
from wise_scholar.routes import learner as learner_routes

EVERY_UNIT = ["Parts", "Wholes", "Scales", "Rates"]


def _next(course: int) -> str | None:
    return next((u["title"] for u in learner_routes._today_units(db.course(course)["profile_id"])), None)


def _unit(course: int, title: str) -> dict:
    return next(c for c in db.concept_view(course) if c["title"] == title)


def _open(monkeypatch, concept: int) -> int:
    monkeypatch.setattr(app, "_start_turn", lambda *a, **k: None)
    return asyncio.run(learner_routes.open_concept(concept))["id"]


def test_today_passes_by_a_practice_unit_once_every_unit_it_covers_is_known(imported):
    course = imported(MARKED_MAP)
    _mark(course, ["Parts"])
    assert _next(course) == "Wholes" and not _unit(course, "Practice 1")["nothing_left"]
    _mark(course, ["Wholes"])
    assert _next(course) == "Scales"
    _mark(course, ["Scales", "Rates"])
    assert _next(course) is None
    _mark(course, [], ["Wholes"])
    assert _next(course) == "Wholes" and not _unit(course, "Practice 1")["nothing_left"]


def test_a_replay_finishes_without_its_practice_units_once_every_unit_is_known(imported):
    course = imported(MARKED_MAP, finished=("Practice 1",))
    _mark(course, EVERY_UNIT[:-1])
    assert db.course_finished(course) is None
    _mark(course, EVERY_UNIT[-1:])
    assert db.course_finished(course) is not None
    assert [u["title"] for u in recap.story(course, "2026-11-25T12:00:00+00:00")["before"]] == EVERY_UNIT


def test_a_practice_unit_passed_by_keeps_its_row_and_is_not_known_mastered_or_placed_out(imported):
    course = imported(MARKED_MAP)
    before = _placed(course)
    _mark(course, EVERY_UNIT)
    assert _placed(course) == before
    for title in ("Practice 1", "Mixing it up"):
        unit = _unit(course, title)
        assert unit["nothing_left"]
        assert (unit["known"], unit["skipped"], unit["mastery"], unit["placed_out"]) == (0, 0, None, False)
    assert [c["known"] for c in db.concepts(course)] == [1, 1, 0, 1, 1, 0]
    with pytest.raises(ValueError, match="only a prepared course can be copied"):
        db.copy_course(course, "Ratios again")


def test_a_practice_unit_its_reader_opened_stays_next_until_it_is_finished(imported, monkeypatch):
    course = imported(MARKED_MAP)
    lesson = _open(monkeypatch, _unit(course, "Practice 1")["id"])
    _mark(course, EVERY_UNIT)
    assert _next(course) == "Practice 1" and db.course_finished(course) is None
    db.add_block(lesson, "challenge", "Mix them.", {"attempts": ["2 to 3"]})
    assert _next(course) == "Practice 1" and db.course_finished(course) is None
    db.add_block(lesson, "done", "", {})
    assert _next(course) is None and db.course_finished(course) is not None


def test_a_practice_unit_that_came_written_is_passed_by_until_its_reader_works_in_it(imported):
    course = imported(MARKED_MAP, finished=("Practice 1",))
    _mark(course, ["Parts", "Wholes"])
    assert _next(course) == "Scales"
    lesson = db.row("SELECT id FROM lessons WHERE concept_id = ?", _unit(course, "Practice 1")["id"])["id"]
    db.add_block(lesson, "challenge", "Mix them.", {"attempts": ["2 to 3"]})
    assert _next(course) == "Practice 1"


def test_a_practice_unit_that_covers_nothing_is_not_passed_by(imported):
    course = imported([("Warm-up", "practice"), ("Parts", "concept")])
    _mark(course, ["Parts"])
    assert _next(course) == "Warm-up" and db.course_finished(course) is None


def test_only_a_replays_practice_units_are_passed_by(imported):
    course = imported(MARKED_MAP)
    _mark(course, EVERY_UNIT)
    db.conn.execute("UPDATE courses SET mode = 'learner' WHERE id = ?", (course,))
    assert db.passed_by(course, db.concepts(course))[1] == set()


def test_unmarking_a_unit_takes_the_finish_of_a_replay_away(imported):
    course = imported(MARKED_MAP)
    _mark(course, EVERY_UNIT)
    assert db.course_finished(course) is not None
    _mark(course, [], ["Rates"])
    assert db.course_finished(course) is None


def test_a_replay_finished_by_marking_units_ends_with_its_last_finished_unit_or_now_without_one(imported):
    course = imported(MARKED_MAP)
    _mark(course, EVERY_UNIT)
    ended = datetime.fromisoformat(db.course_finished(course)).replace(tzinfo=timezone.utc)
    assert abs(datetime.now(timezone.utc) - ended) < timedelta(minutes=1)
    _mark(course, [], EVERY_UNIT)
    lesson = db.row("SELECT id FROM lessons WHERE concept_id = ?", _unit(course, "Parts")["id"])["id"]
    db.conn.execute("INSERT INTO blocks (lesson_id, kind, markdown, data, created) VALUES (?, 'done', '', '{}', '2026-10-05 10:00:00')", (lesson,))
    _mark(course, EVERY_UNIT)
    assert db.course_finished(course) == "2026-10-05 10:00:00"


@pytest.mark.parametrize("read", [db.concept_view, db.course_finished])
def test_what_the_reader_began_is_worked_out_once(imported, monkeypatch, read):
    course, calls, begun = imported(MARKED_MAP), [], db.begun_units
    _mark(course, EVERY_UNIT)
    monkeypatch.setattr(db, "begun_units", lambda c: calls.append(c) or begun(c))
    read(course)
    assert calls == [course]
