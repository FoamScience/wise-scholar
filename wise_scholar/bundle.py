"""A published course version as a portable bundle: a zip of manifest.json and assets named by their sha256.

The manifest carries the course's content only: map, lessons with their blocks, cards, exercise starter files, the
sources the author chose and the setup commands the author let reach the internet. Nothing of the record that
measures the author comes along: answers, chat, facts, placement, the interview. The version id is the sha256 of
the manifest, which names every asset by hash, so a version cannot change under its id.
"""

import hashlib
import io
import json
import re
import struct
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import unquote

from pydantic import BaseModel, Field, StringConstraints, ValidationError
from pygltflib import GLTF2

from . import board, challenge, course_files, db, figures, models, redraw, speech, widgets, wiseboard

SCHEMA = 1
LICENCES = ("CC-BY-SA-4.0", "CC-BY-4.0", "CC-BY-NC-SA-4.0", "all-rights-reserved")
# The licences a version may take with a board that redraws an image under each source licence: share-alike keeps
# its own licence, non-commercial needs a licence that forbids commercial use (an all-rights-reserved course may be
# sold), and no derivatives fits none. A licence the source states
# in words not recognised is left to whoever stated it.
REDRAWN_FITS = {
    "PD": LICENCES, "CC0": LICENCES, "CC-BY": LICENCES, "CC-BY-SA": ("CC-BY-SA-4.0",),
    "CC-BY-NC": ("CC-BY-NC-SA-4.0",), "CC-BY-NC-SA": ("CC-BY-NC-SA-4.0",),
}
# The data fields a version carries of each kind of block; a field not listed is left out of a bundle and of an install.
_TASK = (*challenge.new(), "pretest", "milestone", "transfer", "form", "helper", "imported")
SHIPPED = {
    "prose": ("imported",),
    "example": ("imported",),
    "quiz": ("card", "kind", "options", "categories", "answer", "pretest", "form", "translation", "number", "of", "answer_key",
             "explanation", "misconceptions", "imported"),
    "challenge": (*_TASK, "card", "variant_of", "comparison", "writing", "spoken", "teachback", "fluency", "words", "structure", "lang"),
    "exercise": (*_TASK, "files", "run", "last_run", "completions", "solution_files"),
    "figure": ("svg", "alt", "credits", "teaches", "diagram", "frames", "board", "restored", "imported"),
    "plot": ("spec", "alt", "teaches", "imported"),
    "widget": ("spec", "widget", "alt", "teaches", "imported"),
    "outline": ("steps", "at", "added", "cards", "imported"),
    "reading": ("title", "lang", "glossary", "added", "targets", "known", "story", "episode", "imported"),
    "vocab": ("lang", "rounds", "current", "tier", "imported"),
    "board": ("script", "doc", "teaches", "redrawn", "gist", "imported"),
    "model": ("glb", "parts", "hidden", "legend", "alt", "teaches", "imported"),
}
BLOCK_KINDS = tuple(SHIPPED)
LESSON_PHASES = ("lesson", "practice")
# What a bundle may weigh, packed and unpacked; a source alone may be 50 MB and a course holds 200 MB of them.
BUNDLE_LIMIT = 256 * 1024 * 1024
UNPACKED_LIMIT = 512 * 1024 * 1024
MANIFEST_LIMIT = 32 * 1024 * 1024
ASSETS_LIMIT = 2000
# A figure in a bundle: an animation of stages of up to 120,000 characters each, with room to spare.
FIGURE_LIMIT = 1_440_000
_ASSET = re.compile(r"assets/[0-9a-f]{64}")
# `[the sum](#board-<block>-<part>)` in lesson text: a part of a handwritten board, by the board's block
_BOARD_LINK = re.compile(r"\(#board-(\d+)-([^\s)]+)")
# `[the peak](#plot-<block>-x=3.2)` in lesson text: the point of a plot nearest x, by the plot's block
_PLOT_LINK = re.compile(r"(\(#plot-)(\d+)(-x=)", re.I)

KeyStr = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]
HashStr = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class Unit(BaseModel):
    key: KeyStr
    module: str = Field(max_length=300)
    title: str = Field(min_length=1, max_length=300)
    kind: Literal["concept", "practice"]
    written: bool
    needs: list[KeyStr] = Field(default=[], max_length=50)
    hash: HashStr


class Milestone(BaseModel):
    unit: KeyStr
    deliverable: str = Field(max_length=4000)


class Capstone(BaseModel):
    module: str = Field(max_length=300)
    title: str = Field(max_length=300)
    brief: str = Field(max_length=20000)
    folder: str = Field(max_length=200)
    milestones: list[Milestone] = Field(max_length=100)


class Misconception(BaseModel):
    """A wrong option and the belief that leads to it; a pair, not a mapping, so an edit to the option's text reaches both."""
    option: str = Field(max_length=20000)
    belief: str = Field(max_length=2000)


class Card(BaseModel):
    key: KeyStr
    unit: KeyStr | None = None
    question: str = Field(min_length=1, max_length=20000)
    kind: Literal["choice", "open", "sort"]
    options: list = Field(max_length=50)
    answer_key: str = Field(max_length=20000)
    explanation: str = Field(max_length=20000)
    scheduled: bool
    vocab: bool
    lemma: str | None = Field(default=None, max_length=200)
    lang: str | None = Field(default=None, max_length=20)
    translation: str = Field(default="", max_length=20000)
    misconceptions: list[Misconception] = Field(default=[], max_length=50)


class Block(BaseModel):
    key: KeyStr
    kind: Literal[BLOCK_KINDS]  # type: ignore[valid-type]
    markdown: str = Field(max_length=200000)
    data: dict | None = None


class Lesson(BaseModel):
    key: KeyStr
    unit: KeyStr | None = None
    title: str = Field(min_length=1, max_length=300)
    phase: Literal[LESSON_PHASES]  # type: ignore[valid-type]
    summary: str = Field(default="", max_length=4000)
    blocks: list[Block] = Field(max_length=500)


class File(BaseModel):
    path: str = Field(min_length=1, max_length=500)
    asset: HashStr


class Section(BaseModel):
    title: str = Field(max_length=1000)
    text: str


