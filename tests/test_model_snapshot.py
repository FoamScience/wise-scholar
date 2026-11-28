import asyncio
import base64
import io
import os
import re
import tempfile
import zipfile
from pathlib import Path

os.environ.setdefault("WISE_SCHOLAR_DB", os.path.join(tempfile.mkdtemp(), "test.db"))

import pytest  # noqa: E402
from PIL import Image  # noqa: E402
from test_model_blocks import glb  # noqa: E402

from wise_scholar import app, db, figures, handout, model_snapshot, models, obsidian  # noqa: E402
from wise_scholar.routes import media  # noqa: E402
from wise_scholar.tools import visuals as visual_tools  # noqa: E402

REAL_DRAW = model_snapshot._draw
TEACHES = figures.Teaches(claim="The hub carries the blades.", notice="Look where the blades meet the hub.", limits="Blades are drawn flat.")


def modelled(*names: str) -> dict:
    who = db.conn.execute("INSERT INTO profiles (name) VALUES (?)", (f"Snap {' '.join(names)}",)).lastrowid
    course = db.create_course("Pumps", who)
    db.conn.execute("UPDATE courses SET started = 1 WHERE id = ?", (course["id"],))
    lesson = db.create_lesson(course["id"], "Impellers", "lesson", None)
    (db.workspace(course["slug"]) / "impeller.glb").write_bytes(glb(*names))
    reply = asyncio.run(visual_tools.add_model(lesson, "impeller.glb", "The impeller", "an impeller with [two] blades", {"hub": "Hub"}, TEACHES))
    [block] = [b for b in db.blocks(lesson) if b["kind"] == "model"]
    return {"course": course["id"], "lesson": lesson, "block": block, "digest": Path(block["data"]["url"]).stem, "reply": reply}


def drawn_by(monkeypatch, *outcomes) -> list[str]:
    """_draw answers with each outcome in turn (bytes, None, or an exception to raise); returns the digests asked."""
    asked, left = [], list(outcomes)

    async def draw(digest: str) -> bytes | None:
        asked.append(digest)
        outcome = left.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(model_snapshot, "_draw", draw)
    return asked


def vault(course: int) -> dict[str, bytes]:
    z = zipfile.ZipFile(io.BytesIO(obsidian.export(course, {})))
    return {name: z.read(name) for name in z.namelist()}


def lesson_note(files: dict[str, bytes]) -> str:
    return next(v.decode() for k, v in files.items() if "/Lessons/" in k and k.endswith(".md"))


def test_a_shown_model_is_drawn_once_beside_its_glb_and_printed_as_that_picture():
    m = modelled("hub", "blade")
    assert m["reply"] == f"shown as model {m['block']['id']}"
    picture = model_snapshot.path(m["digest"])
    assert picture == models.path(m["digest"]).with_suffix(".png") and picture.exists()
    assert asyncio.run(media.model_png(m["digest"])).path == picture
    assert not list(models.MODELS.glob("*.part"))

    files = vault(m["course"])
    [attached] = [k for k in files if k.endswith(f"/attachments/model-{m['block']['id']}.png")]
    assert files[attached] == picture.read_bytes()
    assert f"![[{attached}]]\n*The impeller*\n*" in lesson_note(files) and "Blades are drawn flat." in lesson_note(files)

    student = handout.markdown(m["lesson"], solutions=False)
    [inline] = re.findall(r"!\[an impeller with \(two\) blades\]\(data:image/png;base64,([^)]+)\)\n\*The impeller\*", student)
    assert base64.b64decode(inline) == picture.read_bytes()

    text, image = asyncio.run(visual_tools.view_model(m["block"]["id"]))
    assert text == f"Model {m['block']['id']} as printed: The impeller" and image.path == picture


def test_a_model_already_drawn_is_not_drawn_again(monkeypatch):
    m = modelled("hub", "shaft")

    async def again(digest: str) -> bytes:
        raise AssertionError("drawn twice")

    monkeypatch.setattr(model_snapshot, "_draw", again)
    assert asyncio.run(model_snapshot.render(m["block"]["data"]["url"])) is True


