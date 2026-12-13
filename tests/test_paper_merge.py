import asyncio
import os
import tempfile
import uuid
from types import SimpleNamespace

os.environ.setdefault("WISE_SCHOLAR_DB", os.path.join(tempfile.mkdtemp(), "test.db"))

import pytest  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from wise_scholar import app, backends, db, tutor  # noqa: E402
from wise_scholar.routes import papers as paper_routes  # noqa: E402
from wise_scholar.tools import course_plan  # noqa: E402
from wise_scholar.tools import side_turns as side_tools  # noqa: E402

USED = {"model": "claude-sonnet-5-5", "input": 20000, "output": 3000, "cache_read": 0, "cache_write": 0, "cost": 0.1}


@pytest.fixture
def course():
    who = db.conn.execute("INSERT INTO profiles (name) VALUES (?)", (f"Reader {uuid.uuid4().hex[:6]}",)).lastrowid
    made = db.create_course("Wetting of rough walls", who, "research")
    yield made["id"]
    db.delete_course(made["id"])
    db.conn.execute("DELETE FROM profiles WHERE id = ?", (who,))


def read_paper(course_id: int, name: str, concepts: list[tuple[str, str]]) -> int:
    """A paper whose reading recorded these (name, role) concepts, each from its one section."""
    source = db.add_source(course_id, name, 100)
    db.finish_source(source["id"], [(f"{name} · page 1", "Text.")])
    section = db.row("SELECT id FROM source_sections WHERE source_id = ?", source["id"])["id"]
    db.record_paper(course_id, source["id"], [{"name": n, "role": r, "gist": f"{n} in {name}.", "sections": [section]} for n, r in concepts])
    db.paper_read(course_id, source["id"], None)
    return source["id"]


def ids(course_id: int, source_id: int, *names: str) -> list[int]:
    return [c["id"] for c in db.paper_concepts(course_id) if c["source_id"] == source_id and c["name"] in names]

def _context(token: str):
    return SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(headers={backends.TURN_HEADER: token})))


@pytest.fixture
def wetting(course):
    """Two papers that name one background concept two ways and each add a model of their own."""
    one = read_paper(course, "a.pdf", [("Free-surface flows", "background"), ("Contact angle", "background"), ("Pinning model", "contribution")])
    two = read_paper(course, "b.pdf", [("free surface flow", "background"), ("Film rupture model", "contribution")])
    return course, one, two


def merged_concepts(course_id: int, one: int, two: int) -> list[dict]:
    return [
        {"name": "Free-surface flow", "gist": "Flow bounded by a moving interface.", "merges": ids(course_id, one, "Free-surface flows") + ids(course_id, two, "free surface flow")},
        {"name": "Contact angle", "gist": "The angle a drop makes with the wall.", "merges": ids(course_id, one, "Contact angle"), "needs": ["Free-surface flow"]},
        {"name": "Pinning model", "gist": "A model of pinning on rough walls.", "merges": ids(course_id, one, "Pinning model"), "needs": ["Contact angle"], "cases": [one]},
        {"name": "Film rupture model", "gist": "A model of thin films breaking up.", "merges": ids(course_id, two, "Film rupture model"), "needs": ["Free-surface flow"], "cases": [two]},
    ]


CAPSTONE = {"title": "Pinning against rupture", "brief": "Compare how the two models treat the contact line, and what each leaves open.", "cases": []}


@pytest.fixture
def merger(monkeypatch):
    """The backend's model in a merge turn: it records the merge the test gives it, through the tool as a backend calls it,
    or with no merge given, ends the turn without recording."""
    seen = SimpleNamespace(prompts=[], merge=None)

    async def run_turn(prompt, session_id, resume, name, cwd, phase, token):
        assert phase == "merge"
        seen.prompts.append(prompt)
        if seen.merge:
            course_id = int(prompt.split("\n", 1)[0].split("course_id=")[1].split()[0])
            result = await tutor.mcp._tool_manager.call_tool("record_merge", {"course_id": course_id, **seen.merge(course_id)}, _context(token))
            seen.prompts.append(result)
        yield {"type": "turn.done", "ok": True, "error": None, "usage": USED}

    monkeypatch.setattr(app, "backend", SimpleNamespace(run_turn=run_turn))
    return seen