class Source(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    asset: HashStr
    sections: list[Section] = Field(max_length=20000)


class Credit(BaseModel):
    topic: str = Field(max_length=300)
    version: HashStr
    number: int


class Version(BaseModel):
    number: int = Field(ge=1)
    notes: str = Field(max_length=4000)
    licence: Literal[LICENCES]  # type: ignore[valid-type]
    forkable: bool
    published: str = Field(max_length=40)
    credits: list[Credit] = Field(max_length=100)
    lineage: KeyStr | None = None


class Course(BaseModel):
    topic: str = Field(min_length=1, max_length=300)
    lang: str | None = Field(default=None, max_length=20)
    details: str | None = Field(default=None, max_length=20000)
    hours: float | None = None
    mechanism: str | None = Field(default=None, max_length=100)
    ranking: list = Field(default=[], max_length=50)
    prerequisites: bool = False
    cover: str | None = None
    cover_alt: str | None = Field(default=None, max_length=1000)


class Manifest(BaseModel):
    schema_: Literal[1] = Field(alias="schema")
    course: Course
    version: Version
    units: list[Unit] = Field(max_length=1000)
    capstones: list[Capstone] = Field(max_length=100)
    lessons: list[Lesson] = Field(max_length=2000)
    cards: list[Card] = Field(max_length=20000)
    files: list[File] = Field(max_length=2000)
    sources: list[Source] = Field(max_length=20)
    setup: list[str] = Field(max_length=100)


def canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _block_data(block: dict, card_keys: dict[int, str], authored: bool = False) -> dict | None:
    """A block's material without the author's record; a quiz names its card and a variant its original by key, a figure
    keeps its drawing."""
    if not block["data"]:
        return None
    raw = json.loads(block["data"])
    if block["kind"] in ("figure", "board"):
        raw = board.without_answers(raw, authored)
    data = {k: v for k, v in db._fresh(raw, authored).items() if k in SHIPPED[block["kind"]]}
    if raw.get("card_id") is not None:
        data["card"] = card_keys.get(int(raw["card_id"]))
    if data.pop("variant_of", None) is not None:
        data |= {"variant_of": v["original_key"] for v in db.variants(db.lesson(block["lesson_id"])["course_id"]) if v["id"] == block["id"]}
    if block["kind"] in challenge.KINDS and (locked := db.locked(block["id"])):
        data["max_hints"] = locked["max_hints"]  # the locked hints stay here, and the length they gave the ladder
    if block["kind"] == "quiz":
        data |= db.locked(block["id"])  # a fork ships an imported quiz as it came, answered or not
    if block["kind"] == "model":
        data["glb"] = Path(raw.get("url") or "").stem
    return data


def _starters(block: dict, workspace: Path) -> tuple[dict[str, str], list[str]]:
    """An exercise's starter files: kept with the block since starters were recorded, else the files as they are on
    disk now, which may hold the author's own work; the second list names those."""
    data = json.loads(block["data"] or "{}")
    if isinstance(data.get("starter"), dict):
        return {p: c for p, c in data["starter"].items() if isinstance(c, str)}, []
    found = {p: course_files.read_text(workspace, p) for p in data.get("files", [])}
    found = {p: c for p, c in found.items() if c is not None}
    return found, list(found)


def finished_lessons(course_id: int) -> set[int]:
    return {r["id"] for r in db.rows(
        "SELECT DISTINCT l.id FROM lessons l JOIN blocks b ON b.lesson_id = l.id WHERE l.course_id = ? AND b.kind = 'done' "
        "AND l.phase IN ('lesson', 'practice')", course_id,
    )}


def written_units(course_id: int) -> set[int]:
    """The units whose lesson reached its end or was written in full for offline study: only these carry lessons and
    cards into a version; the rest of the map ships as coming later."""
    done = finished_lessons(course_id)
    return {r["concept_id"] for r in db.rows(
        f"SELECT concept_id FROM lessons WHERE course_id = ? AND concept_id IS NOT NULL "
        f"AND (prepared_offline = 1 OR id IN ({','.join('?' * len(done))}))", course_id, *done,
    )}


def publishable(course_id: int) -> bool:
    """Whether a version would carry any lesson: one finished, or a unit written in full for offline study."""
    return bool(finished_lessons(course_id) or written_units(course_id))


def setup_commands(course_id: int) -> list[str]:
    """The commands the author allowed internet for that ended well, in order, each once."""
    seen = []
    for r in db.rows(
        "SELECT command FROM commands WHERE course_id = ? AND origin = 'network' AND consent = 'allowed' AND exit_code = 0 ORDER BY id",
        course_id,
    ):
        if r["command"] not in seen:
            seen.append(r["command"])
    return seen


def preview(course_id: int) -> dict:
    """What publishing would carry, for the author to check first: the sources to choose from, the exercises whose
    starter files come from the workspace as it is now, and the setup commands."""
    course = db.course(course_id)
    workspace = db.WORKSPACE / course["slug"]
    from_disk = []
    for b in db.rows(
        "SELECT b.*, l.title AS lesson FROM blocks b JOIN lessons l ON l.id = b.lesson_id "
        "WHERE l.course_id = ? AND b.kind = 'exercise' AND l.phase IN ('lesson', 'practice') ORDER BY b.id",
        course_id,
    ):
        _, disk = _starters(b, workspace)
        if disk and b["lesson_id"] in finished_lessons(course_id):
            from_disk.append({"block": b["id"], "lesson": b["lesson"], "files": disk})
    return {
        "sources": [{"id": s["id"], "name": s["name"], "size": s["size"]} for s in db.sources(course_id) if s["status"] == "ready"],
        "from_workspace": from_disk,
        "setup": setup_commands(course_id),
        "written": len(written_units(course_id)),
        "units": len(db.concepts(course_id)),
        "versions": versions(course_id),
        "forked_from": _origin(course),
        "licences": list(LICENCES),
        "clashes": licence_clashes(course_id),
    }


def licence_clashes(course_id: int) -> dict[str, list[str]]:
    """The titles of the redrawn images on the boards a version would carry that each licence does not fit, by licence."""
    clashes: dict[str, dict[str, None]] = {}
    for source in _redrawn_sources(course_id):
        for lic in set(LICENCES) - _redrawn_fits(source["licence"]):
            clashes.setdefault(lic, {})[source["title"]] = None
    return {lic: list(titles) for lic, titles in clashes.items()}


def _redrawn_fits(stated: str) -> set[str]:
    """The licences a version may take with an image under the stated licence: what any licence it names fits."""
    ids = redraw.licence_ids(stated)
    return {lic for i in ids for lic in REDRAWN_FITS.get(i, ())} if ids else set(LICENCES)


def _redrawn_sources(course_id: int) -> list[dict]:
    written, finished = written_units(course_id), finished_lessons(course_id)
    boards = db.rows(
        "SELECT b.data, l.id, l.concept_id FROM blocks b JOIN lessons l ON l.id = b.lesson_id "
        "WHERE l.course_id = ? AND b.kind = 'board' AND l.phase IN ('lesson', 'practice') ORDER BY l.id, b.position, b.id",
        course_id,
    )
    return [s for b in boards if _ships(b, written, finished) for s in redraw.sources(json.loads(b["data"] or "{}").get("redrawn"))]


def _ships(lesson: dict, written: set[int], finished: set[int]) -> bool:
    return lesson["concept_id"] in written or (lesson["concept_id"] is None and lesson["id"] in finished)


def _origin(course: dict) -> dict | None:
    if not course.get("source_version"):
        return None
    v = db.row("SELECT * FROM versions WHERE hash = ?", course["source_version"])
    return v and {"topic": v["topic"], "number": v["number"], "hash": v["hash"], "forkable": bool(v["forkable"])}


def versions(course_id: int) -> list[dict]:
    return [
        {k: v[k] for k in ("hash", "number", "notes", "licence", "forkable", "published", "written", "units")}
        for v in db.rows("SELECT * FROM versions WHERE course_id = ? ORDER BY number DESC", course_id)
    ]


def _lessons(course_id: int, written: set[int], unit_keys: dict[int, str], card_keys: dict[int, str], workspace: Path, authored: bool) -> tuple[list[dict], dict[str, str]]:
    """The written lessons with their blocks, and the starter files their exercises begin from."""
    lessons, files, finished = [], {}, finished_lessons(course_id)
    for lesson in db.rows("SELECT * FROM lessons WHERE course_id = ? AND phase IN ('lesson', 'practice') ORDER BY id", course_id):
        if not _ships(lesson, written, finished):
            continue
        blocks, summary = _lesson_blocks(lesson["id"], card_keys, workspace, files, authored)
        lessons.append({"key": lesson["key"], "unit": unit_keys.get(lesson["concept_id"]), "title": lesson["title"], "phase": lesson["phase"], "summary": summary, "blocks": blocks})
    return lessons, files


def _card_row(k: dict, unit_keys: dict[int, str]) -> dict:
    return {
        "key": k["key"], "unit": unit_keys.get(k["concept_id"]), "question": k["question"], "kind": k["kind"],
        "options": json.loads(k["options"]), "answer_key": k["answer_key"], "explanation": k["explanation"],
        "scheduled": bool(k["scheduled"]), "vocab": bool(k["vocab"]), "lemma": k["lemma"], "lang": k["lang"], "translation": k["translation"] or "",
    } | _beliefs(k)


def _chosen_sources(course_id: int, sources: list[int], source_dir: Path, asset) -> list[dict]:
    """The ready sources the author chose to ship, each file stored as an asset."""
    chosen = []
    for s in db.sources(course_id):
        if s["id"] not in sources or s["status"] != "ready":
            continue
        path = next((source_dir / str(course_id)).glob(f"{s['id']}-*"), None)
        if not path:
            continue
        sections = db.rows("SELECT title, text FROM source_sections WHERE source_id = ? ORDER BY id", s["id"])
        chosen.append({"name": s["name"], "asset": asset(path.read_bytes()), "sections": sections})
    return chosen


def _hash_units(manifest: dict) -> None:
    for u in manifest["units"]:
        u["hash"] = sha(canonical({
            "unit": {k: u[k] for k in ("module", "title", "kind")},
            "lessons": [{k: v for k, v in x.items() if k != "key"} for x in manifest["lessons"] if x["unit"] == u["key"]],
            "cards": [{k: v for k, v in c.items() if k != "key"} for c in manifest["cards"] if c["unit"] == u["key"]],
        }))


def _lesson_blocks(lesson_id: int, card_keys: dict[int, str], workspace: Path, files: dict[str, str], authored: bool) -> tuple[list[dict], str]:
    """A lesson's blocks as manifest rows and its closing summary; its exercises' starter files go into files."""
    blocks, summary = [], ""
    for b in db.rows("SELECT * FROM blocks WHERE lesson_id = ? ORDER BY position, id", lesson_id):
        if b["kind"] == "done":
            summary = b["markdown"]
        if b["kind"] not in BLOCK_KINDS:
            continue
        data = _block_data(b, card_keys, authored)
        if b["kind"] == "model" and not (models.DIGEST.fullmatch(data["glb"]) and models.path(data["glb"]).exists()):
            title = db.row("SELECT title FROM lessons WHERE id = ?", lesson_id)["title"]
            raise Unpublishable(f"the 3D model {b['markdown']!r} in the lesson {title!r} has lost its file")
        if b["kind"] == "exercise":
            starters, _ = _starters(b, workspace)
            files.update(starters)
        blocks.append({"key": b["key"], "kind": b["kind"], "markdown": b["markdown"], "data": data})
    return blocks, summary


def build(
    course_id: int, *, notes: str, licence: str, forkable: bool, sources: list[int], source_dir: Path, edits: list[dict] = (),
) -> tuple[dict, dict[str, bytes], list[int]]:
    """The manifest of the course as it is now with the author's accepted edits made, the assets it names, and the
    ids of the edits whose text the course no longer holds."""
    course = db.course(course_id)
    assets: dict[str, bytes] = {}

    def asset(data: bytes) -> str:
        digest = sha(data)
        assets[digest] = data
        return digest

    units = db.concepts(course_id)
    unit_keys = {u["id"]: u["key"] for u in units}
    written = written_units(course_id)
    needs = db.needs(course_id)
    private = db.private_cards(course_id)
    cards = [k for k in db.rows("SELECT * FROM cards WHERE course_id = ? AND parent_id IS NULL ORDER BY id", course_id)
             if (k["concept_id"] is None or k["concept_id"] in written) and k["id"] not in private]
    card_keys = {k["id"]: k["key"] for k in cards}
    lessons, files = _lessons(course_id, written, unit_keys, card_keys, db.WORKSPACE / course["slug"], course["mode"] == "teacher")
    unit_rows = [
        {"key": u["key"], "module": u["module"], "title": u["title"], "kind": u["kind"], "written": u["id"] in written,
         "needs": [unit_keys[n] for n in needs.get(u["id"], []) if n in unit_keys]}
        for u in units
    ]
    credits = _lineage_credits(course)
    number = (db.row("SELECT MAX(number) AS n FROM versions WHERE course_id = ?", course_id)["n"] or 0) + 1
    manifest = {
        "schema": SCHEMA,
        "course": {"topic": course["topic"], "lang": course["lang"], "details": course["details"], "hours": course["hours"],
                   "mechanism": course["mechanism"], "ranking": course["ranking"], "prerequisites": bool(course["prerequisites"]),
                   "cover": course["cover"], "cover_alt": course["cover_alt"]},
        "version": {"number": number, "notes": notes.strip(), "licence": licence, "forkable": forkable,
                    "published": datetime.now(timezone.utc).isoformat(timespec="seconds"), "credits": credits, "lineage": course["key"]},
        "units": unit_rows,
        "capstones": _capstone_rows(course_id, unit_keys),
        "lessons": lessons,
        "cards": [_card_row(k, unit_keys) for k in cards],
        "files": [{"path": p, "asset": asset(c.encode())} for p, c in sorted(files.items())],
        "sources": _chosen_sources(course_id, sources, source_dir, asset),
        "setup": setup_commands(course_id),
    }
    for digest in {b["data"]["glb"] for x in lessons for b in x["blocks"] if b["kind"] == "model"}:
        asset(models.path(digest).read_bytes())
    stale = [e["id"] for e in edits if not apply_edit(manifest, assets, e)]
    _drop_broken_legends(manifest)
    _hash_units(manifest)
    Manifest.model_validate(manifest)
    return manifest, assets, stale


def _lineage_credits(course: dict) -> list[dict]:
    """A course copied from a version credits that version and everything it credited."""
    origin = db.row("SELECT * FROM versions WHERE hash = ?", course["source_version"]) if course.get("source_version") else None
    return [*json.loads(origin["credits"]), {"topic": origin["topic"], "version": origin["hash"], "number": origin["number"]}] if origin else []


def _capstone_rows(course_id: int, unit_keys: dict[int, str]) -> list[dict]:
    return [
        {"module": c["module"], "title": c["title"], "brief": c["brief"], "folder": c["folder"],
         "milestones": [{"unit": unit_keys[m["concept_id"]], "deliverable": m["deliverable"]} for m in c["milestones"] if m["concept_id"] in unit_keys]}
        for c in db.capstones(course_id)
    ]


# --- Edits: exact replacements the author accepted for the version, never made in the course itself -----------------
EDIT_TARGETS = ("block", "card", "file", "course", "summary")
COURSE_FIELDS = ("topic", "details", "cover_alt")
# a figure's drawing, the keys of a quiz's card and a variant's original, and a model's file and node names are not read or
# edited as text
_NOT_TEXT = ("svg", "card", "variant_of", "glb", "node", "hidden")
BOARD_INK = ("doc", "script")  # nor a board's script and ink


def _beliefs(card: dict) -> dict:
    """A card's wrong-option beliefs as manifest pairs; only a card that names some carries the field, so a unit
    without any hashes as it did before beliefs existed and an upgrade keeps it."""
    beliefs = json.loads(card["misconceptions"])
    return {"misconceptions": [{"option": o, "belief": b} for o, b in beliefs.items()]} if beliefs else {}


def _strings(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [s for v in value for s in _strings(v)]
    if isinstance(value, dict):
        return [s for k, v in value.items() if k not in _NOT_TEXT for s in _strings(v)]
    return []


def _swap(value, old: str, new: str):
    if isinstance(value, str):
        return value.replace(old, new)
    if isinstance(value, list):
        return [_swap(v, old, new) for v in value]
    if isinstance(value, dict):
        return {k: v if k in _NOT_TEXT else _swap(v, old, new) for k, v in value.items()}
    return value


def _editable(block: dict) -> dict | None:
    """A block's data an edit may read and change: all of it, but for a board's script and ink."""
    if block["kind"] != "board" or not block["data"]:
        return block["data"]
    return {k: v for k, v in block["data"].items() if k not in BOARD_INK}


def _json(text: str) -> bool:
    try:
        json.loads(text)
    except ValueError:
        return False
    return True


def _card_text(card: dict) -> dict:
    return {k: card[k] for k in ("question", "options", "answer_key", "explanation", "translation", "misconceptions") if k in card}


def texts(manifest: dict, assets: dict[str, bytes]) -> dict[tuple[str, str], str]:
    """Every piece of the version an edit may touch, by (target, ref), with the text it holds."""
    out = {("course", f): manifest["course"][f] for f in COURSE_FIELDS if manifest["course"].get(f)}
    for lesson in manifest["lessons"]:
        if lesson["summary"]:
            out["summary", lesson["key"]] = lesson["summary"]
        for b in lesson["blocks"]:
            out["block", b["key"]] = "\n".join(_strings([b["markdown"], _editable(b)]))
    for c in manifest["cards"]:
        out["card", c["key"]] = "\n".join(_strings(_card_text(c)))
    for f in manifest["files"]:
        out["file", f["path"]] = assets[f["asset"]].decode(errors="replace")
    return out


def apply_edit(manifest: dict, assets: dict[str, bytes], edit: dict) -> bool:
    """Make one edit everywhere in its piece; False when the piece is gone or no longer holds the old text."""
    target, ref, old, new = edit["target"], edit["ref"], edit["old"], edit["new"]
    if old not in texts(manifest, assets).get((target, ref), ""):
        return False
    if target == "course":
        manifest["course"][ref] = manifest["course"][ref].replace(old, new)
    elif target == "summary":
        lesson = next(x for x in manifest["lessons"] if x["key"] == ref)
        lesson["summary"] = lesson["summary"].replace(old, new)
    elif target in ("block", "card"):
        return _edit_card(manifest, target, ref, old, new)
    else:
        _edit_file(manifest, assets, ref, old, new)
    return True


def _card_key(blocks: list[dict], target: str, ref: str) -> str | None:
    return ref if target == "card" else (next(b for b in blocks if b["key"] == ref)["data"] or {}).get("card")


def _edit_card(manifest: dict, target: str, ref: str, old: str, new: str) -> bool:
    """A quiz block shows its card, so the two change together; False when a sort card's key would stop parsing."""
    blocks = [b for x in manifest["lessons"] for b in x["blocks"]]
    card_key = _card_key(blocks, target, ref)
    cards = [c for c in manifest["cards"] if c["key"] == card_key]
    changed = [_swap(_card_text(c), old, new) for c in cards]
    if any(c["kind"] == "sort" and not _json(x["answer_key"]) for c, x in zip(cards, changed)):
        return False
    for c, x in zip(cards, changed):
        c.update(x)
    for b in (b for b in blocks if _shows(b, ref, card_key)):
        b["markdown"], swapped = _swap([b["markdown"], _editable(b)], old, new)
        b["data"] = b["data"] and {**b["data"], **swapped}
    return True


def _shows(block: dict, ref: str, card_key: str | None) -> bool:
    """The block edited, or one showing the card edited."""
    return block["key"] == ref or bool(card_key and (block["data"] or {}).get("card") == card_key)


def _edit_file(manifest: dict, assets: dict[str, bytes], ref: str, old: str, new: str) -> None:
    f = next(x for x in manifest["files"] if x["path"] == ref)
    content = assets[f["asset"]].decode(errors="replace").replace(old, new).encode()
    before, f["asset"] = f["asset"], sha(content)
    assets[f["asset"]] = content
    if all(x["asset"] != before for x in [*manifest["files"], *manifest["sources"]]):
        del assets[before]


def accepted_edits(course_id: int) -> list[dict]:
    return db.rows("SELECT * FROM publish_edits WHERE course_id = ? AND status = 'accepted' ORDER BY id", course_id)


class TooLarge(ValueError):
    """A version over the size a bundle may have, which no one could import."""


class Unpublishable(ValueError):
    """A version that cannot carry a block the course shows: a 3D model whose file is gone."""


def publish(course_id: int, *, notes: str, licence: str, forkable: bool, sources: list[int], source_dir: Path, store: Path,
            again: bool = False) -> dict:
    """Freeze the course as its next version, with the edits the author accepted: the bundle lands in store, named by
    the version id. again: asked again at once, so the latest version is given back when this one would be the same."""
    manifest, assets, stale = build(course_id, notes=notes, licence=licence, forkable=forkable, sources=sources,
                                    source_dir=source_dir, edits=accepted_edits(course_id))
    if again and (latest := _unchanged(course_id, manifest, store)):
        return {"hash": latest["hash"], "number": latest["number"], "size": (store / f"{latest['hash']}.zip").stat().st_size, "stale": len(stale)}
    version_hash, data = pack(manifest, assets)
    _open_zip(data)
    store.mkdir(parents=True, exist_ok=True)
    (store / f"{version_hash}.zip").write_bytes(data)
    v = manifest["version"]
    db.conn.execute(
        "INSERT INTO versions (hash, course_id, number, topic, notes, licence, forkable, credits, setup, written, units, published, lineage) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (version_hash, course_id, v["number"], manifest["course"]["topic"], v["notes"], licence, int(forkable), json.dumps(v["credits"]),
         json.dumps(manifest["setup"]), sum(u["written"] for u in manifest["units"]), len(manifest["units"]), v["published"], v["lineage"]),
    )
    return {"hash": version_hash, "number": v["number"], "size": len(data), "stale": len(stale)}


def _unchanged(course_id: int, manifest: dict, store: Path) -> dict | None:
    """The course's latest version when the manifest would be it again under the next number."""
    latest = db.row("SELECT hash, number, published FROM versions WHERE course_id = ? ORDER BY number DESC LIMIT 1", course_id)
    if not latest or not (store / f"{latest['hash']}.zip").exists():
        return None
    again = {**manifest, "version": {**manifest["version"], "number": latest["number"], "published": latest["published"]}}
    return latest if sha(canonical(again)) == latest["hash"] else None


def pack(manifest: dict, assets: dict[str, bytes]) -> tuple[str, bytes]:
    """The version id and the zip; the same manifest and assets always pack to the same bytes."""
    body = canonical(manifest)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in [("manifest.json", body), *sorted((f"assets/{h}", d) for h, d in assets.items())]:
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, data)
    return sha(body), out.getvalue()