def test_calls_for_one_model_share_one_drawing(monkeypatch):
    m = modelled("hub", "rotor")
    model_snapshot.path(m["digest"]).unlink()
    asked = []

    async def slow(digest: str) -> bytes:
        asked.append(digest)
        await asyncio.sleep(0.05)
        return b"png"

    monkeypatch.setattr(model_snapshot, "_draw", slow)

    async def both():
        return await asyncio.gather(*(model_snapshot.render(m["block"]["data"]["url"]) for _ in range(3)))

    assert asyncio.run(both()) == [True, True, True] and asked == [m["digest"]]
    assert model_snapshot.path(m["digest"]).read_bytes() == b"png"


def test_a_missing_picture_is_drawn_once_more_when_asked_for(monkeypatch):
    asked = drawn_by(monkeypatch, RuntimeError("WebGL is not available"), b"later")
    m = modelled("hub", "impeller eye")
    assert "no picture of it could be drawn" in m["reply"]
    text, image = asyncio.run(visual_tools.view_model(m["block"]["id"]))
    assert image.path == model_snapshot.path(m["digest"]) and image.path.read_bytes() == b"later"
    assert asyncio.run(media.model_png(m["digest"])).path == image.path and len(asked) == 2


@pytest.mark.parametrize("failure", [RuntimeError("WebGL is not available"), None])
def test_a_model_that_does_not_draw_keeps_its_alt_text(monkeypatch, failure):
    asked = drawn_by(monkeypatch, failure, failure)
    m = modelled("hub", f"vane {failure}")
    assert m["reply"] == (
        f"shown as model {m['block']['id']}; no picture of it could be drawn, so the book, hand-outs and Obsidian export "
        "print its alt text in its place: when the alt text does not say alone what the model shows, say it in the lesson text"
    )
    assert not model_snapshot.path(m["digest"]).exists()
    for wrong in (m["digest"], m["digest"], "0" * 64, "../" + m["digest"]):
        with pytest.raises(app.HTTPException, match="no picture of this model"):
            asyncio.run(media.model_png(wrong))
    assert asked == [m["digest"]] * 2, "drawn at add_model, then once more when first asked for, never again"

    files = vault(m["course"])
    assert not any("/attachments/model-" in k for k in files)
    assert "an impeller with \\[two\\] blades\n*The impeller*\n" in lesson_note(files)
    student = handout.markdown(m["lesson"], solutions=False)
    assert "an impeller with \\[two\\] blades\n*The impeller*\n" in student and "data:image/png" not in student
    assert asyncio.run(visual_tools.view_model(m["block"]["id"])) == ["error: this model could not be drawn as a picture; the book and hand-outs print its alt text"]
    assert asyncio.run(visual_tools.view_model(10**9)) == [f"error: no model with id {10**9}"]


# Needs Playwright with a Chromium and a built snapshot page: `make pdf`, then the web build, or point
# WISE_SCHOLAR_SNAPSHOT_DIST at a build elsewhere. Software WebGL, no GPU.
SNAPSHOT_DIST = Path(os.environ.get("WISE_SCHOLAR_SNAPSHOT_DIST", model_snapshot.PAGE.parent))


@pytest.mark.skipif(not (SNAPSHOT_DIST / "snapshot.html").exists(), reason="no built snapshot page (web/dist/snapshot.html)")
def test_the_real_page_draws_the_model_in_the_middle_of_the_picture(monkeypatch):
    """The camera aims at the centre of the model's bounding sphere, which lies on the triangle's long edge, so about
    half the middle of the picture is triangle; the corner is page background. A middle the colour of the background
    means nothing was drawn, or it was drawn before the canvas had its size."""
    monkeypatch.setattr(model_snapshot, "PAGE", SNAPSHOT_DIST / "snapshot.html")
    raw = glb("hub", "blade")
    digest = Path(models.store(raw)).stem
    png = asyncio.run(REAL_DRAW(digest))
    if png is None:
        pytest.skip("no Playwright or no browser here")
    image = Image.open(io.BytesIO(png)).convert("RGB")
    assert image.size == (1600, 1000)
    background = image.getpixel((0, 0))
    centre = image.crop((700, 400, 900, 600)).get_flattened_data()
    assert sum(pixel != background for pixel in centre) > len(centre) // 4, "the model is not drawn in the middle"
