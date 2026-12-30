"""What db.copy_course writes: the columns a copy takes along, and no id of the original in its block data."""
import asyncio
import os
import tempfile

os.environ.setdefault("WISE_SCHOLAR_DB", os.path.join(tempfile.mkdtemp(), "test.db"))

import pytest  # noqa: E402

from wise_scholar import app, db  # noqa: E402
from wise_scholar.routes import courses as courses_routes  # noqa: E402
from wise_scholar.tools import quizzes as quiz_tools  # noqa: E402


def _prepared(name: str, topic: str) -> tuple[int, int]:
    who = db.conn.execute("INSERT INTO profiles (name, mode) VALUES (?, 'teacher')", (name,)).lastrowid
    course = db.create_course(topic, who)["id"]
    db.set_concepts(course, [{"title": "Gears", "concepts": ["Ratios", "Trains"], "known": []}])
    return course, db.create_lesson(course, "Ratios", "lesson", db.concepts(course)[0]["id"])


def _duplicate(course: int, tmp_path, monkeypatch) -> int:
    monkeypatch.setattr(app, "SOURCES", tmp_path / "sources")
    monkeypatch.setattr(db, "WORKSPACE", tmp_path / "workspace")
    return courses_routes.duplicate_course(course)["id"]


def test_a_duplicated_prepared_course_keeps_its_unwritten_units(tmp_path, monkeypatch):
    course, _ = _prepared("Unwritten copier", "Gears unwritten")
    later = db.concepts(course)[1]["id"]
    db.conn.execute("UPDATE concepts SET unwritten = 1 WHERE id = ?", (later,))
    copy = _duplicate(course, tmp_path, monkeypatch)
    assert [c["unwritten"] for c in db.concepts(copy)] == [0, 1]


@pytest.mark.parametrize("mode", ["learner", "replay"])
def test_a_learners_course_or_a_replay_is_not_copied(mode):
    course, _ = _prepared(f"Refused {mode}", f"Gears refused {mode}")
    db.conn.execute("UPDATE courses SET mode = ? WHERE id = ?", (mode, course))
    before = db.row("SELECT COUNT(*) AS n FROM courses")["n"]
    with pytest.raises(ValueError, match="only a prepared course can be copied"):
        db.copy_course(course, f"Gears refused {mode} (2)")
    assert db.row("SELECT COUNT(*) AS n FROM courses")["n"] == before


def test_a_duplicated_quiz_card_keeps_the_beliefs_behind_its_wrong_options(tmp_path, monkeypatch):
    course, lesson = _prepared("Belief copier", "Gears believed")
    asyncio.run(quiz_tools.pose_quiz(
        lesson, "Driver 10 teeth, driven 20: ratio?", "choice", "2", "Teeth over teeth.", options=["2", "0.5"],
        misconceptions={"0.5": "the driver goes on top"},
    ))
    copy = _duplicate(course, tmp_path, monkeypatch)
    card = db.row("SELECT id FROM cards WHERE course_id = ?", copy)["id"]
    assert db.card(card)["misconceptions"] == {"0.5": "the driver goes on top"}


def _board_doc(*ids: str) -> dict:
    return {"schema": 2, "page": [1600, 1000], "pages": 1, "elements": [{"id": i, "kind": "eq", "page": 0, "alt": "x=1"} for i in ids]}


def _linked(topic: str) -> tuple[int, dict[str, int]]:
    """A prepared course whose first lesson holds a board answered on #eq2 and `answer`, a plot, a board with no data
    and a podcast (which no copy takes), and whose second lesson links the first's board and plot; returns the course and
    the blocks by name."""
    who = db.conn.execute("INSERT INTO profiles (name, mode) VALUES ('Link copier', 'teacher')").lastrowid
    course = db.create_course(topic, who)["id"]
    db.set_concepts(course, [{"title": "Squares", "concepts": ["Pythagoras", "Triples"], "known": []}])
    first, second = (db.create_lesson(course, c["title"], "lesson", c["id"]) for c in db.concepts(course)[:2])
    b = {"prose": db.add_block(first, "prose", "", {})["id"]}
    answered = {"script": 'board "B"\n', "doc": _board_doc("sum", "#eq1", "#eq2", "answer"),
                "unanswered": {"script": 'board "B"\n', "doc": _board_doc("sum", "#eq1")}}
    b["board"] = db.add_block(first, "board", "", answered)["id"]
    b["plot"] = db.add_block(first, "plot", "", {"spec": {}, "alt": "a curve"})["id"]
    b["empty"] = db.add_block(first, "board", "", {})["id"]
    b["podcast"] = db.add_block(first, "podcast", "", {})["id"]
    b["later"] = db.add_block(second, "prose", f"[the sum again](#board-{b['board']}-sum) by [the peak](#plot-{b['plot']}-x=1).", {})["id"]
    db.conn.execute("UPDATE blocks SET markdown = ? WHERE id = ?", (_links(b), b["prose"]))
    return course, b


def _links(b: dict[str, int]) -> str:
    return (f"[the sum](#board-{b['board']}-sum.sq), [the first](#board-{b['board']}-%23eq1), [the answer](#board-{b['board']}-%23eq2), "
            f"[the result](#board-{b['board']}-answer), [the peak](#plot-{b['plot']}-x=3.2), [blank](#board-{b['empty']}-sum), "
            f"[the episode](#plot-{b['podcast']}-x=1), [elsewhere](#board-{10**9}-sum).")


def _copied(copy: int) -> dict[str, int]:
    """The copy's blocks, named as the original's are in _linked."""
    rows = db.rows("SELECT b.id, b.kind FROM blocks b JOIN lessons l ON l.id = b.lesson_id WHERE l.course_id = ? ORDER BY l.id, b.position", copy)
    prose, later = (r["id"] for r in rows if r["kind"] == "prose")
    board, empty = (r["id"] for r in rows if r["kind"] == "board")
    return {"prose": prose, "later": later, "board": board, "empty": empty, "plot": next(r["id"] for r in rows if r["kind"] == "plot")}


def _text(block: int) -> str:
    return db.row("SELECT markdown FROM blocks WHERE id = ?", block)["markdown"]


def test_a_copy_points_the_links_to_its_boards_and_plots_at_its_own_blocks_across_its_lessons():
    course, old = _linked("Links copied prepared")
    new = _copied(db.copy_course(course, "Links copied prepared (2)")["id"])
    assert new["board"] != old["board"] and new["plot"] != old["plot"]
    assert _text(new["prose"]) == _links(new | {"podcast": old["podcast"]}).replace(f"#board-{new['empty']}-", f"#board-{old['empty']}-")
    assert _text(new["later"]) == f"[the sum again](#board-{new['board']}-sum) by [the peak](#plot-{new['plot']}-x=1)."
