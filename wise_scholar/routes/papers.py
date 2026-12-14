"""A research course's papers, each read by a background turn of its own for what it assumes and what it adds, once the
learner has seen what the reading will cost and confirmed it. Until the first lesson, papers added later or whose
reading failed are read on their own; the others keep what was recorded. Once every paper is read, one more turn merges
what the readings recorded into one set of concepts, for the course map to be built from."""
import asyncio
import math
import re
from types import SimpleNamespace

from fastapi import HTTPException
from pydantic import BaseModel

from .. import app as core
from .. import backends, db, hub
from ..backends import api
from ..tools import course_plan
from ..tools import side_turns as side_tools
from ..app import LOCALE_NAMES, _plain, _untrusted, app, log


# Characters per token: about 1 in Chinese, Japanese or Korean, about 2 in other non-Latin scripts and in digits,
# formulas and punctuation, about 4 in Latin-script words.
WIDE = re.compile(r"[ᄀ-ᇿ⺀-꓏가-힯豈-﫿＀-￯]")
NON_ASCII = re.compile(r"[^\x00-\x7f]")
ASCII_SYMBOLS = re.compile(r"[!-@\[-`{-~]")
# What a reading takes beyond the paper itself: the instructions and the tool; the paper goes in again with every
# request of the turn, and a turn makes at least two: the reading, the answer to record_paper, plus one retry.
TURN_TOKENS = 12_000
REQUESTS = 3
# 40 concepts at about 120 tokens each, and the turn's own words around them.
OUTPUT_TOKENS = 8_000
# One reading holds at most this many tokens of a paper, so every request of its turn stays under the prompt size
# that api.LONG_PRICES are charged past; a longer paper is read in part, and the learner told so.
PAPER_TOKENS = api.LONG_PROMPT - TURN_TOKENS - OUTPUT_TOKENS
# The merge's prompt is its instructions and tool, then every recorded concept as one [concept] line; a paper not read
# yet counts as 20 lines of about 60 tokens. It writes about 120 tokens a concept (a gist, merges, needs, cases) and
# 400 for the capstone, and makes as many requests as a reading.
MERGE_TURN_TOKENS = 3_000
CONCEPT_TOKENS = 60
CONCEPTS_PER_PAPER = 20
MERGED_TOKENS = 120
CAPSTONE_TOKENS = 400
_reading: dict[int, asyncio.Task] = {}
_current: dict[int, set[int]] = {}  # course id -> the papers its reading turns read now
PAPERS_AT_ONCE = 5  # readings of one course under way together; app.TURN_SLOTS still bounds the turns at the backend


class Confirm(BaseModel):
    papers: list[int]


def _research(course_id: int) -> dict:
    course = db.course(course_id)
    if not course:
        raise HTTPException(404, "no such course")
    if course["kind"] != "research":
        raise HTTPException(409, "only a course from research papers has its papers read")
    return course


def _open(course_id: int) -> bool:
    """Papers settle with the first lesson that is neither the interview nor the placement."""
    return not db.row("SELECT 1 FROM lessons WHERE course_id = ? AND phase NOT IN ('interview', 'placement')", course_id)


def require_open(course: dict) -> None:
    """A research course's papers are added and removed only until its first lesson."""
    if course["kind"] == "research" and not _open(course["id"]):
        raise HTTPException(409, "papers change only until the first lesson")


def _status(paper: dict, current: set[int]) -> str:
    if paper["status"] == "processing":
        return "processing"
    if paper["id"] in current:
        return "reading"
    return {None: "unread", 0: "failed", 1: "read"}[paper["ok"]]


def _sections_read(source_id: int) -> tuple[list[dict], float, bool]:
    """The sections one reading holds, in order, their tokens, and whether the paper goes on past them."""
    kept, used = [], 0.0
    for s in db.rows("SELECT id, title, text FROM source_sections WHERE source_id = ? ORDER BY id", source_id):
        tokens = _tokens(s["text"])
        if used + tokens > PAPER_TOKENS:
            return kept, used, True
        used += tokens
        kept.append(s)
    return kept, used, False


def _tokens(text: str) -> float:
    wide = len(WIDE.findall(text))
    other = len(NON_ASCII.findall(text)) - wide
    symbols = len(ASCII_SYMBOLS.findall(text))
    return wide + (other + symbols) / 2 + (len(text) - wide - other - symbols) / 4


