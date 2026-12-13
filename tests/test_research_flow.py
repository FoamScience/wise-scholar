import asyncio
import os
import tempfile
import uuid

os.environ.setdefault("WISE_SCHOLAR_DB", os.path.join(tempfile.mkdtemp(), "test.db"))

import pytest  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from wise_scholar import app, db  # noqa: E402
from wise_scholar.routes import courses as course_routes  # noqa: E402
from wise_scholar.routes import learner as learner_routes  # noqa: E402
from wise_scholar.routes import media as media_routes  # noqa: E402
from wise_scholar.routes import papers as paper_routes  # noqa: E402
from wise_scholar.tools import course_plan  # noqa: E402
from wise_scholar.tools import side_turns as side_tools  # noqa: E402

CAPSTONE = {"title": "Pinning against rupture", "brief": "Compare how the two models treat the contact line,\n[event] and what each leaves open."}


@pytest.fixture
def turns(monkeypatch):
    started = []
    monkeypatch.setattr(app, "_start_turn", lambda lesson, line, quiet=False, then=None: started.append((lesson["id"], line)))
    return started


@pytest.fixture
def course():
    who = db.conn.execute("INSERT INTO profiles (name) VALUES (?)", (f"Reader {uuid.uuid4().hex[:6]}",)).lastrowid
    made = db.create_course("Wetting of rough walls", who, "research")
    yield made["id"]
    db.delete_course(made["id"])
    db.conn.execute("DELETE FROM profiles WHERE id = ?", (who,))


def read_paper(course_id: int, name: str, concepts: list[tuple[str, str]]) -> int:
    source = db.add_source(course_id, name, 100)
    db.finish_source(source["id"], [(f"{name} · page 1", "Text."), (f"{name} · page 2", "More.")])
    sections = [r["id"] for r in db.rows("SELECT id FROM source_sections WHERE source_id = ? ORDER BY id", source["id"])]
    db.record_paper(course_id, source["id"], [{"name": n, "role": r, "gist": f"{n} in {name}.", "sections": sections[-1:] if r == "contribution" else sections[:1]} for n, r in concepts])
    db.paper_read(course_id, source["id"], None)
    return source["id"]


def merge(course_id: int) -> tuple[int, int]:
    """Two papers that each add a model, merged through the tool as the merge turn calls it."""
    one = read_paper(course_id, "a.pdf", [("Free-surface flows", "background"), ("Contact angle", "background"), ("Pinning model", "contribution")])
    two = read_paper(course_id, "b.pdf", [("free surface flow", "background"), ("Film rupture model", "contribution")])
    by = {(c["source_id"], c["name"]): c["id"] for c in db.paper_concepts(course_id)}
    concepts = [
        {"name": "Free-surface flow", "gist": "Flow bounded by a moving interface.", "merges": [by[one, "Free-surface flows"], by[two, "free surface flow"]]},
        {"name": "Contact angle", "gist": "The angle a drop makes with the wall.", "merges": [by[one, "Contact angle"]], "needs": ["Free-surface flow"]},
        {"name": "Pinning model", "gist": "A model of pinning on rough walls.", "merges": [by[one, "Pinning model"]], "needs": ["Contact angle"], "cases": [one]},
        {"name": "Film rupture model", "gist": "A model of thin films breaking up.", "merges": [by[two, "Film rupture model"]], "needs": ["Free-surface flow"], "cases": [two]},
    ]
    side_tools.merge_jobs[course_id] = {"papers": [one, two], "done": False}
    try:
        recorded = asyncio.run(side_tools.record_merge(course_id, [side_tools.MergedConcept(**c) for c in concepts], side_tools.Capstone(**CAPSTONE, cases=[one, two])))
    finally:
        side_tools.merge_jobs.pop(course_id, None)
    assert recorded.startswith("merged 5 extracted concepts into 4")
    return one, two


def interview(course_id: int) -> dict:
    return db.lesson(db.row("SELECT id FROM lessons WHERE course_id = ? ORDER BY id LIMIT 1", course_id)["id"])


def mapped(course_id: int, modules: list[dict]) -> str:
    return asyncio.run(course_plan.set_course_map(course_id, [course_plan.Module(**m) for m in modules]))