def _assets(z: zipfile.ZipFile, names: list[str]) -> dict[str, bytes]:
    """Every asset of the bundle, each checked against the hash that names it."""
    assets = {}
    for name in names:
        if name == "manifest.json":
            continue
        content = z.read(name)
        if sha(content) != name.removeprefix("assets/"):
            raise ValueError("an asset does not match its name")
        assets[name.removeprefix("assets/")] = content
    return assets


def _check_units(manifest: Manifest) -> None:
    """Every unit the manifest names is one it holds, and no unwritten unit comes with lessons or cards."""
    keys = {u.key for u in manifest.units}
    if any(n not in keys for u in manifest.units for n in u.needs) or any(
        x.unit and x.unit not in keys for x in [*manifest.lessons, *manifest.cards]
    ) or any(m.unit not in keys for c in manifest.capstones for m in c.milestones):
        raise ValueError("the manifest names units it does not hold")
    unwritten = {u.key for u in manifest.units if not u.written}
    if any(x.unit in unwritten for x in [*manifest.lessons, *manifest.cards]):
        raise ValueError("the manifest holds lessons for units it says are not written")


def _open_zip(data: bytes) -> tuple[zipfile.ZipFile, list[str]]:
    """The bundle's zip and its file names, once its size, its count and its names are a bundle's."""
    if len(data) > BUNDLE_LIMIT:
        raise TooLarge("the bundle is larger than 256 MB")
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ValueError("not a course bundle (not a zip file)") from None
    infos = z.infolist()
    if len(infos) > ASSETS_LIMIT + 1 or sum(i.file_size for i in infos) > UNPACKED_LIMIT:
        raise TooLarge("the bundle holds too much")
    names = [i.filename for i in infos]
    if "manifest.json" not in names or any(n != "manifest.json" and not _ASSET.fullmatch(n) for n in names):
        raise ValueError("not a course bundle (unexpected files inside)")
    return z, names