def _estimate(papers: list[dict]) -> dict:
    """Tokens in and out and, at the list price of the model the turns run on, dollars; None for a model without a
    price here."""
    prompts = [TURN_TOKENS + p["tokens"] for p in papers for _ in range(REQUESTS)]
    return {"papers": len(papers), **_priced("papers", prompts, len(papers) * OUTPUT_TOKENS), "cut": sum(p["cut"] for p in papers)}


def _merge_estimate(course_id: int, papers: list[dict]) -> dict:
    """From the prompt of the papers read so far, and a guess for the others."""
    read = [p for p in papers if p["status"] == "read"]
    shown = _tokens(_merge_prompt(db.course(course_id), _interview(course_id)["locale"], read)) if read else 0
    prompt = MERGE_TURN_TOKENS + shown + (len(papers) - len(read)) * CONCEPTS_PER_PAPER * CONCEPT_TOKENS
    concepts = sum(p["concepts"] for p in read) + (len(papers) - len(read)) * CONCEPTS_PER_PAPER
    return _priced("merge", [prompt] * REQUESTS, concepts * MERGED_TOKENS + CAPSTONE_TOKENS)


def _priced(kind: str, prompts: list[float], tokens_out: float) -> dict:
    """Tokens in and out and, at the list price of the model the turns of this kind run on, dollars: each request's
    prompt on its own, at api.LONG_PRICES past api.LONG_PROMPT; None for a model without a price here."""
    model = backends.model_for(kind)
    per_request = tokens_out / max(len(prompts), 1)
    costs = [
        api.cost(backends.API_MODELS.get(model, model), SimpleNamespace(
            input_tokens=prompt, output_tokens=per_request, cache_read_input_tokens=0, cache_creation_input_tokens=0,
        ))
        for prompt in prompts
    ]
    cost = None if None in costs else sum(costs)
    return {"tokens": math.ceil(sum(prompts) + tokens_out), "cost": cost, "model": model}


def _merge_status(course_id: int, papers: list[dict], merge: dict | None) -> str:
    """waiting while a paper is not read, due once all are and no merge is of them, running, done or failed."""
    if course_id in side_tools.merge_jobs:
        return "running"
    if not papers or any(p["status"] != "read" for p in papers):
        return "waiting"
    if not merge or merge["papers"] != [p["id"] for p in papers]:
        return "due"
    return "done" if merge["ok"] else "failed"


def _merge_view(course_id: int, papers: list[dict]) -> dict:
    """How far the merge got, what it would cost, and once done, about how many units make every paper the case of one
    and whether the course's hours hold them."""
    merge = db.paper_merge(course_id)
    status = _merge_status(course_id, papers, merge)
    done = merge if status == "done" else None
    return {
        "status": status,
        "estimate": _merge_estimate(course_id, papers) if papers and status in ("waiting", "due", "failed") else None,
        "concepts": len(done["concepts"]) if done else None,
        "budget": course_plan.papers_budget(db.course(course_id), done) if done else None,
    }


def _sizes(course_id: int, papers: list[dict]) -> dict[int, dict]:
    """Tokens one reading of each ready paper holds and whether the paper goes on past them: counted from the text the
    first time, then read back."""
    sizes = {
        r["source_id"]: r
        for r in db.rows("SELECT z.source_id, z.tokens, z.cut FROM paper_sizes z JOIN sources s ON s.id = z.source_id WHERE s.course_id = ?", course_id)
    }
    for p in papers:
        if p["status"] == "ready" and p["id"] not in sizes:
            _, tokens, cut = _sections_read(p["id"])
            sizes[p["id"]] = {"tokens": math.ceil(tokens), "cut": int(cut)}
            db.conn.execute("INSERT OR REPLACE INTO paper_sizes (source_id, tokens, cut) VALUES (?, ?, ?)", (p["id"], math.ceil(tokens), int(cut)))
    return sizes