async def _merge(course_id: int) -> dict:
    view = await paper_routes.read_papers(course_id, paper_routes.Confirm(papers=[]))
    await paper_routes._reading[course_id]
    return view


def test_once_every_paper_is_read_one_sonnet_turn_merges_the_same_concept_named_two_ways(wetting, merger):
    course, one, two = wetting
    assert backends.CLAUDE_MODELS["merge"] == "sonnet" and "merge" in backends.ALONE and "merge" in backends.KINDS
    assert tutor._serves("record_merge", "merge") and not tutor._serves("record_merge", "papers")
    view = paper_routes.list_papers(course)
    assert view["merge"]["status"] == "due" and view["merge"]["estimate"]["model"] == backends.model_for("merge")
    assert view["merge"]["budget"] is None

    merger.merge = lambda c: {"concepts": merged_concepts(c, one, two), "capstone": CAPSTONE}
    asyncio.run(_merge(course))
    prompt, recorded = merger.prompts
    assert prompt.startswith(f"[state] course_id={course}") and f"[paper {one}] a.pdf" in prompt
    free = ids(course, two, "free surface flow")[0]
    assert f"[concept {free}] background · free surface flow: free surface flow in b.pdf." in prompt
    assert recorded.startswith("merged 5 extracted concepts into 4")

    merge = db.paper_merge(course)
    assert merge["papers"] == [one, two] and merge["capstone"] == CAPSTONE
    by_name = {c["name"]: c for c in merge["concepts"]}
    assert by_name["Free-surface flow"]["role"] == "background" and by_name["Free-surface flow"]["papers"] == [one, two]
    assert by_name["Free-surface flow"]["cases"] == [] and by_name["Pinning model"]["cases"] == [one]
    assert by_name["Pinning model"]["role"] == "paper" and by_name["Pinning model"]["needs"] == ["Contact angle"]
    assert db.rows("SELECT kind FROM usage WHERE course_id = ?", course) == [{"kind": "merge"}]

    view = paper_routes.list_papers(course)
    assert view["merge"]["status"] == "done" and view["merge"]["estimate"] is None
    with pytest.raises(HTTPException, match="every paper is read already"):
        asyncio.run(paper_routes.read_papers(course, paper_routes.Confirm(papers=[])))

    db.delete_source(two)
    assert paper_routes.list_papers(course)["merge"]["status"] == "due"


def test_a_paper_read_later_is_merged_again_with_the_others(wetting, merger):
    course, one, two = wetting
    merger.merge = lambda c: {"concepts": merged_concepts(c, one, two), "capstone": CAPSTONE}
    asyncio.run(_merge(course))
    three = read_paper(course, "c.pdf", [("Ridge pinning", "contribution")])
    assert paper_routes.list_papers(course)["merge"]["status"] == "due"

    ridge = {"name": "Ridge pinning", "gist": "Pinning on ridges.", "merges": ids(course, three, "Ridge pinning"), "needs": ["Contact angle"], "cases": [three]}
    again = {**CAPSTONE, "title": "Three wetting models"}
    merger.merge = lambda c: {"concepts": [*merged_concepts(c, one, two), ridge], "capstone": again}
    asyncio.run(_merge(course))
    merge = db.paper_merge(course)
    assert merge["papers"] == [one, two, three] and merge["ok"] and merge["capstone"] == again
    assert [c["name"] for c in merge["concepts"]] == ["Free-surface flow", "Contact angle", "Pinning model", "Film rupture model", "Ridge pinning"]
    assert db.rows("SELECT kind FROM usage WHERE course_id = ?", course) == [{"kind": "merge"}] * 2
    assert paper_routes.list_papers(course)["merge"]["status"] == "done"