def _read_manifest(z: zipfile.ZipFile) -> tuple[bytes, Manifest]:
    if z.getinfo("manifest.json").file_size > MANIFEST_LIMIT:
        raise ValueError("the manifest is too large")
    body = z.read("manifest.json")
    try:
        return body, Manifest.model_validate_json(body)
    except ValidationError as e:
        raise ValueError(f"the manifest does not hold a course: {e.errors()[0]['loc']} {e.errors()[0]['msg']}") from None


def unpack(data: bytes) -> tuple[str, Manifest, dict[str, bytes]]:
    """Read and check a bundle from anyone: its size, its names, every asset against its hash and every one the
    manifest names. Raises ValueError with what is wrong."""
    z, names = _open_zip(data)
    body, manifest = _read_manifest(z)
    assets = _assets(z, names)
    named = {f.asset for f in manifest.files} | {s.asset for s in manifest.sources}
    if missing := named - assets.keys():
        raise ValueError(f"{len(missing)} assets the manifest names are missing")
    _check_units(manifest)
    _check_models(manifest, assets)
    return sha(body), manifest, assets


def _model_blocks(manifest: Manifest) -> list[Block]:
    return [b for x in manifest.lessons for b in x.blocks if b.kind == "model"]


def _check_models(manifest: Manifest, assets: dict[str, bytes]) -> None:
    """Every model names a GLB the bundle holds, with a mesh and a node for each part it labels."""
    for b in _model_blocks(manifest):
        data = b.data or {}
        raw = assets.get(data.get("glb")) if isinstance(data.get("glb"), str) else None
        if raw is None or len(raw) > models.MAX_BYTES:
            raise ValueError("a model names a file the bundle does not hold")
        _check_parts(data, _gltf(raw))
        if _legend(data) and not _coloured(raw):
            raise ValueError("a model has a legend but its vertices have no colours")


