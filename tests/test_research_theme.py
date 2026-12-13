import asyncio
import uuid

import numpy as np
import pytest

from wise_scholar import coherence, db
from wise_scholar.routes import courses as courses_routes

WETTING = (
    "Wetting of rough walls: contact angle hysteresis, droplet spreading and the Wenzel and Cassie states of a liquid "
    "on a textured solid surface, simulated with smoothed particle hydrodynamics and compared with experiments."
)
PAPERS = {
    "wenzel.pdf": f"{WETTING} We vary the roughness factor of the wall.",
    "cassie.pdf": f"{WETTING} Air trapped under the droplet lowers the contact angle hysteresis.",
    "spreading.pdf": f"{WETTING} Spreading speed follows Tanner's law on the smooth wall.",
    "pillars.pdf": f"{WETTING} Pillar spacing decides between the Wenzel and Cassie states.",
    "film.pdf": f"{WETTING} A thin film forms ahead of the contact line on the textured wall.",
}
PLANTED = (
    "Monetary policy transmission in small open economies: a structural vector autoregression on quarterly inflation, "
    "exchange rate pass-through and central bank credibility under inflation targeting."
)


@pytest.fixture
def learner():
    who = db.conn.execute("INSERT INTO profiles (name) VALUES (?)", (f"Reader {uuid.uuid4().hex[:6]}",)).lastrowid
    made = []
    yield who, made
    for course_id in made:
        db.delete_course(course_id)
    db.conn.execute("DELETE FROM profiles WHERE id = ?", (who,))


def _course(who: int, made: list, kind: str, papers: dict[str, str]) -> tuple[int, dict[str, int]]:
    course = asyncio.run(courses_routes.create_course(courses_routes.NewCourse(topic="Wetting of rough walls", profile_id=who, kind=kind)))
    made.append(course["id"])
    ids = {}
    for name, text in papers.items():
        source = db.add_source(course["id"], name, len(text))
        db.finish_source(source["id"], [(f"{name} · page 1", text)])
        ids[name] = source["id"]
    return course["id"], ids


def test_a_planted_paper_is_named_off_the_theme(learner):
    who, made = learner
    course_id, ids = _course(who, made, "research", PAPERS | {"inflation.pdf": PLANTED})
    assert courses_routes.off_theme_sources(course_id) == [ids["inflation.pdf"]]


def test_papers_on_one_theme_are_not_flagged(learner):
    who, made = learner
    course_id, _ = _course(who, made, "research", PAPERS)
    assert courses_routes.off_theme_sources(course_id) == []


def test_the_theme_route_answers_nothing_for_a_topic_and_404_for_an_unknown_course(learner):
    from fastapi.testclient import TestClient

    from wise_scholar import app

    client = TestClient(app.app, base_url="https://127.0.0.1:8321")
    who, made = learner
    course_id, _ = _course(who, made, "topic", PAPERS | {"inflation.pdf": PLANTED})
    answer = client.get(f"/api/courses/{course_id}/sources/theme")
    assert answer.status_code == 200 and answer.json() == []
    assert client.get(f"/api/courses/{course_id + 1000}/sources/theme").status_code == 404


def test_without_the_search_model_nothing_is_checked(learner, monkeypatch):
    who, made = learner
    course_id, _ = _course(who, made, "research", PAPERS | {"inflation.pdf": PLANTED})
    monkeypatch.setattr(coherence.search, "available", lambda: False)
    assert courses_routes.off_theme_sources(course_id) is None


def test_two_papers_have_no_odd_one():
    assert coherence.far(np.eye(2)) == []
    assert coherence.far(np.array([[1.0, 0, 0], [0.99, 0.14, 0], [0, 0, 1.0]])) == [2]


def test_identical_papers_have_no_odd_one():
    assert coherence.far(np.tile([1.0, 0, 0], (4, 1))) == []


def test_the_odd_ones_out_among_four_and_six():
    theme, off, other = [1.0, 0, 0, 0], [0, 0, 1.0, 0], [0, 0, 0, 1.0]
    assert coherence.far(np.array([theme, theme, off, theme])) == [2]
    assert coherence.far(np.array([theme, off, theme, theme, other, theme])) == [1, 4]