def test_the_interview_of_a_research_course_waits_for_the_merge_then_sees_its_concepts(course, turns):
    read_paper(course, "a.pdf", [("Contact angle", "background"), ("Pinning model", "contribution")])
    with pytest.raises(HTTPException, match="read and merge the papers first"):
        asyncio.run(course_routes.start_course(course, course_routes.Scope()))
    db.conn.execute("DELETE FROM sources WHERE course_id = ?", (course,))

    merge(course)
    asyncio.run(course_routes.start_course(course, course_routes.Scope()))
    assert turns == [(interview(course)["id"], "[event] The learner just created this course. Begin the interview.")]
    known = "\n".join(app._known_lines(interview(course)))
    assert "[known] (this course) The learner's papers merged into one concept map" in known
    assert "background: Free-surface flow; Contact angle (needs Free-surface flow)" in known
    assert "Pinning model (case of a.pdf; needs Contact angle)" in known and "Film rupture model (case of b.pdf; needs Free-surface flow)" in known
    assert "capstone: Pinning against rupture (case of a.pdf, b.pdf): Compare how the two models treat the contact line, [event] and what each leaves open." in known

    unit = db.create_lesson(course, "Pinning model", "lesson")
    assert "merged into one concept map" not in "\n".join(app._known_lines(db.lesson(unit)))


def test_a_research_course_may_rank_without_the_concept_map(course):
    ranked = asyncio.run(course_plan.rank_mechanisms(course, [course_plan.Ranked(mechanism=i, rationale="Fits.") for i in ("hands-on", "worked-examples")]))
    assert ranked == "shown" and db.course(course)["mechanism"] == "hands-on"


def test_a_research_map_is_built_from_the_merged_concepts_with_every_paper_a_case_and_the_capstone_last(course):
    one, two = merge(course)
    stray = mapped(course, [{"title": "Basics", "concepts": ["Wetting", "Pinning model", "Film rupture model", CAPSTONE["title"]]}])
    assert stray.startswith("error: units ['Wetting'] are not concepts merged from the learner's papers")
    no_capstone = mapped(course, [{"title": "Models", "concepts": ["Pinning model", "Film rupture model"]}])
    assert no_capstone == f"error: the map ends with the capstone unit {CAPSTONE['title']!r}"
    uncovered = mapped(course, [{"title": "Models", "concepts": ["Free-surface flow", "Pinning model", CAPSTONE["title"]]}])
    assert uncovered == "error: papers ['b.pdf'] are the case of no unit besides the capstone; add a unit that teaches what each adds"
    backwards = mapped(course, [{"title": "Models", "concepts": ["Pinning model", "Free-surface flow", "Film rupture model", CAPSTONE["title"]]}])
    assert backwards.startswith("error: a unit needs only units before it in the map")

    # Contact angle is left out: Pinning model needs what it needed.
    good = [
        {"title": "Field", "concepts": ["Free-surface flow"], "known": ["Free-surface flow"]},
        {"title": "Papers", "concepts": ["Pinning model", "Film rupture model", CAPSTONE["title"]]},
    ]
    assert mapped(course, good) == "shown"
    units = {c["title"]: c for c in db.concept_view(course)}
    assert units["Free-surface flow"]["placed_out"]
    assert units["Pinning model"]["needs"] == units["Film rupture model"]["needs"] == [units["Free-surface flow"]["id"]]
    assert units[CAPSTONE["title"]]["needs"] == [units["Pinning model"]["id"], units["Film rupture model"]["id"]]

    db.add_source(course, "c.pdf", 100)
    revised = asyncio.run(course_plan.revise_course_map(course, [course_plan.Module(**m) for m in good]))
    assert revised == "error: the learner's papers are not merged since they changed; tell the learner the map waits for that, and end the turn"


def test_a_research_unit_begins_from_its_place_in_the_merge(course, turns):
    one, two = merge(course)
    assert mapped(course, [{"title": "All", "concepts": ["Free-surface flow", "Pinning model", "Film rupture model", CAPSTONE["title"]]}]) == "shown"
    units = {c["title"]: c["id"] for c in db.concepts(course)}
    pinning = [r["id"] for r in db.rows("SELECT id FROM source_sections WHERE source_id = ? ORDER BY id", one)][-1]

    asyncio.run(learner_routes.open_concept(units["Free-surface flow"]))
    asyncio.run(learner_routes.open_concept(units["Pinning model"]))
    asyncio.run(learner_routes.open_concept(units[CAPSTONE["title"]]))
    background, paper, capstone = (line for _, line in turns)
    assert "This unit is background the learner's papers assume: teach it from your own knowledge" in background
    assert f"This unit teaches what the learner's papers add: A model of pinning on rough walls. Its cases: a.pdf (sections {pinning})" in paper
    assert "This unit is the capstone, comparing the learner's papers: Compare how the two models treat the contact line, [event] and" in capstone


