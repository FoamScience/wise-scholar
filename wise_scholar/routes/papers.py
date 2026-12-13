"""A research course's papers, each read by a background turn of its own for what it assumes and what it adds, once the
learner has seen what the reading will cost and confirmed it. Until the first lesson, papers added later or whose
reading failed are read on their own; the others keep what was recorded."""
import asyncio
import math
import re

from fastapi import HTTPException
from pydantic import BaseModel

from .. import app as core
from .. import backends, db, hub
from ..backends import api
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
_reading: dict[int, asyncio.Task] = {}
_current: dict[int, int] = {}  # course id -> the paper its reading turn reads now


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


def _status(paper: dict, current: int | None) -> str:
    if paper["status"] == "processing":
        return "processing"
    if paper["id"] == current:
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
    read = sum(p["tokens"] for p in papers)
    tokens_in = (len(papers) * TURN_TOKENS + read) * REQUESTS
    tokens_out = len(papers) * OUTPUT_TOKENS
    model = backends.model_for("papers")
    prices = api.PRICES.get(backends.API_MODELS.get(model, model))
    cost = (tokens_in * prices[0] + tokens_out * prices[3]) / 1e6 if prices else None
    return {"papers": len(papers), "tokens": math.ceil(tokens_in + tokens_out), "cost": cost, "model": model, "cut": sum(p["cut"] for p in papers)}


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
    current = _current.get(course_id)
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
    }


@app.get("/api/courses/{course_id}/papers")
def list_papers(course_id: int) -> dict:
    """Each paper and how far its reading got, with what reading the unread ones would cost."""
    _research(course_id)
    return _view(course_id)


@app.post("/api/courses/{course_id}/papers/read")
async def read_papers(course_id: int, body: Confirm) -> dict:
    """The learner confirms the estimate: papers are the ones it was for, and only those are read."""
    _research(course_id)
    if not _open(course_id):
        raise HTTPException(409, "papers are read only until the first lesson")
    if course_id in _reading:
        raise HTTPException(409, "the papers are being read already")
    view = _view(course_id)
    if any(p["status"] == "processing" for p in view["papers"]):
        raise HTTPException(409, "wait until every file is processed")
    waiting = [p["id"] for p in view["papers"] if p["status"] in ("unread", "failed")]
    if not waiting:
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
    job = {"source_id": source["id"], "done": False}
    side_tools.paper_jobs[course["id"]] = job
    try:
        prompt = await asyncio.to_thread(_prompt, course, lesson["locale"], source)
        final = await core._side_turn(lesson, prompt, "papers", f"paper {source['id']}")
    except Exception:
        log.exception("reading paper %s of course %s", source["id"], course["id"])
        final = {"ok": False}
    finally:
        side_tools.paper_jobs.pop(course["id"], None)
    if job["done"]:
        return None
    return "unrecorded" if final["ok"] else "turn"


async def _read(course_id: int, source_ids: list[int]) -> None:
    """One paper at a time: the turns share the course's interview lesson, which holds one turn of a kind."""
    course = db.course(course_id)
    lesson = db.lesson(db.row("SELECT id FROM lessons WHERE course_id = ? ORDER BY id LIMIT 1", course_id)["id"])
    for source_id in source_ids:
        source = db.row("SELECT id, name FROM sources WHERE id = ?", source_id)
        if not source:
            continue
        _current[course_id] = source_id
        hub.publish(course_id, {"type": "papers.updated"})
        try:
            db.paper_read(course_id, source_id, await _read_one(course, lesson, source))
        except Exception:
            log.exception("recording the reading of paper %s of course %s", source_id, course_id)


def _start_reading(course_id: int, source_ids: list[int]) -> None:
    async def run() -> None:
        try:
            await _read(course_id, source_ids)
        except Exception:
            log.exception("reading the papers of course %s", course_id)
        finally:
            _current.pop(course_id, None)
            _reading.pop(course_id, None)
            hub.publish(course_id, {"type": "papers.updated"})

    _reading[course_id] = asyncio.create_task(run())
