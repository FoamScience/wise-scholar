"""A photo or shaded figure in the course workspace, drawn again as SVG with named parts by a redraw turn of its own, for
a board's svg element. A board script names one as `redraw:<id>`; the drawing is written into the script and the image's
source and licence go with the board, since a redraw is a derivative of the image."""
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from . import art, db, figures, handwork

# Under wise-board's 64 KiB for an svg body, with room left in the script around it.
MAX_CHARS = 32_000
MAX_PARTS = 20
PART = re.compile(r"[a-z][a-z0-9_]{0,63}")
# A licence as its source states it, its long words cut to their Creative Commons codes before it is read for ids
_CODES = ((r"attribution", "by"), (r"share[- ]?alike", "sa"), (r"non[- ]?commercial", "nc"), (r"no[- ]?deriv\w*", "nd"))
_CC = re.compile(r"(?:\bcc|creative commons|licenses/)[- /]?(by(?:[- ](?:nc|sa|nd)\b)*)\b")
_CC0 = re.compile(r"\bcc[- ]?(?:0|zero)\b")
_PD = re.compile(r"\bpublic[- ]domain\b|\bpd\b")
_ND = re.compile(r"\bnd\b")
SOURCE_CHARS = 500
MAX_SOURCES = 16
FOCUS_CHARS = 500
UNPAINTED = {"defs", "clipPath", "mask", "symbol", "marker", "pattern"}
IN_SCRIPT = re.compile(r"^(svg\b[^\n]*?):[ \t]*(?:\n[ \t]+)?redraw:(\d+)[ \t]*$", re.MULTILINE)


def source_problem(file: str, parts: list[str], title: str, author: str, licence: str, source: str, workspace: Path) -> str | None:
    if not licence.strip():
        return "error: give the image's licence; a redraw is a derivative of it"
    if (ids := licence_ids(licence)) and all(i.endswith("ND") for i in ids):
        return f"refused: {licence.strip()} allows no derivatives, so the image cannot be redrawn; find another image"
    if not source.strip():
        return "error: give where the image comes from (its page or the book it is in)"
    if any(len(" ".join(v.split())) > SOURCE_CHARS for v in (title, author, licence, source)):
        return f"error: the title, author, licence and source are each under {SOURCE_CHARS} characters"
    if not title.strip():
        return "error: give the image's title, as its source names it"
    if not image_path(workspace, file):
        return f"error: no image {file} in the course workspace"
    if not 1 <= len(parts) <= MAX_PARTS or len(set(parts)) != len(parts) or not all(PART.fullmatch(p) for p in parts):
        return f"error: a part name is a lowercase word (letters, digits, _), each named once, 1 to {MAX_PARTS} of them"
    return None


def licence_ids(licence: str) -> set[str]:
    """The licences a stated one names, by id: CC-BY with -NC and -SA or -ND, CC0, PD, or ND for derivatives refused
    without a Creative Commons licence named; versions are left out. Empty for one not recognised."""
    text = licence.lower()
    for long, code in _CODES:
        text = re.sub(long, code, text)
    ids = {"CC-" + "-".join(e for e in ("BY", "NC", "SA", "ND") if e.lower() in re.split(r"[- ]", m)) for m in _CC.findall(text)}
    ids |= {"CC0"} if _CC0.search(text) else set()
    ids |= {"PD"} if _PD.search(text) else set()
    return ids or ({"ND"} if _ND.search(text) else set())


def image_path(workspace: Path, file: str) -> Path | None:
    found = (workspace / file).resolve()
    return found if found.is_relative_to(workspace.resolve()) and found.is_file() else None


def picture(workspace: Path, file: str) -> bytes:
    """The image as JPEG, upright and shrunk as a learner's photo is; raises handwork.Unreadable."""
    found = image_path(workspace, file)
    if not found:
        raise handwork.Unreadable(f"{file} is gone from the workspace")
    return handwork.shrink(found.read_bytes())


def start(lesson_id: int, file: str, parts: list[str], focus: str, credit: dict) -> int:
    return db.conn.execute(
        "INSERT INTO redraws (lesson_id, file, parts, focus, source) VALUES (?, ?, ?, ?, ?)",
        (lesson_id, file, json.dumps(parts), focus.strip()[:FOCUS_CHARS], json.dumps(credit)),
    ).lastrowid