def test_a_merge_that_records_nothing_fails_drops_the_last_one_and_is_offered_again(wetting, merger):
    course, one, two = wetting
    merger.merge = lambda c: {"concepts": merged_concepts(c, one, two), "capstone": CAPSTONE}
    asyncio.run(_merge(course))
    three = read_paper(course, "c.pdf", [("Ridge pinning", "contribution")])

    merger.merge = None
    asyncio.run(_merge(course))
    assert db.paper_merge(course) == {"papers": [one, two, three], "ok": False, "concepts": [], "capstone": None}
    view = paper_routes.list_papers(course)["merge"]
    assert view["status"] == "failed" and view["estimate"]["tokens"] > 0 and view["budget"] is None

    ridge = {"name": "Ridge pinning", "gist": "Pinning on ridges.", "merges": ids(course, three, "Ridge pinning"), "cases": [three]}
    merger.merge = lambda c: {"concepts": [*merged_concepts(c, one, two), ridge], "capstone": CAPSTONE}
    asyncio.run(_merge(course))
    assert paper_routes.list_papers(course)["merge"]["status"] == "done"


def test_a_survey_that_adds_nothing_of_its_own_is_the_case_of_a_concept_it_names(wetting, merger):
    course, one, two = wetting
    survey = read_paper(course, "review.pdf", [("Contact angles", "background")])

    def merge(c: int) -> dict:
        concepts = merged_concepts(c, one, two)
        concepts[1] = {**concepts[1], "merges": concepts[1]["merges"] + ids(c, survey, "Contact angles"), "cases": [survey]}
        return {"concepts": concepts, "capstone": CAPSTONE}

    merger.merge = merge
    asyncio.run(_merge(course))
    angle = {c["name"]: c for c in db.paper_merge(course)["concepts"]}["Contact angle"]
    assert angle["role"] == "background" and angle["cases"] == [survey] and angle["papers"] == [one, survey]
    assert paper_routes.list_papers(course)["merge"]["status"] == "done"


def test_record_merge_takes_every_extracted_concept_once_and_prerequisites_without_a_cycle(wetting):
    course, one, two = wetting

    async def record(concepts: list[dict], capstone: dict = CAPSTONE) -> str:
        return await side_tools.record_merge(course, [side_tools.MergedConcept(**c) for c in concepts], side_tools.Capstone(**capstone))

    good = merged_concepts(course, one, two)
    assert asyncio.run(record(good)) == "error: no merge of this course's papers is running"
    side_tools.merge_jobs[course] = {"papers": [one, two], "done": False}
    try:
        missing = ids(course, one, "Contact angle")
        assert asyncio.run(record(good[:1] + good[2:])) == f"error: extracted concepts {missing} are in no merged concept; every one goes into exactly one"
        twice = [*good, {"name": "Angle", "gist": "Again.", "merges": missing}]
        assert asyncio.run(record(twice)) == f"error: extracted concepts {missing} are in more than one merged concept"
        stray = [{**good[0], "merges": good[0]["merges"] + [999999]}, *good[1:]]
        assert asyncio.run(record(stray)) == "error: [999999] are not concepts extracted from this course's papers"
        cycle = [{**good[0], "needs": ["Pinning model"]}, *good[1:]]
        assert asyncio.run(record(cycle)).startswith("error: prerequisites go in a circle:")
        unknown = [*good[:3], {**good[3], "needs": ["Navier-Stokes"]}]
        assert asyncio.run(record(unknown)) == "error: 'Film rupture model' needs ['Navier-Stokes'], which are not merged concepts"
        many = [*good[:3], {**good[3], "needs": [f"Need {n}" for n in range(side_tools.MERGED_NEEDS + 1)]}]
        assert asyncio.run(record(many)) == f"error: 'Film rupture model' needs at most {side_tools.MERGED_NEEDS} other concepts directly"
        members = [*good[:3], {**good[3], "merges": list(range(side_tools.MERGED_MEMBERS + 1))}]
        assert asyncio.run(record(members)) == f"error: 'Film rupture model' merges at most {side_tools.MERGED_MEMBERS} extracted concepts"
        clash = asyncio.run(record(good, {**CAPSTONE, "title": "contact angle"}))
        assert clash == "error: the capstone needs a title of its own, not a concept's"
        # one need given 13 ways is one need, under the cap
        repeated = [*good[:3], {**good[3], "needs": ["Free-surface flow"] + ["free surface flow"] * side_tools.MERGED_NEEDS}]
        assert asyncio.run(record(repeated)) == "merged 5 extracted concepts into 4; end the turn"
        assert side_tools.merge_jobs[course]["done"]
        assert {c["name"]: c["needs"] for c in db.paper_merge(course)["concepts"]}["Film rupture model"] == ["Free-surface flow"]
    finally:
        side_tools.merge_jobs.pop(course, None)