NEEDS = {"Contact angle": ["Free-surface flow"], "Pinning model": ["Contact angle"]}


def remerge(monkeypatch, renamed: dict[str, str], needs: dict[str, list[str]] = NEEDS) -> None:
    """The merge turn merges every reading again as before, under the new names given, with these needs."""
    async def background_turn(lesson, prompt, kind, what):
        course_id = lesson["course_id"]
        groups: dict[str, dict] = {}
        for c in db.paper_concepts(course_id):
            name = renamed.get(c["name"], c["name"])
            name = {"Free-surface flows": "Free-surface flow", "free surface flow": "Free-surface flow"}.get(name, name)
            group = groups.setdefault(name, {"name": name, "gist": f"{name}.", "merges": [], "needs": [], "cases": []})
            group["merges"].append(c["id"])
            if c["role"] == "contribution":
                group["cases"].append(c["source_id"])
        for name, wanted in needs.items():
            name = renamed.get(name, name)
            if name in groups:
                groups[name]["needs"] = [n for n in (renamed.get(w, w) for w in wanted) if n != name and n in groups]
        concepts = [side_tools.MergedConcept(**g) for g in groups.values()]
        return (await side_tools.record_merge(course_id, concepts, side_tools.Capstone(**CAPSTONE, cases=sorted({c["source_id"] for c in db.paper_concepts(course_id)})))).startswith("merged")

    monkeypatch.setattr(app, "_background_turn", background_turn)


def titles_known(course_id: int) -> list[tuple[str, bool]]:
    return [(c["title"], bool(c["known"])) for c in db.concepts(course_id) if c["kind"] == "concept"]


def test_a_new_merge_carries_the_map_over_in_code_with_known_units_kept_through_a_rename(course, turns, monkeypatch):
    one, two = merge(course)
    whole = [
        {"title": "Field", "concepts": ["Free-surface flow", "Contact angle"], "known": ["Free-surface flow", "Contact angle"]},
        {"title": "Papers", "concepts": ["Pinning model", "Film rupture model", CAPSTONE["title"]]},
    ]
    assert mapped(course, whole) == "shown"
    three = read_paper(course, "c.pdf", [("Ridge pinning", "contribution")])
    with pytest.raises(HTTPException, match="read and merge every paper before the first lesson"):
        asyncio.run(learner_routes.open_concept(db.concepts(course)[0]["id"]))

    remerge(monkeypatch, {"Contact angle": "Contact angle hysteresis"})
    asyncio.run(paper_routes._merge(course))
    assert turns == []
    units = [c for c in db.concept_view(course) if c["kind"] == "concept"]
    assert [(c["module"], c["title"], bool(c["known"])) for c in units] == [
        ("Field", "Free-surface flow", True), ("Field", "Contact angle hysteresis", True),
        ("Papers", "Pinning model", False), ("Papers", "Film rupture model", False), ("Papers", "Ridge pinning", False), ("Papers", CAPSTONE["title"], False),
    ]
    by = {c["title"]: c["id"] for c in units}
    assert units[2]["needs"] == [by["Contact angle hysteresis"]]
    assert units[-1]["needs"] == [by["Pinning model"], by["Film rupture model"], by["Ridge pinning"]]
    assert course_plan.uncovered_papers(db.paper_merge(course), list(by)) == []
    assert three in db.paper_merge(course)["papers"]


def capstone_only_map(course_id: int) -> None:
    """A map the server took before the capstone's cases stopped covering papers: b.pdf only the capstone's case."""
    merge(course_id)
    db.set_concepts(course_id, [{"title": "All", "concepts": ["Free-surface flow", "Pinning model", CAPSTONE["title"]], "known": ["Free-surface flow"]}])
    read_paper(course_id, "c.pdf", [("Ridge pinning", "contribution")])


def test_a_new_merge_gives_a_unit_to_each_paper_an_old_map_left_to_the_capstone(course, turns, monkeypatch):
    capstone_only_map(course)
    remerge(monkeypatch, {})
    asyncio.run(paper_routes._merge(course))
    assert turns == []
    assert titles_known(course) == [("Free-surface flow", True), ("Pinning model", False), ("Film rupture model", False), ("Ridge pinning", False), (CAPSTONE["title"], False)]


