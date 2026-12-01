import asyncio
import io
import os
import sys
import tempfile
import time
from collections import deque
from types import SimpleNamespace
from uuid import uuid4

import pytest
from PIL import Image

os.environ.setdefault("WISE_SCHOLAR_DB", os.path.join(tempfile.mkdtemp(), "test.db"))

from test_wiseboard import FAKE, TEACHES

from wise_scholar import app, backends, bundle, db, obsidian, redraw as redraws, tutor, wiseboard
from wise_scholar.tools import visuals as visual_tools

CELL = (
    '<svg viewBox="0 0 40 30"><g id="wall"><rect x="1" y="1" width="38" height="28" fill="none"/></g>'
    '<g id="nucleus"><circle cx="20" cy="15" r="5" fill="#333"/></g></svg>'
)
SOURCE = {"title": "Onion cells", "author": "A. Botanist", "licence": "CC BY-SA 4.0", "source": "https://commons.wikimedia.org/wiki/File:Onion.jpg"}
NO_NUCLEUS = '<svg viewBox="0 0 4 3"><g id="wall"><line x1="0" y1="0" x2="4" y2="0"/></g><g id="nucleus"/></svg>'


@pytest.fixture
def fake(tmp_path, monkeypatch):
    path = tmp_path / "wise-board"
    path.write_text(f"#!{sys.executable}\n{FAKE}")
    path.chmod(0o755)
    monkeypatch.setenv(wiseboard.ENV, str(path))
    monkeypatch.setattr(app.hub, "publish", lambda course, event: None)
    # a redraw turn that took a turn slot would wait here forever
    monkeypatch.setattr(app, "_turn_slots", asyncio.Semaphore(0))
    monkeypatch.setattr(app, "_turn_clock", deque())
    monkeypatch.setattr(db, "WORKSPACE", tmp_path / "workspace")
    yield path
    wiseboard.stop()


def lesson_with_photo() -> dict:
    who = db.conn.execute("INSERT INTO profiles (name) VALUES (?)", (f"Redraw {uuid4()}",)).lastrowid
    course = db.create_course("Plant cells", who)["id"]
    db.conn.execute("UPDATE courses SET started = 1 WHERE id = ?", (course,))
    lesson = db.lesson(db.create_lesson(course, "The cell wall", "lesson", None))
    photo = io.BytesIO()
    Image.new("RGB", (60, 40), "white").save(photo, "PNG")
    (db.workspace(lesson["slug"]) / "onion.png").write_bytes(photo.getvalue())
    return lesson


def _context(token: str):
    return SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(headers={backends.TURN_HEADER: token})))


def model(monkeypatch, seen: list, svgs: list[str], final: dict | None = None, raises: Exception | None = None):
    """The backend's model in a redraw turn: it looks at the photo, then keeps each drawing in turn, through the tools as
    a backend calls them, bound to the turn's token."""
    async def run_turn(prompt, session_id, resume, name, cwd, phase, token):
        assert phase == "redraw"
        seen.append(prompt)
        call = tutor.mcp._tool_manager.call_tool
        args = {"lesson_id": int(prompt.split("lesson_id=")[1].split()[0]), "redraw_id": int(prompt.split("redraw_id=")[1].split()[0])}
        seen.append(await call("view_redraw_source", args, _context(token)))
        for svg in svgs:
            seen.append(await call("keep_redraw", args | {"svg": svg}, _context(token)))
        if raises:
            raise raises
        yield final or {"type": "turn.done", "ok": True}

    monkeypatch.setattr(app, "backend", SimpleNamespace(run_turn=run_turn))


def redraw(lesson: dict, **given) -> str:
    args = {"file": "onion.png", "parts": ["wall", "nucleus"], **SOURCE} | given
    return asyncio.run(asyncio.wait_for(visual_tools.redraw_image(lesson["id"], **args), 30))


def rows(lesson: dict) -> int:
    return db.row("SELECT COUNT(*) AS n FROM redraws WHERE lesson_id = ?", lesson["id"])["n"]