def test_names_that_differ_in_case_hyphens_underscores_or_spacing_are_one_concept(wetting):
    course, one, two = wetting
    good = merged_concepts(course, one, two)
    first, second = good[0]["merges"]
    split = [{**good[0], "merges": [first]}, {"name": "FREE  surface_flow", "gist": "Again.", "merges": [second]}, *good[1:]]
    side_tools.merge_jobs[course] = {"papers": [one, two], "done": False}
    try:
        refused = asyncio.run(side_tools.record_merge(course, [side_tools.MergedConcept(**c) for c in split], side_tools.Capstone(**CAPSTONE)))
        assert refused == "error: 'Free-surface flow' and 'FREE surface_flow' name one concept; merge them into one"
        tension = {"name": "Surface tension", "gist": "What pulls a surface tight.", "needs": ["free surface flow", "Free-Surface Flow"]}
        named = [*good, tension]
        assert asyncio.run(side_tools.record_merge(course, [side_tools.MergedConcept(**c) for c in named], side_tools.Capstone(**CAPSTONE))).startswith("merged 5")
    finally:
        side_tools.merge_jobs.pop(course, None)
    stored = {c["name"]: c for c in db.paper_merge(course)["concepts"]}["Surface tension"]
    assert stored["needs"] == ["Free-surface flow"] and stored["merges"] == [] and stored["role"] == "background"


def test_names_that_differ_in_symbols_combining_marks_or_a_plural_stay_apart_in_any_language(wetting):
    course, one, two = wetting
    apart = ["C++", "C", "C#", "Dynamics", "Dynamic", "cours", "cour", "café", "cafe", "علم", "عِلم", "∇"]
    keys = [side_tools._concept_key(n) for n in apart]
    assert len(set(keys)) == len(apart) and side_tools._concept_key("∇") == "∇"
    assert side_tools._concept_key("café") == side_tools._concept_key("café")
    background = [{"name": n, "gist": f"{n}, assumed."} for n in apart]
    side_tools.merge_jobs[course] = {"papers": [one, two], "done": False}
    try:
        concepts = [side_tools.MergedConcept(**c) for c in [*merged_concepts(course, one, two), *background]]
        assert asyncio.run(side_tools.record_merge(course, concepts, side_tools.Capstone(**CAPSTONE))) == f"merged 5 extracted concepts into {4 + len(apart)}; end the turn"
    finally:
        side_tools.merge_jobs.pop(course, None)


def test_every_paper_is_the_case_of_a_concept_besides_the_capstone(wetting):
    course, one, two = wetting
    good = merged_concepts(course, one, two)

    async def record(concepts: list[dict], capstone: dict = CAPSTONE) -> str:
        return await side_tools.record_merge(course, [side_tools.MergedConcept(**c) for c in concepts], side_tools.Capstone(**capstone))

    uncovered_by = f"error: papers [{two}] are the case of no concept; make every paper the case of at least one concept, the capstone aside"
    side_tools.merge_jobs[course] = {"papers": [one, two], "done": False}
    try:
        uncovered = [*good[:3], {**good[3], "cases": []}]
        assert asyncio.run(record(uncovered)) == uncovered_by
        assert asyncio.run(record(uncovered, {**CAPSTONE, "cases": [one, two]})) == uncovered_by
        foreign = [*good[:2], {**good[2], "cases": [one, two]}, good[3]]
        assert asyncio.run(record(foreign)) == f"error: 'Pinning model': papers [{two}] name none of the concepts it merges, so they cannot be its cases"
        assert asyncio.run(record(good, {**CAPSTONE, "cases": [99999]})) == "error: the capstone's cases [99999] are not papers of this merge"
        assert asyncio.run(record(good, {**CAPSTONE, "cases": [one, two]})).startswith("merged 5")
    finally:
        side_tools.merge_jobs.pop(course, None)