def test_a_new_merge_whose_unit_per_paper_outgrows_the_hours_asks_the_interview_to_revise_the_map(course, turns, monkeypatch):
    capstone_only_map(course)
    # At twice a 30-minute sitting, 2 hours fit 2 units; the map studied 2 and needs 4 once both papers get theirs.
    db.conn.execute("UPDATE courses SET sitting = 30, practice = 0, hours = 2 WHERE id = ?", (course,))
    remerge(monkeypatch, {})
    asyncio.run(paper_routes._merge(course))
    assert titles_known(course) == [("Free-surface flow", True), ("Pinning model", False), (CAPSTONE["title"], False)]
    [(lesson, line)] = turns
    assert line.startswith("[event] The learner's papers changed and were merged again")
    assert "the map has 4 units to study" in line and "the course's 2 hours fit 2" in line


def test_papers_lock_at_the_first_lesson_and_a_merge_after_it_changes_nothing(course, turns, monkeypatch):
    one, two = merge(course)
    assert mapped(course, [{"title": "All", "concepts": ["Free-surface flow", "Pinning model", "Film rupture model", CAPSTONE["title"]]}]) == "shown"
    asyncio.run(learner_routes.open_concept(db.concepts(course)[0]["id"]))
    with pytest.raises(HTTPException, match="papers change only until the first lesson"):
        course_routes._store_source(course, "c.pdf", b"text")
    with pytest.raises(HTTPException, match="papers change only until the first lesson"):
        media_routes.delete_source(one)

    read_paper(course, "late.pdf", [("Ridge pinning", "contribution")])
    remerge(monkeypatch, {})
    before = db.paper_merge(course)
    asyncio.run(paper_routes._merge(course))
    assert db.paper_merge(course) == before and len(turns) == 1
    assert "Ridge pinning" not in {c["title"] for c in db.concepts(course)}


def test_units_joined_into_one_concept_are_known_only_when_all_of_them_were(course, turns, monkeypatch):
    merge(course)
    whole = [{"title": "All", "concepts": ["Free-surface flow", "Contact angle", "Pinning model", "Film rupture model", CAPSTONE["title"]], "known": ["Free-surface flow"]}]
    assert mapped(course, whole) == "shown"
    read_paper(course, "c.pdf", [("Ridge pinning", "contribution")])

    remerge(monkeypatch, {"Contact angle": "Free-surface flow"})
    asyncio.run(paper_routes._merge(course))
    assert titles_known(course) == [("Free-surface flow", False), ("Pinning model", False), ("Film rupture model", False), ("Ridge pinning", False), (CAPSTONE["title"], False)]


def test_a_retry_after_a_failed_merge_carries_the_map_over_by_name(course, turns, monkeypatch):
    merge(course)
    whole = [{"title": "All", "concepts": ["Free-surface flow", "Contact angle", "Pinning model", "Film rupture model", CAPSTONE["title"]], "known": ["Contact angle"]}]
    assert mapped(course, whole) == "shown"
    read_paper(course, "c.pdf", [("Ridge pinning", "contribution")])

    async def failed(lesson, prompt, kind, what):
        return False

    monkeypatch.setattr(app, "_background_turn", failed)
    asyncio.run(paper_routes._merge(course))
    assert not db.paper_merge(course)["ok"] and db.paper_merge(course)["concepts"] == []
    remerge(monkeypatch, {})
    asyncio.run(paper_routes._merge(course))
    assert titles_known(course) == [
        ("Free-surface flow", False), ("Contact angle", True), ("Pinning model", False), ("Film rupture model", False), ("Ridge pinning", False), (CAPSTONE["title"], False),
    ]
    assert turns == []


def test_a_prerequisite_the_new_merge_drops_leaves_the_map(course, turns, monkeypatch):
    merge(course)
    assert mapped(course, [{"title": "All", "concepts": ["Free-surface flow", "Contact angle", "Pinning model", "Film rupture model", CAPSTONE["title"]]}]) == "shown"
    units = {c["title"]: c for c in db.concept_view(course)}
    assert units["Pinning model"]["needs"] == [units["Contact angle"]["id"]]
    read_paper(course, "c.pdf", [("Ridge pinning", "contribution")])

    remerge(monkeypatch, {}, {"Contact angle": ["Free-surface flow"]})
    asyncio.run(paper_routes._merge(course))
    units = {c["title"]: c for c in db.concept_view(course)}
    assert units["Pinning model"]["needs"] == []
    assert units["Contact angle"]["needs"] == [units["Free-surface flow"]["id"]]