def test_a_photo_is_redrawn_by_its_own_turn_and_the_board_carries_its_source(fake, monkeypatch):
    lesson = lesson_with_photo()
    seen = []
    model(monkeypatch, seen, [NO_NUCLEUS, CELL.replace("</svg>", "<script>x</script></svg>"), CELL])
    reply = redraw(lesson, focus="the wall and the nucleus")
    prompt, looked, missing, scripted, kept = seen
    assert f"[state] lesson_id={lesson['id']} redraw_id=" in prompt
    assert "[parts] wall, nucleus" in prompt and "[focus] the wall and the nucleus" in prompt
    assert looked[0].startswith("The image onion.png") and looked[1].to_image_content().mime_type == "image/jpeg"
    assert missing == "error: the drawing has no part nucleus: give each part's group or shape that id, with lines in it"
    assert scripted == "error: scripts are not allowed in a figure"
    assert kept == "kept; end the turn"
    redraw_id = int(reply.split()[1])
    assert reply == f"redraw {redraw_id} is ready, with parts wall, nucleus. Put it on a board as an svg element whose body is redraw:{redraw_id}, e.g. `svg cell [width=12]: redraw:{redraw_id}`; its source is credited under the board."
    assert ("redraw", lesson["id"]) not in tutor.turns and len(app._turn_clock) == 1

    script = f'board "Cells"\ntitle t: Onion cells\n> The wall holds the cell.\nsvg cell below t [width=12]: redraw:{redraw_id}\n'
    assert asyncio.run(visual_tools.add_board(lesson["id"], script, TEACHES)).startswith("shown as board")
    board = db.blocks(lesson["id"])[-1]
    assert "redraw:" not in board["data"]["script"]
    assert "svg cell below t [width=12]:\n  <svg " in board["data"]["script"] and 'id="nucleus"' in board["data"]["script"]
    assert board["data"]["redrawn"] == [SOURCE]
    more = f"> Once more.\nsvg again below cell:\n  redraw:{redraw_id}\n"
    assert asyncio.run(visual_tools.extend_board(board["id"], more)).startswith(f"board {board['id']} extended")
    assert db.block(board["id"])["data"]["redrawn"] == [SOURCE]
    assert asyncio.run(visual_tools.extend_board(board["id"], "> Again.\nsvg s: redraw:999999\n")) == "error: no redraw 999999 in this course"
    assert db.block(board["id"])["data"]["script"].count("<svg ") == 2

    line = "*Redrawn from [Onion cells](https://commons.wikimedia.org/wiki/File:Onion.jpg) (A. Botanist, CC BY-SA 4.0)*\n"
    full = db.lesson(lesson["id"]) | {"blocks": db.blocks(lesson["id"]), "messages": []}
    for inline in (False, True):
        note = "".join(obsidian.Vault(lesson["course_id"], inline=inline, boards={board["id"]: ["<svg/>"]}).lesson_text(full, chat=False, kinds=("board",)))
        assert "![" in note and note.count(line) == 1
    assert obsidian._redrawn([SOURCE | {"source": "Raven, Biology of Plants, p. 12"}]) == "*Redrawn from Onion cells, Raven, Biology of Plants, p. 12 (A. Botanist, CC BY-SA 4.0)*\n"

    shipped = bundle._block_data(db.row("SELECT * FROM blocks WHERE id = ?", board["id"]), {})
    assert shipped["redrawn"] == [SOURCE]
    monkeypatch.setattr(wiseboard, "valid_doc", lambda doc: True)
    imported = bundle._clean_board(shipped | {"redrawn": [SOURCE, "junk", {"title": 1}, SOURCE | {"source": "x" * 501}]})
    assert imported["redrawn"] == [SOURCE] and "redrawn" not in bundle._clean_board(shipped | {"redrawn": "junk"})


def test_a_redraw_that_gives_no_drawing_says_why_and_leaves_no_row(fake, monkeypatch):
    lesson = lesson_with_photo()
    model(monkeypatch, [], [NO_NUCLEUS])
    assert redraw(lesson) == (
        "error: no redraw: its last drawing was refused: the drawing has no part nucleus: give each part's group or shape "
        "that id, with lines in it. Call again, or draw the figure yourself"
    )
    seen = []
    in_defs = '<svg viewBox="0 0 4 3"><defs><g id="nucleus"><circle r="1"/></g></defs><g id="wall"><line x2="4"/></g></svg>'
    model(monkeypatch, seen, [in_defs])
    assert redraw(lesson).startswith("error: no redraw: its last drawing was refused: the drawing has no part nucleus:")
    assert seen[-1].startswith("error: the drawing has no part nucleus:")
    model(monkeypatch, [], [])
    assert redraw(lesson) == "error: no redraw: the redraw turn kept no drawing. Call again, or draw the figure yourself"
    model(monkeypatch, [], [NO_NUCLEUS], raises=RuntimeError("the backend crashed"))
    with pytest.raises(RuntimeError, match="the backend crashed"):
        redraw(lesson)
    model(monkeypatch, [], [], {"type": "turn.done", "ok": False, "error": "the model is overloaded"})
    assert redraw(lesson) == "error: no redraw: the redraw turn failed: the model is overloaded. Call again, or draw the figure yourself"
    model(monkeypatch, [], [], {"type": "turn.done", "ok": False, "error": "stopped"})
    assert redraw(lesson).startswith("error: no redraw: the redraw turn was stopped.")
    assert rows(lesson) == 0 and redraws.refusals == {}