def _gltf(raw: bytes) -> GLTF2:
    try:
        gltf = GLTF2.load_from_bytes(raw)
    except (struct.error, ValueError, OSError, TypeError, KeyError):
        gltf = None
    if gltf is None or not gltf.meshes:
        raise ValueError("a model is not a binary glTF with a mesh")
    return gltf


def _check_parts(data: dict, gltf: GLTF2) -> None:
    parts, hidden = data.get("parts"), data.get("hidden", [])
    if not isinstance(parts, list) or not all(isinstance(p, dict) and isinstance(p.get("node"), str) and isinstance(p.get("label"), str) for p in parts):
        raise ValueError("a model's parts are not node names with labels")
    labels = {p["node"]: p["label"] for p in parts}
    if len(labels) < len(parts):
        raise ValueError("a model labels a node twice")
    models.parts([n.name for n in gltf.nodes if n.name], labels)
    if not isinstance(hidden, list) or not all(isinstance(node, str) for node in hidden):
        raise ValueError("a model's hidden parts are not node names")
    models.hidden_parts(parts, hidden)


def _coloured(raw: bytes) -> bool:
    """models.coloured for a file from anyone, whose primitives may be in no shape glTF knows."""
    try:
        return models.coloured(raw)
    except (AttributeError, TypeError):
        return False


def _legend(data: dict) -> dict:
    """A model's legend as block data, empty without one; raises ValueError when add_model would refuse it."""
    return {"legend": models.legend(models.Legend.model_validate(data["legend"]))} if "legend" in data else {}


def _drop_broken_legends(manifest: dict) -> None:
    """An edit may leave a legend no install takes; the model then ships without its colour bar."""
    for data in [b["data"] for x in manifest["lessons"] for b in x["blocks"] if b["kind"] == "model"]:
        try:
            _legend(data)
        except ValueError:
            del data["legend"]


def _write_models(manifest: Manifest, assets: dict[str, bytes]) -> None:
    for b in _model_blocks(manifest):
        raw = assets[b.data["glb"]]
        url = models.store(raw)
        if credit := models.credit(raw):
            db.conn.execute("UPDATE blocks SET data = json_set(data, '$.credit', ?) WHERE kind = 'model' AND json_extract(data, '$.url') = ?", (credit, url))


def _clean_completions(completions: object) -> list[dict]:
    if not isinstance(completions, list):
        return []
    clean = []
    for c in completions[:30]:
        try:
            clean.append(course_files.Completion.model_validate(c).model_dump())
        except ValidationError:
            pass
    return clean


def _clean_board(data: dict) -> dict:
    """A board's script, ink document and the sources of the images it redraws; raises ValueError when the script or
    the doc is not in the shape wise-board gives. A gist mark is dropped: from a bundle it would stop the reader's own
    recap boards being written."""
    script, doc = data.get("script"), data.get("doc")
    if not isinstance(script, str) or len(script.encode()) > wiseboard.MAX_SCRIPT or not wiseboard.valid_doc(doc):
        raise ValueError("a board is not one wise-board drew")
    return {"script": script, "doc": doc} | ({"redrawn": found} if (found := redraw.sources(data.get("redrawn"))) else {})


def _unworked(block: Block) -> dict:
    """The fields a version carries, as posed: a bundle may come with its author's work on the block, or a made-up one."""
    data = {k: v for k, v in (block.data or {}).items() if k in SHIPPED[block.kind]}
    if block.kind in challenge.KINDS:
        data.setdefault("attempts", [])
    try:
        return db._fresh(data, authored=True)
    except (LookupError, TypeError):
        raise ValueError("a vocabulary check holds rounds in an unknown shape") from None


def _clean_block(block: Block, card_ids: dict[str, int]) -> dict | None:
    """A block from someone else, made safe to show and to hand to the tutor. A variant's original is left out: _add_content
    sets it once every block is in the course."""
    data = _unworked(block)
    data.pop("variant_of", None)
    teaches = data.pop("teaches", None)
    if block.kind == "figure":
        data = {"svg": figures.clean(str(data.get("svg", "")), limit=FIGURE_LIMIT), "alt": str(data.get("alt", ""))[:2000],
                "credits": data.get("credits") if isinstance(data.get("credits"), list) else []}
    if block.kind == "widget":
        data = {"spec": data.get("spec"), "widget": widgets.resolve(data.get("spec")), "alt": str(data.get("alt", ""))[:2000]}
    if block.kind == "board":
        data = _clean_board(data)
    if block.kind == "model":
        hidden = models.hidden_parts(data["parts"], data.get("hidden", []))
        data = {"url": f"/api/models/{data['glb']}.glb", "parts": [{"node": p["node"], "label": p["label"].strip()} for p in data["parts"]],
                "alt": str(data.get("alt", ""))[:2000], **({"hidden": hidden} if hidden else {}), **_legend(data)}
    if block.kind in ("figure", "plot", "widget", "board", "model") and isinstance(teaches, dict):
        data["teaches"] = {k: str(teaches.get(k, ""))[:figures.TEACHES_CHARS] for k in figures.Teaches.model_fields}
    if block.kind == "exercise" and "completions" in data:
        data["completions"] = _clean_completions(data["completions"])
    if block.kind == "quiz":
        key = data.pop("card", None)
        if key not in card_ids:
            raise ValueError("a quiz names a card the bundle does not hold")
        data["card_id"] = card_ids[key]
    data["imported"] = True
    return data