def get(redraw_id: int) -> dict | None:
    found = db.row("SELECT * FROM redraws WHERE id = ?", redraw_id)
    return found and found | {"parts": json.loads(found["parts"]), "source": json.loads(found["source"])}


def credit(title: str, author: str, licence: str, source: str) -> dict:
    return {k: " ".join(v.split()) for k, v in (("title", title), ("author", author), ("licence", licence), ("source", source))}


def sources(raw) -> list[dict]:
    """A stored board's redraw sources as credit gives them, the ones in another shape or over SOURCE_CHARS left out: a
    bundle's are untrusted."""
    keys = ("title", "author", "licence", "source")
    if not isinstance(raw, list):
        return []
    fit = [s for s in raw[:MAX_SOURCES] if isinstance(s, dict) and all(isinstance(s.get(k), str) and len(s[k]) <= SOURCE_CHARS for k in keys)]
    return [credit(*(s[k] for k in keys)) for s in fit]


def drawing_problem(svg: str, parts: list[str]) -> tuple[str, str | None]:
    """The drawing made safe, and what keeps it from being kept: no viewBox, too large, or a named part it lacks."""
    try:
        drawing = figures.clean(svg, limit=MAX_CHARS)
    except ValueError as e:
        return "", f"error: {e}"
    if missing := [p for p in parts if p not in _drawn_ids(ET.fromstring(drawing))[0]]:
        return drawing, f"error: the drawing has no part {', '.join(missing)}: give each part's group or shape that id, with lines in it"
    return drawing, None


def _drawn_ids(element: ET.Element) -> tuple[set[str], bool]:
    """The ids of the elements at and under this one that paint something, each a shape or a group holding one, and
    whether this one paints; nothing under a container that only defines (defs, clipPath, mask, ...) paints."""
    local = element.tag.rpartition("}")[2]
    if local in UNPAINTED:
        return set(), False
    ids, paints = set(), local in art.DRAWN
    for child in element:
        inner, child_paints = _drawn_ids(child)
        ids |= inner
        paints = paints or child_paints
    return ids | ({element.get("id")} if paints and element.get("id") else set()), paints


# redraw id -> why its last drawing was not kept, while its turn runs
refusals: dict[int, str] = {}


def keep(redraw_id: int, svg: str) -> None:
    db.conn.execute("UPDATE redraws SET svg = ? WHERE id = ?", (svg, redraw_id))
    refusals.pop(redraw_id, None)


def drop(redraw_id: int) -> None:
    """A redraw whose turn kept no drawing."""
    db.conn.execute("DELETE FROM redraws WHERE id = ? AND svg IS NULL", (redraw_id,))
    refusals.pop(redraw_id, None)


def check_script(svg: str) -> str:
    """A one-element board that draws the redraw, for wise-board to check it as a board will."""
    return f'board "Redraw"\n> The redraw.\nsvg redraw [width=12]:\n{_indented(svg)}\n'


def _indented(svg: str) -> str:
    return "\n".join(f"  {line}" for line in svg.splitlines() if line.strip())


def expand(course_id: int, script: str) -> tuple[str, list[dict]]:
    """The script with each `redraw:<id>` svg body written out, and the sources of the redraws it holds; raises
    ValueError for a redraw that is not this course's or was never drawn."""
    used: list[dict] = []

    def written(m: re.Match) -> str:
        found = get(int(m[2]))
        lesson = found and db.lesson(found["lesson_id"])
        if not lesson or lesson["course_id"] != course_id:
            raise ValueError(f"no redraw {m[2]} in this course")
        if not found["svg"]:
            raise ValueError(f"redraw {m[2]} was never drawn; call redraw_image again")
        if found["source"] not in used:
            used.append(found["source"])
        return f"{m[1]}:\n{_indented(found['svg'])}"

    return IN_SCRIPT.sub(written, script), used


def merged(before: list[dict], more: list[dict]) -> list[dict]:
    return before + [c for c in more if c not in before]
