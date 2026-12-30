"""3D models shown in lessons: a GLB from the course workspace whose named nodes are the parts the lesson talks about."""

import hashlib
import json
import logging
import re
import sqlite3
import threading
from collections import Counter
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field
from pygltflib import GLTF2

from . import course_files, db

MODELS = db.DB_PATH.parent / "models"
MAX_BYTES = 20_000_000
MAX_PARTS = 40
DIGEST = re.compile(r"[0-9a-f]{64}")
MAX_CUT = 0.95
# The longest part name the server takes, in a block's parts and in a question about one.
NAME_CHARS = 64
# The node names a `#part-` link in the lesson text can carry (web/src/Md.tsx).
LINKABLE = re.compile(r"[-\w]+", re.ASCII)
RECIPES = Path(__file__).parent / "model_recipes"
UNIT_CHARS = 16
CREDIT_CHARS = 500


class Legend(BaseModel):
    """What a model's vertex colours stand for: one field painted with viridis from min to max (the colourmap recipe)."""
    model_config = ConfigDict(str_strip_whitespace=True)
    field: str = Field(max_length=NAME_CHARS)
    unit: str = Field("", max_length=UNIT_CHARS)
    min: float = Field(allow_inf_nan=False)
    max: float = Field(allow_inf_nan=False)


def legend(given: Legend) -> dict:
    """The legend as block data; raises ValueError without a field or with a range that is empty."""
    if not given.field:
        raise ValueError("legend needs the field's name")
    if not given.min < given.max:
        raise ValueError("legend needs a min below its max")
    return given.model_dump()


def coloured(raw: bytes) -> bool:
    """Whether the GLB gives any mesh vertex colours (COLOR_0)."""
    gltf = GLTF2.load_from_bytes(raw)
    return any(p.attributes.COLOR_0 is not None for m in gltf.meshes for p in m.primitives)


def recipes() -> list[str]:
    return sorted(p.stem.removesuffix("_parts") for p in RECIPES.glob("*_parts.py"))


def help_text(recipe: str) -> str:
    """How models are made, or the program of one recipe; raises ValueError for a recipe there is none of."""
    if not recipe:
        return (RECIPES / "guide.md").read_text()
    if recipe not in recipes():
        raise ValueError(f"no recipe named {recipe!r}; the recipes are {', '.join(recipes())}")
    return (RECIPES / f"{recipe}_parts.py").read_text()


def load(workspace: Path, file: str) -> tuple[bytes, list[str]]:
    """The GLB's bytes and the names of its nodes, in file order; raises ValueError when it cannot be shown."""
    raw = course_files.read_bytes(workspace, file, MAX_BYTES)
    if raw is None:
        raise ValueError(f"{file} is not a file in the workspace")
    if len(raw) > MAX_BYTES:
        raise ValueError(f"{file} is over {MAX_BYTES // 1_000_000} MB; decimate it or show fewer parts")
    try:
        gltf = GLTF2.load_from_bytes(raw)
    except Exception as e:
        raise ValueError(f"{file} is not a binary glTF (.glb): {e}") from None
    if not gltf.meshes:
        raise ValueError(f"{file} has no meshes")
    return raw, [n.name for n in gltf.nodes if n.name]


def parts(names: list[str], labels: dict[str, str]) -> list[dict]:
    """The labelled parts in the order given; raises ValueError naming a node the file does not have."""
    if twice := sorted(n for n, k in Counter(names).items() if k > 1 and n in labels):
        raise ValueError(f"more than one node is named {', '.join(twice)}; give each part its own name")
    if not 1 <= len(labels) <= MAX_PARTS:
        raise ValueError(f"parts names 1 to {MAX_PARTS} nodes")
    if long := [node for node in labels if len(node) > NAME_CHARS]:
        raise ValueError(f"node {', '.join(long)} is over {NAME_CHARS} characters; give it a shorter name")
    if missing := [node for node in labels if node not in names]:
        raise ValueError(f"no node named {', '.join(missing)}; the file's named nodes are: {', '.join(names) or 'none'}")
    if blank := [node for node, label in labels.items() if not label.strip()]:
        raise ValueError(f"node {', '.join(blank)} needs a label")
    return [{"node": node, "label": label.strip()} for node, label in labels.items()]


def hidden_parts(parts: list[dict], nodes: list[str]) -> list[str]:
    """The hidden nodes in the parts' order; raises ValueError for a node that is not a part or when every part is hidden."""
    names = [p["node"] for p in parts]
    if unknown := [node for node in nodes if node not in names]:
        raise ValueError(f"hidden names {', '.join(unknown)}, not one of the parts: {', '.join(names)}")
    if set(names) <= set(nodes):
        raise ValueError("hidden names every part, so the model would show nothing; leave at least one part shown")
    return [node for node in names if node in nodes]