def record_version(version_hash: str, manifest: Manifest) -> None:
    """The versions row of a bundle from elsewhere, once."""
    v, c = manifest.version, manifest.course
    db.conn.execute(
        "INSERT INTO versions (hash, course_id, number, topic, notes, licence, forkable, credits, setup, written, units, published, lineage) "
        "VALUES (?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(hash) DO NOTHING",
        (version_hash, v.number, c.topic, v.notes, v.licence, int(v.forkable), json.dumps([x.model_dump() for x in v.credits]),
         json.dumps(manifest.setup), sum(u.written for u in manifest.units), len(manifest.units), v.published, v.lineage),
    )


def _add_card(course_id: int, k, unit_ids: dict[str, int]) -> int:
    return db.conn.execute(
        "INSERT INTO cards (course_id, concept_id, question, kind, options, answer_key, explanation, scheduled, vocab, lemma, lang, translation, "
        "misconceptions, origin, key) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'imported', ?)",
        (course_id, unit_ids.get(k.unit), k.question, k.kind, json.dumps(k.options), k.answer_key, k.explanation,
         int(k.scheduled), int(k.vocab), k.lemma, k.lang, k.translation, json.dumps({m.option: m.belief for m in k.misconceptions}), k.key),
    ).lastrowid


def _imported_data(course_id: int, b, card_ids: dict[str, int], starters: dict[str, str]) -> dict:
    data = _clean_block(b, card_ids)
    if data.get("teachback"):
        data["card_id"] = db.hidden_card(course_id, data.pop("card", None))
        if data["card_id"] is None:
            raise ValueError("a teach-back names a card the bundle does not hold as its hidden card")
    if b.kind == "exercise" and isinstance(data.get("files"), list):
        data["starter"] = {p: starters[p] for p in data["files"] if isinstance(p, str) and p in starters}
    return data


def _add_block(lesson_id: int, course_id: int, b, card_ids: dict[str, int], starters: dict[str, str]) -> tuple[int, str, dict]:
    data = _imported_data(course_id, b, card_ids, starters)
    markdown = db.ticked_as_at(b.markdown, data) if b.kind == "outline" else b.markdown
    locked = db.lock(data) if b.kind in challenge.KINDS else None
    if b.kind == "quiz":
        data, came = db.keyless(data), data
        locked = {k: v for k, v in came.items() if k not in data or data[k] != v}
    block_id = db.conn.execute(
        "INSERT INTO blocks (lesson_id, kind, markdown, data, key, locked) VALUES (?, ?, ?, ?, ?, ?)",
        (lesson_id, b.kind, markdown, json.dumps(data), b.key, json.dumps(locked) if locked else None),
    ).lastrowid
    db.conn.execute("UPDATE blocks SET position = ? WHERE id = ?", (block_id, block_id))
    return block_id, markdown, data


def _add_lesson(course_id: int, lesson, unit_ids: dict[str, int], card_ids: dict[str, int], starters: dict[str, str],
                variants: dict[int, str | None]) -> None:
    lesson_id = db.conn.execute(
        "INSERT INTO lessons (course_id, title, phase, concept_id, session_id, key, summary) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (course_id, lesson.title, lesson.phase, unit_ids.get(lesson.unit), str(uuid.uuid4()), lesson.key, lesson.summary),
    ).lastrowid
    added = []
    for b in lesson.blocks:
        block_id, markdown, data = _add_block(lesson_id, course_id, b, card_ids, starters)
        added.append((block_id, b.kind, markdown, data))
        original = (b.data or {}).get("variant_of")
        if b.kind == "challenge" and isinstance(original, str):  # a number is ignored: it is the author's block id
            variants[block_id] = original
    _relink(added)


def _add_content(course_id: int, manifest: Manifest, assets: dict[str, bytes], units: set[str | None] | None, unit_ids: dict[str, int],
                 variants: dict[int, str | None] | None = None) -> None:
    """The cards and lessons of the given units (None stands for those of no unit; units None for all of them). variants:
    the variants the course keeps, with the key of each one's original, None for one it does not hold. An exercise keeps
    the version's files it starts from, for the learner's changes to be shown against."""
    variants = dict(variants or {})
    starters = {f.path: assets[f.asset].decode(errors="replace") for f in manifest.files}
    card_ids = {r["key"]: r["id"] for r in db.rows("SELECT id, key FROM cards WHERE course_id = ?", course_id)}
    for k in manifest.cards:
        if units is None or k.unit in units:
            card_ids[k.key] = _add_card(course_id, k, unit_ids)
    for lesson in manifest.lessons:
        if units is None or lesson.unit in units:
            _add_lesson(course_id, lesson, unit_ids, card_ids, starters, variants)
    _point_variants(course_id, manifest, variants)


def _element(ref: str) -> str:
    return unquote(ref).split(".", 1)[0]


def _named(ref: str) -> str | None:
    """The element a board link's part names, when its author named it: an unnamed one (`#eq2`) may be another
    element on the board that shipped, drawn without the answers."""
    element = _element(ref)
    return element if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", element) else None


def _rewrite(blocks: list[tuple[int, str]], point, pin) -> None:
    """Each block's text with its board links passed through point and its plot links through pin, saved when changed."""
    for i, markdown in blocks:
        if (linked := _PLOT_LINK.sub(pin, _BOARD_LINK.sub(point, markdown))) != markdown:
            db.conn.execute("UPDATE blocks SET markdown = ? WHERE id = ?", (linked, i))


def _relink(blocks: list[tuple[int, str, str, dict]]) -> None:
    """Point a lesson's links to named parts of its boards, and to points of its plots, at the blocks they are now. The
    author's board is the one board of the lesson holding every part the links to it name; a link that finds none, or
    more than one, stays. Plots have no named parts: when the plots the links name are as many as the lesson's, the
    author's ids rise with the plots' order, so each goes to the plot of its rank; otherwise the plot links stay."""
    boards = {i: {e["id"] for e in data["doc"]["elements"]} for i, kind, _, data in blocks if kind == "board"}
    named: dict[str, set[str]] = {}
    for _, _, markdown, _ in blocks:
        for block, ref in _BOARD_LINK.findall(markdown):
            if name := _named(ref):
                named.setdefault(block, set()).add(name)
    found = {block: hits[0] for block, names in named.items() if len(hits := [i for i, ids in boards.items() if names <= ids]) == 1}

    plots = [i for i, kind, _, _ in blocks if kind == "plot"]
    numbers = sorted({int(n) for _, _, markdown, _ in blocks for _, n, _ in _PLOT_LINK.findall(markdown)})
    ranked = dict(zip(numbers, plots)) if len(numbers) == len(plots) else {}

    def point(m: re.Match) -> str:
        return f"(#board-{found[m[1]]}-{m[2]}" if m[1] in found and _named(m[2]) else m[0]

    def pin(m: re.Match) -> str:
        return f"{m[1]}{ranked[int(m[2])]}{m[3]}" if int(m[2]) in ranked else m[0]

    _rewrite([(i, markdown) for i, _, markdown, _ in blocks], point, pin)