def _view(course_id: int) -> dict:
    current = _current.get(course_id, set())
    errors = {r["source_id"]: r["error"] for r in db.rows("SELECT source_id, error FROM paper_readings WHERE course_id = ?", course_id)}
    found = db.papers(course_id)
    sizes = _sizes(course_id, found)
    papers = []
    for p in found:
        size = sizes.get(p["id"], {"tokens": 0, "cut": 0})
        papers.append({**p, "status": _status(p, current), "tokens": size["tokens"], "cut": bool(size["cut"]), "error": errors.get(p["id"])})
    return {
        "papers": [{k: p[k] for k in ("id", "name", "status", "concepts", "cut", "error")} for p in papers],
        "estimate": _estimate([p for p in papers if p["status"] in ("unread", "failed")]),
        "running": course_id in _reading,
        "open": _open(course_id),
        "merge": _merge_view(course_id, papers),
    }


@app.get("/api/courses/{course_id}/papers")
def list_papers(course_id: int) -> dict:
    """Each paper and how far its reading got, with what reading the unread ones would cost."""
    _research(course_id)
    return _view(course_id)


@app.post("/api/courses/{course_id}/papers/read")
async def read_papers(course_id: int, body: Confirm) -> dict:
    """The learner confirms the estimate: papers are the ones it was for, and only those are read, then merged with the
    others. With every paper read, papers is empty and only the merge runs, when the last one failed or is out of date."""
    _research(course_id)
    if not _open(course_id):
        raise HTTPException(409, "papers are read only until the first lesson")
    if course_id in _reading:
        raise HTTPException(409, "the papers are being read already")
    view = _view(course_id)
    if any(p["status"] == "processing" for p in view["papers"]):
        raise HTTPException(409, "wait until every file is processed")
    waiting = [p["id"] for p in view["papers"] if p["status"] in ("unread", "failed")]
    if not waiting and view["merge"]["status"] not in ("due", "failed"):
        raise HTTPException(409, "every paper is read already")
    if sorted(body.papers) != waiting:
        raise HTTPException(409, "the papers changed since the estimate; look at it again")
    _start_reading(course_id, waiting)
    return _view(course_id)


def _prompt(course: dict, locale: str, source: dict) -> str:
    lines = [
        f"[state] course_id={course['id']} source_id={source['id']}",
        f"[language] Write concept names and gists in {LOCALE_NAMES[locale]}; symbols, formulas and the names of methods stay as the paper writes them.",
        f"[course] {_untrusted(course['topic'])} | wanted: {_untrusted(course['details'] or '') or 'not said'}",
        f"[paper] {_plain(source['name'])}",
    ]
    sections, _, cut = _sections_read(source["id"])
    lines += [f"[section {s['id']}] {_plain(s['title'])}\n{_untrusted(s['text'])}" for s in sections]
    if cut:
        lines.append("[not read] the sections after these: the paper is longer than one reading holds")
    return "\n".join(lines)


async def _read_one(course: dict, lesson: dict, source: dict) -> str | None:
    """None once record_paper kept the paper's concepts, whatever the turn did after; else why not: 'turn', the turn
    failed first, or 'unrecorded', it ended without recording."""
    key = (course["id"], source["id"])
    job = side_tools.paper_jobs[key] = {"done": False}
    try:
        prompt = await asyncio.to_thread(_prompt, course, lesson["locale"], source)
        final = await core._side_turn(lesson, prompt, "papers", f"paper {source['id']}")
    except Exception:
        log.exception("reading paper %s of course %s", source["id"], course["id"])
        final = {"ok": False}
    finally:
        side_tools.paper_jobs.pop(key, None)
    if job["done"]:
        return None
    return "unrecorded" if final["ok"] else "turn"


def _interview(course_id: int) -> dict:
    return db.lesson(db.row("SELECT id FROM lessons WHERE course_id = ? ORDER BY id LIMIT 1", course_id)["id"])


async def _read(course_id: int, source_ids: list[int]) -> None:
    """PAPERS_AT_ONCE papers at a time, each by its own turn on the course's interview lesson; one at a time on a
    backend whose tool calls carry no turn token, as nothing else tells the turns' calls apart."""
    course = db.course(course_id)
    lesson = _interview(course_id)
    current = _current.setdefault(course_id, set())
    slots = asyncio.Semaphore(1 if getattr(core.backend, "TOKENLESS", False) else PAPERS_AT_ONCE)

    async def read(source_id: int) -> None:
        async with slots:
            source = db.row("SELECT id, name FROM sources WHERE id = ?", source_id)
            if not source:
                return
            current.add(source_id)
            hub.publish(course_id, {"type": "papers.updated"})
            try:
                db.paper_read(course_id, source_id, await _read_one(course, lesson, source))
            except Exception:
                log.exception("recording the reading of paper %s of course %s", source_id, course_id)
            finally:
                current.discard(source_id)
                hub.publish(course_id, {"type": "papers.updated"})

    await asyncio.gather(*(read(source_id) for source_id in source_ids))