def describe(parts: list[dict], view: dict) -> str:
    """A view of the model the learner settled on: the part they picked, the parts hidden, how far apart and how far
    cut open."""
    picked = next((p["label"] for p in parts if p["node"] == view["part"]), None)
    said = [f"picked {picked!r}" if picked else "no part picked"]
    if gone := [repr(p["label"]) for p in parts if p["node"] in view.get("hidden", [])]:
        said.append(f"hiding {', '.join(gone)}")
    if view["spread"]:
        said.append(f"taken apart {view['spread']:.0%}")
    if view["cut"]:
        said.append(f"cut {view['cut']:.0%} of the way in from the +{view['axis']} side")
    return ", ".join(said)


def credit(raw: bytes) -> str:
    """Whom a GLB is owed to: the copyright its asset states, "" when it states none. In the file, so it goes wherever
    the model goes."""
    stated = getattr(GLTF2.load_from_bytes(raw).asset, "copyright", None)
    return " ".join(stated.split())[:CREDIT_CHARS] if isinstance(stated, str) else ""


def link(part: dict) -> str:
    """How the lesson text names a part so that it lights up on the model, when its node name allows it."""
    return f"[{part['label']}](#part-{part['node']})" if LINKABLE.fullmatch(part["node"]) else repr(part["label"])


def path(digest: str) -> Path:
    return MODELS / f"{digest}.glb"


def picture_name(data: dict) -> str:
    """The name of a model block's picture: its GLB's digest, and when parts start hidden a hash of what that leaves
    in view. A part inside a hidden one stays in view, so all the parts count, not the hidden ones alone."""
    digest = Path(data["url"]).stem
    if not data.get("hidden"):
        return digest
    view = json.dumps([sorted(p["node"] for p in data["parts"]), sorted(data["hidden"])])
    return f"{digest}-{hashlib.sha256(view.encode()).hexdigest()[:16]}"


def store(raw: bytes) -> str:
    """Keep the shown file apart from the workspace, named by its sha256 so copies of a lesson share it and a later
    change in the workspace does not change the lesson; returns its URL. A file already there is kept only when it
    holds those bytes, and one is written whole or not at all."""
    digest = hashlib.sha256(raw).hexdigest()
    MODELS.mkdir(parents=True, exist_ok=True)
    if not path(digest).exists() or hashlib.sha256(path(digest).read_bytes()).hexdigest() != digest:
        part = path(digest).with_name(f"{digest}.{threading.get_ident()}.part")
        part.write_bytes(raw)
        part.replace(path(digest))
    return f"/api/models/{digest}.glb"


log = logging.getLogger(__name__)


def add(lesson_id: int, caption: str, raw: bytes, data: dict) -> dict:
    """The model block, its file stored under the same write lock as the block is added, so a cleanup cannot remove a
    file already on disk between the two."""
    db.conn.execute("BEGIN IMMEDIATE")
    try:
        block = db.add_block(lesson_id, "model", caption, {"url": store(raw), **data})
        db.conn.execute("COMMIT")
    except Exception:
        db.conn.execute("ROLLBACK")
        raise
    return block


def urls(lesson_ids: list[int]) -> set[str]:
    """The models the lessons show, read before their blocks are deleted."""
    marks = ",".join("?" * len(lesson_ids))
    return {r["url"] for r in db.rows(f"SELECT json_extract(data, '$.url') AS url FROM blocks WHERE kind = 'model' AND lesson_id IN ({marks})", *lesson_ids)}


def remove_unnamed(urls: set[str]) -> None:
    """Remove each GLB and each picture no block shows any more, once the delete has committed: they are shared by every
    lesson, copy and course showing the same bytes, a picture by those hiding the same parts. The write lock waits out an install or upgrade whose
    models are on disk before its blocks are committed. Never raises: what it cannot remove is logged and left."""
    try:
        db.conn.execute("BEGIN IMMEDIATE")
        try:
            for digest in {Path(url).stem for url in urls}:
                if not DIGEST.fullmatch(digest):
                    continue
                shown = db.rows("SELECT data FROM blocks WHERE kind = 'model' AND json_extract(data, '$.url') LIKE ?", f"%/{digest}.glb")
                if not shown:
                    path(digest).unlink(missing_ok=True)
                kept = {picture_name(json.loads(b["data"])) for b in shown}
                for picture in MODELS.glob(f"{digest}*.png"):
                    if picture.stem not in kept:
                        picture.unlink(missing_ok=True)
        finally:
            db.conn.execute("COMMIT")
    except (OSError, sqlite3.Error) as e:
        log.warning("model files of %s not removed: %r", ", ".join(sorted(urls)), e)