def relink_copy(course_id: int, block_map: dict[int, int]) -> None:
    """Point a copied course's links to boards and plots at the copy's blocks, by the map of old to new block ids, across
    its lessons. A board link moves only when the copied board holds the element it names: a text may name one that its
    board never held. Such a link, and one to a block the copy left out, stays as it was."""
    blocks = db.rows("SELECT b.id, b.kind, b.markdown, b.data FROM blocks b JOIN lessons l ON l.id = b.lesson_id WHERE l.course_id = ?", course_id)
    elements = {}
    for r in blocks:
        doc = json.loads(r["data"] or "{}").get("doc") if r["kind"] == "board" else None
        if isinstance(doc, dict) and isinstance(doc.get("elements"), list):
            elements[r["id"]] = {e.get("id") for e in doc["elements"] if isinstance(e, dict)}

    def point(m: re.Match) -> str:
        new = block_map.get(int(m[1]))
        return f"(#board-{new}-{m[2]}" if _element(m[2]) in elements.get(new, ()) else m[0]

    def pin(m: re.Match) -> str:
        return f"{m[1]}{new}{m[3]}" if (new := block_map.get(int(m[2]))) else m[0]

    _rewrite([(r["id"], r["markdown"]) for r in blocks], point, pin)


def _point_variants(course_id: int, manifest: Manifest, variants: dict[int, str | None]) -> None:
    """Point each variant at the course's block of its key, when a practice unit could vary that block. What the manifest
    says of a block settles that before any variant is pointed, so the order of the blocks does not matter."""
    refused = {b.key for x in manifest.lessons for b in x.blocks if not challenge.variable(b.kind, b.data or {})}
    held = db.rows("SELECT b.id, b.key, b.kind, b.data FROM blocks b JOIN lessons l ON l.id = b.lesson_id WHERE l.course_id = ?", course_id)
    originals = {r["key"]: r["id"] for r in held if r["key"] not in refused and challenge.variable(r["kind"], json.loads(r["data"] or "{}"))}
    for variant, key in variants.items():
        db.set_original(variant, originals.get(key))


def _add_capstones(course_id: int, manifest: Manifest, unit_ids: dict[str, int], done: set[str] = frozenset()) -> None:
    for k in manifest.capstones:
        capstone_id = db.conn.execute(
            "INSERT INTO capstones (course_id, module, title, brief, folder) VALUES (?, ?, ?, ?, ?)",
            (course_id, k.module, k.title, k.brief, k.folder),
        ).lastrowid
        db.conn.executemany(
            "INSERT INTO milestones (capstone_id, concept_id, deliverable, done) VALUES (?, ?, ?, ?)",
            [(capstone_id, unit_ids[m.unit], m.deliverable, int(m.unit in done)) for m in k.milestones],
        )


def _add_sources(course_id: int, manifest: Manifest, assets: dict[str, bytes], source_dir: Path, have: set[str] = frozenset()) -> list[tuple[Path, bytes]]:
    """The sources' rows, but for the names the course has already; returns the files to write once the rows hold."""
    files = []
    for s in manifest.sources:
        name = Path(s.name).name
        if name in have:
            continue
        source_id = db.conn.execute(
            "INSERT INTO sources (course_id, name, size, status, sections) VALUES (?, ?, ?, 'ready', ?)",
            (course_id, name, len(assets[s.asset]), len(s.sections)),
        ).lastrowid
        db.conn.executemany(
            "INSERT INTO source_sections (source_id, title, text) VALUES (?, ?, ?)", [(source_id, x.title, x.text) for x in s.sections],
        )
        files.append((source_dir / str(course_id) / f"{source_id}-{name}", assets[s.asset]))
    return files


def _write_sources(files: list[tuple[Path, bytes]]) -> None:
    for path, content in files:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)


def install(profile_id: int, version_hash: str, manifest: Manifest, assets: dict[str, bytes], source_dir: Path) -> dict:
    """A new course of the profile in replay mode, made from the bundle, all or nothing for the rows; returns it."""
    c = manifest.course
    cover = figures.clean(c.cover) if c.cover else None
    db.conn.execute("BEGIN IMMEDIATE")
    try:
        record_version(version_hash, manifest)
        slug = db._free_slug(c.topic)
        course_id = db.conn.execute(
            "INSERT INTO courses (topic, slug, profile_id, mechanism, lang, ranking, details, hours, started, mode, prerequisites, cover, cover_alt, source_version, setup) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, 'replay', ?, ?, ?, ?, ?)",
            (c.topic, slug, profile_id, c.mechanism, c.lang, json.dumps(c.ranking) if c.ranking else None, c.details, c.hours,
             int(c.prerequisites), cover, c.cover_alt if cover else None, version_hash,
             json.dumps([{"command": command, "status": "asked"} for command in manifest.setup])),
        ).lastrowid
        db.create_lesson(course_id, "Interview", "interview")
        unit_ids = {}
        for position, u in enumerate(manifest.units):
            unit_ids[u.key] = db.conn.execute(
                "INSERT INTO concepts (course_id, module, title, known, position, kind, key, unwritten) VALUES (?, ?, ?, 0, ?, ?, ?, ?)",
                (course_id, u.module, u.title, position, u.kind, u.key, int(not u.written)),
            ).lastrowid
        db.conn.executemany(
            "INSERT OR IGNORE INTO concept_needs (concept_id, needs_id) VALUES (?, ?)",
            [(unit_ids[u.key], unit_ids[n]) for u in manifest.units for n in u.needs],
        )
        _add_capstones(course_id, manifest, unit_ids)
        _add_content(course_id, manifest, assets, None, unit_ids)
        source_files = _add_sources(course_id, manifest, assets, source_dir)
        _write_models(manifest, assets)
        db.conn.execute("COMMIT")
    except Exception:
        db.conn.execute("ROLLBACK")
        raise
    course = db.course(course_id)
    workspace = db.workspace(course["slug"])
    refused = [f.path for f in manifest.files if not course_files.write_text(workspace, f.path, assets[f.asset].decode(errors="replace"))]
    _write_sources(source_files)
    return {**course, "refused_files": refused}


# --- Upgrades: a course played from a version moves to a newer one of the same line, keeping what did not change ----
_stored: dict[str, Manifest] = {}


def stored(store: Path, version_hash: str) -> Manifest | None:
    """The manifest of a bundle in the store; it was checked when it came in, and a version never changes."""
    if version_hash not in _stored:
        path = store / f"{version_hash}.zip"
        if not path.exists():
            return None
        with zipfile.ZipFile(path) as z:
            _stored[version_hash] = Manifest.model_validate_json(z.read("manifest.json"))
    return _stored[version_hash]


def newer(course: dict, store: Path) -> dict | None:
    """The newest version of the line the course plays, past the one it plays, when its bundle is in the store."""
    if course["mode"] != "replay" or not course["source_version"]:
        return None
    current = db.row("SELECT * FROM versions WHERE hash = ?", course["source_version"])
    if not current or not current["lineage"]:
        return None
    v = db.row("SELECT * FROM versions WHERE lineage = ? AND number > ? ORDER BY number DESC LIMIT 1", current["lineage"], current["number"])
    return v if v and (store / f"{v['hash']}.zip").exists() else None


def _loose(manifest: Manifest | None) -> bytes | None:
    """The lessons and cards of no unit, as one piece: they are kept or replaced together."""
    if manifest is None:
        return None
    return canonical({"lessons": [x.model_dump() for x in manifest.lessons if x.unit is None],
                      "cards": [x.model_dump() for x in manifest.cards if x.unit is None]})


def changes(course_id: int, old: Manifest | None, new: Manifest) -> dict:
    """Which units an upgrade keeps (same key, same content), restarts (changed), adds and removes, by key."""
    have = {c["key"] for c in db.concepts(course_id)}
    before = {u.key: u.hash for u in old.units} if old else {}
    plan = {"kept": [], "restarted": [], "added": [], "removed": sorted(have - {u.key for u in new.units})}
    for u in new.units:
        plan["added" if u.key not in have else "kept" if before.get(u.key) == u.hash else "restarted"].append(u.key)
    plan["loose"] = _loose(old) == _loose(new)
    return plan