def test_a_redraw_never_waits_for_the_hourly_allowance_inside_the_call(fake, monkeypatch):
    lesson = lesson_with_photo()
    seen = []
    model(monkeypatch, seen, [CELL])
    monkeypatch.setattr(app, "TURNS_PER_HOUR", 1)
    app._turn_clock.append(time.monotonic())
    assert redraw(lesson) == (
        "error: no redraw: this server's hourly turn limit is reached, so no redraw turn ran; try again later. "
        "Call again, or draw the figure yourself"
    )
    assert seen == [] and rows(lesson) == 0 and len(app._turn_clock) == 1


def test_a_redraw_is_refused_without_its_source_or_against_its_licence(fake, monkeypatch):
    lesson = lesson_with_photo()
    model(monkeypatch, [], [])
    assert redraw(lesson, licence=" ") == "error: give the image's licence; a redraw is a derivative of it"
    assert redraw(lesson, source="") == "error: give where the image comes from (its page or the book it is in)"
    assert redraw(lesson, source="https://example.org/" + "x" * 500) == "error: the title, author, licence and source are each under 500 characters"
    assert redraw(lesson, licence="CC BY-ND 4.0").startswith("refused: CC BY-ND 4.0 allows no derivatives")
    assert redraw(lesson, file="../elsewhere.png") == "error: no image ../elsewhere.png in the course workspace"
    assert redraw(lesson, parts=["Wall", "bad-name"]).startswith("error: a part name is a lowercase word")
    assert asyncio.run(visual_tools.add_board(lesson["id"], 'board "x"\nsvg s: redraw:999999\n', TEACHES)) == "error: no redraw 999999 in this course"


def test_a_gist_board_is_measured_with_its_redraws_written_out(fake):
    lesson = lesson_with_photo()
    redraw_id = redraws.start(lesson["id"], "onion.png", ["wall"], "", SOURCE)
    big = '<svg viewBox="0 0 10 10"><g id="wall">' + '<line x1="0" y1="0" x2="10" y2="10"/>' * 150 + "</g></svg>"
    redraws.keep(redraw_id, big)
    script = f'board "Cells"\n> The wall.\nsvg cell: redraw:{redraw_id}\n'
    assert len(script.encode()) < visual_tools.GIST_SCRIPT < len(big)
    tutor.turn_started(lesson, "gist-tok", kind="gist")
    try:
        reply = asyncio.run(tutor.mcp._tool_manager.call_tool(
            "add_board", {"lesson_id": lesson["id"], "script": script, "teaches": TEACHES.model_dump()}, _context("gist-tok"),
        ))
    finally:
        tutor.turn_ended(("gist", lesson["id"]))
    assert reply == f"error: a gist board's script stays under {visual_tools.GIST_SCRIPT} bytes; keep to the few claims that carry the lesson"


def test_each_named_part_draws_something_outside_defs():
    def missing(svg: str) -> str | None:
        return redraws.drawing_problem(svg, ["wall"])[1]

    assert missing('<svg viewBox="0 0 1 1"><g id="wall"/></svg>') is not None
    assert missing('<svg viewBox="0 0 1 1"><g id="wall"><g/></g></svg>') is not None
    assert missing('<svg viewBox="0 0 1 1"><defs><path id="wall" d="M0 0h1"/></defs></svg>') is not None
    assert missing('<svg viewBox="0 0 1 1"><defs><path id="wall" d="M0 0h1"/></defs><g id="wall"><rect width="1" height="1"/></g></svg>') is None
    assert missing('<svg viewBox="0 0 1 1"><g id="wall"><g><line x2="1"/></g></g></svg>') is None
    assert missing('<svg viewBox="0 0 1 1"><rect id="wall" width="1" height="1"/></svg>') is None
    for container in ("clipPath", "mask", "symbol", "marker", "pattern"):
        assert missing(f'<svg viewBox="0 0 1 1"><{container} id="c"><rect id="wall" width="1" height="1"/></{container}></svg>') is not None


def test_a_redraw_turn_calls_only_its_own_tools_on_sonnet():
    assert tutor._serves("keep_redraw", "redraw") and tutor._serves("view_redraw_source", "redraw")
    assert not tutor._serves("keep_redraw", "lesson") and not tutor._serves("add_board", "redraw")
    assert backends.CLAUDE_MODELS["redraw"] == "sonnet" and "redraw" in backends.ALONE