def test_units_for_every_paper_take_what_they_need_first_and_the_capstone_last():
    concepts = [
        {"name": "Wenzel state", "cases": [], "needs": []},
        {"name": "Roughness factor", "cases": [1, 2], "needs": ["Wenzel state"]},
        {"name": "Ridge pinning", "cases": [2, 3], "needs": []},
    ]
    merge = {"papers": [1, 2, 3], "concepts": concepts, "capstone": CAPSTONE}
    assert course_plan.uncovered_papers(merge, ["Roughness factor", "Wenzel state"]) == [3]
    assert course_plan.uncovered_papers(merge, ["Roughness factor", "Ridge pinning"]) == []
    units = course_plan.paper_units(merge)
    assert set(units[:-1]) == {"Wenzel state", "Roughness factor", "Ridge pinning"} and units[-1] == CAPSTONE["title"]
    assert units.index("Wenzel state") < units.index("Roughness factor")

    # The capstone compares every paper, which leaves each one still to be the case of a concept unit.
    by_capstone = {**merge, "capstone": {**CAPSTONE, "cases": [1, 2, 3]}}
    assert course_plan.uncovered_papers(by_capstone, ["Roughness factor", CAPSTONE["title"]]) == [3]
    assert course_plan.paper_units(by_capstone) == units
    with pytest.raises(ValueError, match=r"papers \[4\] are the case of no concept"):
        course_plan.paper_units({**merge, "papers": [1, 2, 3, 4]})


def test_hours_too_few_for_a_unit_per_paper_ask_the_learner_to_raise_them_or_drop_papers(wetting, merger):
    course, one, two = wetting
    merger.merge = lambda c: {"concepts": merged_concepts(c, one, two), "capstone": {**CAPSTONE, "cases": [one, two]}}
    asyncio.run(_merge(course))
    # The capstone compares both papers, which still need a unit each: Pinning model and Film rupture model, the Contact
    # angle and Free-surface flow they need, and the capstone: at twice a 30-minute sitting each, with a practice unit
    # after every third, 5 units take 6 hours.
    db.conn.execute("UPDATE courses SET sitting = 30, practice = 1, hours = NULL WHERE id = ?", (course,))
    assert paper_routes.list_papers(course)["merge"]["budget"] == {"units": 5, "hours": 6, "short": False}

    db.conn.execute("UPDATE courses SET hours = 2 WHERE id = ?", (course,))
    assert paper_routes.list_papers(course)["merge"]["budget"] == {"units": 5, "hours": 6, "short": True}
    assert course_plan.map_budget(db.course(course), 6) >= 5 > course_plan.map_budget(db.course(course), 5)

    db.conn.execute("UPDATE courses SET hours = 6 WHERE id = ?", (course,))
    assert not paper_routes.list_papers(course)["merge"]["budget"]["short"]


def test_the_merge_estimate_counts_its_prompt_and_a_guess_for_papers_not_read(wetting, monkeypatch):
    course, one, two = wetting
    source = db.add_source(course, "c.pdf", 100)
    db.finish_source(source["id"], [("c.pdf · page 1", "Ridges.")])
    monkeypatch.setattr(paper_routes, "_tokens", lambda text: 1000)
    # 3,000 of instructions, 1,000 of the two papers' [concept] lines and 20 lines of 60 for c.pdf, sent 3 times; out,
    # 120 a concept for 5 recorded and 20 guessed, and 400 for the capstone; at $2 in and $10 out a million.
    assert paper_routes.list_papers(course)["merge"]["estimate"] == {"tokens": 19_000, "cost": pytest.approx(0.0652), "model": "sonnet"}
    # Claude Haiku 5.5 charges its long-prompt price for a prompt past 100,000 tokens.
    assert paper_routes._priced("papers", [100_001], 0)["cost"] == pytest.approx(100_001 * 0.50 / 1e6)
