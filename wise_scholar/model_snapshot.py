"""A 3D model's snapshot: the model drawn once as a PNG beside its GLB, printed in its place by the book, hand-outs and
the Obsidian export, and shown to the tutor."""

import asyncio
import importlib.util
import logging
import os
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from . import db, hub, models

# The built web page that draws a model.
PAGE = db.ROOT / "web" / "dist" / "snapshot.html"
HOST = "model.snapshot"
# Launching Chromium, loading the page and drawing a model of up to 20 MB in software WebGL takes seconds; add_model
# waits for it inside the tutor's turn, so past this the model keeps its alt text instead of holding the turn.
DEADLINE_SECONDS = 60

log = logging.getLogger(__name__)
_drawing = asyncio.Lock()
_rendering: dict[str, asyncio.Future] = {}
_redrawn: set[str] = set()
_undrawable: set[str] = set()


def path(digest: str) -> Path:
    return models.MODELS / f"{digest}.png"


async def render(url: str) -> bool:
    """Draw the stored model at url, whole and from the angle the learner first sees, unless it already is; False when
    it could not be drawn, and the model then keeps its alt text alone. Calls for one model share one drawing."""
    digest = Path(url).stem
    if path(digest).exists():
        return True
    if digest not in _rendering:
        _rendering[digest] = asyncio.ensure_future(_render(digest))
        _rendering[digest].add_done_callback(lambda _: _rendering.pop(digest, None))
    return await asyncio.shield(_rendering[digest])


async def picture(url: str) -> Path | None:
    """The model's picture, drawn now when it is missing: once per model while the server runs, so a model older than
    pictures or one whose drawing failed gets one, and a model that cannot be drawn does not start a browser on every
    request."""
    digest = Path(url).stem
    if not path(digest).exists() and digest not in _redrawn and models.path(digest).exists():
        _redrawn.add(digest)
        await render(url)
    return path(digest) if path(digest).exists() else None


async def draw_course(course_id: int) -> None:
    """Draw the course's models that have no picture yet, as those a bundle install or upgrade stored, so its hand-outs
    and Obsidian notes print them; a model that did not draw is not tried again by a later install while the server
    runs. Pages showing the course are told once any was drawn."""
    digests = {Path(r["url"]).stem for r in db.rows(
        "SELECT DISTINCT json_extract(b.data, '$.url') AS url FROM blocks b JOIN lessons l ON l.id = b.lesson_id "
        "WHERE l.course_id = ? AND b.kind = 'model'", course_id,
    ) if r["url"]}
    drawn = False
    for digest in sorted(d for d in digests if models.DIGEST.fullmatch(d) and d not in _undrawable and not path(d).exists()):
        if await render(f"/api/models/{digest}.glb"):
            drawn = True
        else:
            _undrawable.add(digest)
    if drawn:
        hub.publish(course_id, {"type": "models.drawn"})


async def _render(digest: str) -> bool:
    try:
        png = await _draw(digest)
    except Exception as e:
        log.warning("model %s not drawn for its snapshot: %r", digest, e)
        return False
    if png is None:
        return False
    fd, part = tempfile.mkstemp(dir=models.MODELS, prefix=f"{digest}.", suffix=".png.part")
    with os.fdopen(fd, "wb") as out:
        out.write(png)
    os.replace(part, path(digest))
    return True


async def _draw(digest: str) -> bytes | None:
    """The page's canvas as a PNG, drawn by a headless Chromium with software WebGL so no GPU is needed; None without
    Playwright, a browser or a built page."""
    if importlib.util.find_spec("playwright") is None or not PAGE.exists():
        return None
    from playwright.async_api import async_playwright

    from .book import NoBrowser, launch

    dist, glb = PAGE.parent.resolve(), models.path(digest)

    async def serve(route):
        """The page's own files and the one model, from disk; nothing else is fetched."""
        url = urlsplit(route.request.url)
        file = glb if url.path == f"/api/models/{digest}.glb" else (dist / url.path.lstrip("/")).resolve()
        if url.netloc == HOST and file.is_file() and (file == glb or file.is_relative_to(dist)):
            await route.fulfill(path=file)
        else:
            await route.abort()

    async with _drawing, async_playwright() as p, asyncio.timeout(DEADLINE_SECONDS):
        try:
            browser = await launch(p.chromium, args=["--use-angle=swiftshader", "--enable-unsafe-swiftshader"])
        except NoBrowser:
            return None
        try:
            page = await browser.new_page(viewport={"width": 800, "height": 500}, device_scale_factor=2)
            page.set_default_timeout(0)  # DEADLINE_SECONDS bounds the whole drawing
            await page.route("**/*", serve)
            await page.goto(f"http://{HOST}/snapshot.html#{digest}")
            await page.wait_for_function("() => document.body.dataset.drawn")
            if error := await page.evaluate("() => document.body.dataset.error"):
                raise RuntimeError(error)
            return await page.locator("canvas").screenshot(type="png")
        finally:
            await browser.close()