def _dropped(course_id: int, concepts: dict[str, dict], plan: dict, old: Manifest | None) -> tuple[list[int], list[int]]:
    """The lessons and cards that go: those of restarted and removed units, and the loose ones when those changed."""
    dropped = [concepts[k]["id"] for k in [*plan["restarted"], *plan["removed"]]]
    marks = ",".join("?" * len(dropped))
    lesson_ids = [r["id"] for r in db.rows(f"SELECT id FROM lessons WHERE concept_id IN ({marks})", *dropped)] if dropped else []
    card_ids = [r["id"] for r in db.rows(f"SELECT id FROM cards WHERE concept_id IN ({marks})", *dropped)] if dropped else []
    if not plan["loose"] and old:
        loose_lessons, loose_cards = _loose_rows(course_id, old)
        lesson_ids += loose_lessons
        card_ids += loose_cards
    return lesson_ids, card_ids


def _loose_rows(course_id: int, old: Manifest) -> tuple[list[int], list[int]]:
    """The lessons and cards outside any unit that came from the old version."""
    keys = [x.key for x in old.lessons if x.unit is None], [x.key for x in old.cards if x.unit is None]
    return (
        [r["id"] for r in db.rows("SELECT id, key FROM lessons WHERE course_id = ? AND concept_id IS NULL", course_id) if r["key"] in keys[0]],
        [r["id"] for r in db.rows("SELECT id, key FROM cards WHERE course_id = ? AND concept_id IS NULL", course_id) if r["key"] in keys[1]],
    )


def _put_units(course_id: int, new: Manifest, concepts: dict[str, dict], redo: set[str]) -> dict[str, int]:
    """Update the units the course keeps, add the new ones, and return every unit's id by key."""
    unit_ids = {}
    for position, u in enumerate(new.units):
        if u.key in concepts:
            unit_ids[u.key] = concepts[u.key]["id"]
            db.conn.execute(
                "UPDATE concepts SET module = ?, title = ?, kind = ?, position = ?, unwritten = ?, known = CASE WHEN ? THEN 0 ELSE known END WHERE id = ?",
                (u.module, u.title, u.kind, position, int(not u.written), u.key in redo, unit_ids[u.key]),
            )
        else:
            unit_ids[u.key] = db.conn.execute(
                "INSERT INTO concepts (course_id, module, title, known, position, kind, key, unwritten) VALUES (?, ?, ?, 0, ?, ?, ?, ?)",
                (course_id, u.module, u.title, position, u.kind, u.key, int(not u.written)),
            ).lastrowid
    return unit_ids


def _setup_steps(course: dict, new: Manifest) -> list[dict]:
    steps = json.loads(course["setup"]) if course["setup"] else []
    steps += [{"command": command, "status": "asked"} for command in new.setup if command not in {s["command"] for s in steps}]
    return steps


def _update_course(course: dict, version_hash: str, new: Manifest, old: Manifest | None) -> None:
    """The course row from the new version. A topic the learner renamed stays theirs; setup steps are added, never dropped."""
    c, before = new.course, old.course if old else None
    steps = _setup_steps(course, new)
    cover = figures.clean(c.cover) if c.cover else None
    db.conn.execute(
        "UPDATE courses SET topic = ?, details = ?, hours = ?, mechanism = ?, ranking = ?, prerequisites = ?, cover = ?, cover_alt = ?, "
        "setup = ?, source_version = ?, skipped_version = NULL WHERE id = ?",
        (c.topic if before is None or course["topic"] == before.topic else course["topic"], c.details, c.hours, c.mechanism,
         json.dumps(c.ranking) if c.ranking else None, int(c.prerequisites), cover, c.cover_alt if cover else None,
         json.dumps(steps), version_hash, course["id"]),
    )


def upgrade(course_id: int, version_hash: str, new: Manifest, assets: dict[str, bytes], old: Manifest | None, source_dir: Path) -> dict:
    """Move a replayed course to a newer version: kept units keep their lessons, cards, answers and marks; changed units
    start again from the new version; new ones are added and removed ones go. All or nothing for the rows."""
    # IMMEDIATE: the plan is read from the course as it is when the rows are written
    db.conn.execute("BEGIN IMMEDIATE")
    try:
        course = db.course(course_id)
        plan = changes(course_id, old, new)
        concepts = {c["key"]: c for c in db.concepts(course_id)}
        redo = {*plan["restarted"], *plan["added"]}
        lesson_ids, card_ids = _dropped(course_id, concepts, plan, old)
        dropped_models, dropped_podcasts = models.urls(lesson_ids), speech.podcast_ids(lesson_ids)
        done = _done_milestones(course_id, plan["kept"])
        original_keys = {v["id"]: v["original_key"] for v in db.variants(course_id)}
        kept_variants = {b["id"]: original_keys.get(b["id"]) for b in db.rows(
            "SELECT b.id, b.lesson_id FROM blocks b JOIN lessons l ON l.id = b.lesson_id "
            "WHERE l.course_id = ? AND json_extract(b.data, '$.variant_of') IS NOT NULL", course_id,
        ) if b["lesson_id"] not in lesson_ids}
        record_version(version_hash, new)
        db.drop_content(lesson_ids, card_ids)
        db.conn.execute("DELETE FROM capstones WHERE course_id = ?", (course_id,))
        db.conn.executemany("DELETE FROM concepts WHERE id = ?", [(concepts[k]["id"],) for k in plan["removed"]])
        unit_ids = _put_units(course_id, new, concepts, redo)
        _replace_needs(course_id, new, unit_ids)
        _add_capstones(course_id, new, unit_ids, done)
        _add_content(course_id, new, assets, redo | (set() if plan["loose"] else {None}), unit_ids, kept_variants)
        _update_course(course, version_hash, new, old)
        source_files = _add_sources(course_id, new, assets, source_dir, {s["name"] for s in db.sources(course_id)})
        _write_models(new, assets)
        db.conn.execute("COMMIT")
    except Exception:
        db.conn.execute("ROLLBACK")
        raise
    speech.remove_podcasts(dropped_podcasts)
    refused = _write_starters(course["slug"], new, assets, redo)
    _write_sources(source_files)
    models.remove_unnamed(dropped_models)
    return {**{k: plan[k] for k in ("kept", "restarted", "added", "removed")}, "refused_files": refused}


def _done_milestones(course_id: int, kept: list[str]) -> set[str]:
    return {r["key"] for r in db.rows(
        "SELECT c.key FROM milestones m JOIN concepts c ON c.id = m.concept_id WHERE c.course_id = ? AND m.done = 1", course_id,
    ) if r["key"] in kept}


def _replace_needs(course_id: int, new: Manifest, unit_ids: dict[str, int]) -> None:
    db.conn.execute("DELETE FROM concept_needs WHERE concept_id IN (SELECT id FROM concepts WHERE course_id = ?)", (course_id,))
    db.conn.executemany(
        "INSERT OR IGNORE INTO concept_needs (concept_id, needs_id) VALUES (?, ?)",
        [(unit_ids[u.key], unit_ids[n]) for u in new.units for n in u.needs],
    )


def _write_starters(slug: str, new: Manifest, assets: dict[str, bytes], redo: set[str]) -> list[str]:
    """A restarted unit's exercises start from their new starter files; the rest are written only where nothing is.
    The paths the workspace refused."""
    workspace = db.workspace(slug)
    fresh = {path for x in new.lessons if x.unit in redo for b in x.blocks if b.kind == "exercise" for path in (b.data or {}).get("files", [])}
    return [
        f.path for f in new.files
        if (f.path in fresh or course_files.read_text(workspace, f.path) is None)
        and not course_files.write_text(workspace, f.path, assets[f.asset].decode(errors="replace"))
    ]