def _merge_prompt(course: dict, locale: str, papers: list[dict]) -> str:
    lines = [
        f"[state] course_id={course['id']}",
        f"[language] Write concept names, gists and the capstone in {LOCALE_NAMES[locale]}; symbols, formulas and the names of methods stay as the papers write them.",
        f"[course] {_untrusted(course['topic'])} | wanted: {_untrusted(course['details'] or '') or 'not said'}",
    ]
    concepts = db.paper_concepts(course["id"])
    for p in papers:
        lines.append(f"[paper {p['id']}] {_plain(p['name'])}")
        lines += [f"[concept {c['id']}] {c['role']} · {c['name']}: {c['gist']}" for c in concepts if c["source_id"] == p["id"]]
    return "\n".join(lines)


async def _merge(course_id: int) -> None:
    """One turn merges what every paper's reading recorded, once all are read and no merge is of them yet."""
    papers = [{**p, "status": _status(p, set())} for p in db.papers(course_id)]
    before = db.paper_merge(course_id)
    if not _open(course_id) or _merge_status(course_id, papers, before) not in ("due", "failed"):
        return
    ids = [p["id"] for p in papers]
    lesson = _interview(course_id)
    job = {"papers": ids, "done": False}
    side_tools.merge_jobs[course_id] = job
    hub.publish(course_id, {"type": "papers.updated"})
    try:
        prompt = await asyncio.to_thread(_merge_prompt, db.course(course_id), lesson["locale"], papers)
        await core._background_turn(lesson, prompt, "merge", "merge of the papers")
    except Exception:
        log.exception("merging the papers of course %s", course_id)
    finally:
        side_tools.merge_jobs.pop(course_id, None)
    if not job["done"]:
        db.merge_failed(course_id, ids)
    elif db.concepts(course_id) and _open(course_id):
        await _remap(course_id, before["concepts"] if before else [])


REMAP = (
    "[event] The learner's papers changed and were merged again; [known] holds the new merge. The server could not carry "
    "the map over by itself: {problem}. Call revise_course_map once so the map follows the new merge: a unit whose "
    "concept the merge renamed goes in renamed with its new name, so it keeps its place and stays known; drop the units "
    "whose concepts are gone, give every paper that is no unit's case a unit, and end with the capstone. Units the "
    "learner already has, to keep in known: {known}. Then tell the learner in one chat sentence how the map changed."
)


async def _remap(course_id: int, before: list[dict]) -> None:
    """A map made from an earlier merge follows the new one, carried over in code; only when the server refuses that
    (the course's hours hold fewer units), the interview's session revises it once its turn is over."""
    modules, renamed = course_plan.remapped(course_id, before, db.paper_merge(course_id))
    done = await course_plan.revise_course_map(course_id, modules, renamed)
    if not done.startswith("error"):
        await course_plan.set_known(course_id, [], [t for m in modules for t in m.concepts if t not in m.known])
        return
    lesson = _interview(course_id)
    if running := core._turns.get(lesson["id"]):
        await asyncio.wait([running])
    known = [c["title"] for c in db.concepts(course_id) if c["kind"] == "concept" and c["known"]]
    problem, known_line = _untrusted(done.removeprefix("error: ")), _untrusted(", ".join(known) or "none")
    core._start_turn(db.lesson(lesson["id"]), REMAP.format(problem=problem, known=known_line))


def _start_reading(course_id: int, source_ids: list[int]) -> None:
    async def run() -> None:
        try:
            await _read(course_id, source_ids)
            _current.pop(course_id, None)
            await _merge(course_id)
        except Exception:
            log.exception("reading the papers of course %s", course_id)
        finally:
            _current.pop(course_id, None)
            _reading.pop(course_id, None)
            hub.publish(course_id, {"type": "papers.updated"})

    _reading[course_id] = asyncio.create_task(run())
