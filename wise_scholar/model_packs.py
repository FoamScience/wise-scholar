"""Libraries of 3D models the tutor may show. A pack is installed on request, once its licence page still names the
licence it was chosen for; a search never leaves this server. add_model takes a model by its ID and the server writes
the file, so no program of a course can lose the credit it carries."""
import argparse
import array
import asyncio
import fcntl
import json
import logging
import os
import re
import tempfile
import threading
import unicodedata
import zipfile
import zlib
from pathlib import Path

import httpx
from pygltflib import GLTF2, Accessor, Asset, Attributes, Buffer, BufferView, Mesh, Node, Primitive, Scene

from . import db, models
from .art import DOWNLOAD_TIMEOUT, LIMIT, _tokens

log = logging.getLogger(__name__)

HOME = db.DB_PATH.parent / "model-packs"
BODYPARTS = "https://dbarchive.biosciencedbc.jp/data/bodyparts3d/LATEST/"
PACKS = {
    "bodyparts3d": {
        "title": "BodyParts3D",
        "about": "human anatomy: organs, bones, muscles, vessels, nerves",
        "url": "https://dbarchive.biosciencedbc.jp/en/bodyparts3d/desc.html",
        "licence_page": "https://dbarchive.biosciencedbc.jp/en/bodyparts3d/lic.html",
        # The page's own sentence: a share-alike or non-commercial licence would read differently.
        "terms": "The license for this database is specified in the Creative Commons Attribution 4.0 International.",
        "licence": "CC BY 4.0",
        "author": "The Database Center for Life Science",
        "credit": "BodyParts3D (https://dbarchive.biosciencedbc.jp/en/bodyparts3d/desc.html), © The Database Center for Life "
        "Science licensed under CC Attribution 4.0 International (https://creativecommons.org/licenses/by/4.0/)",
        "table": f"{BODYPARTS}partof_element_parts.txt",
        "meshes": f"{BODYPARTS}partof_BP3D_4.0_obj_99.zip",
        "download": "62 MB",
    },
}
MAX_PAGE = 2_000_000
MAX_ARCHIVE = 100_000_000
MAX_MESH = 20_000_000
# What a model's GLB may take in meshes; the rest, up to models.MAX_BYTES, is for its list of parts.
MAX_MODEL = models.MAX_BYTES - 200_000
PREFIX = "pack:"
MESH = re.compile(r"[^/]+/(FJ\w+)\.obj")
MESH_NAME = re.compile(r"^# English name : (.+?)\s*$", re.M)
NODE_CHARS = 60
FLOAT, UINT = 5126, 5125
ARRAY_BUFFER, ELEMENT_ARRAY_BUFFER = 34962, 34963
# One conversion at a time: a large one holds over 100 MB. Held by the thread, which outlives a cancelled tool call.
_converting = threading.Lock()
_manifests: dict[str, tuple[float, dict]] = {}


def _manifest(pack: str) -> dict | None:
    path = HOME / pack / "manifest.json"
    if not path.exists():
        return None
    stamp = path.stat().st_mtime
    if pack not in _manifests or _manifests[pack][0] != stamp:
        try:
            _manifests[pack] = (stamp, json.loads(path.read_text()))
        except (OSError, ValueError) as e:
            log.warning("the index of model pack %s cannot be read, install it again: %r", pack, e)
            return None
    return _manifests[pack][1]


def installed() -> list[dict]:
    """The installed packs with how many models each holds, for the tutor's tools line."""
    return [{"pack": pack, "title": info["title"], "about": info["about"], "models": len(held["models"])}
            for pack, info in PACKS.items() if (held := _manifest(pack))]


def search(query: str, limit: int = LIMIT) -> tuple[list[dict], bool]:
    """Models whose name contains the query's words, best and shortest matches first, and whether more matched than
    were returned."""
    words, found = _tokens(query), []
    for pack in PACKS:
        held = _manifest(pack) or {"models": []}
        for model in held["models"]:
            name = _tokens(model["name"])
            if score := sum(2 if w in name else 1 if any(w in t for t in name) else 0 for w in words):
                parts = len({held["names"][e] for e in model["elements"]})
                found.append((-score, len(name), model["name"], model | {"id": f"{PREFIX}{pack}/{model['id']}", "pack": pack, "parts": parts}))
    found.sort(key=lambda f: f[:3])
    return [model for *_, model in found[:limit]], len(found) > limit


def _download(url: str, out, limit: int, kinds: tuple[str, ...]) -> None:
    """Writes the file at the URL to out; raises RuntimeError when it is over the limit or not of one of the kinds."""
    with httpx.stream("GET", url, follow_redirects=True, timeout=DOWNLOAD_TIMEOUT, headers={"User-Agent": "wise-scholar"}) as response:
        response.raise_for_status()
        kind = response.headers.get("content-type", "").partition(";")[0].strip().lower()
        if kind not in kinds:
            raise RuntimeError(f"{url} is {kind or 'of no stated type'}, not {' or '.join(kinds)}")
        size = 0
        for chunk in response.iter_bytes():
            size += len(chunk)
            if size > limit:
                raise RuntimeError(f"{url} is over {limit // 1_000_000} MB")
            out.write(chunk)


def _text(url: str, kind: str) -> str:
    with tempfile.TemporaryFile() as out:
        _download(url, out, MAX_PAGE, (kind,))
        out.seek(0)
        return out.read().decode("utf-8", "replace")


def _licensed(info: dict) -> None:
    """Raises RuntimeError unless the pack's licence page still states the terms the pack was chosen for."""
    page = " ".join(re.sub(r"<[^>]*>", " ", _text(info["licence_page"], "text/html")).split())
    if re.sub(r"\s", "", info["terms"]) not in re.sub(r"\s", "", page):
        raise RuntimeError(f"{info['title']}: {info['licence_page']} no longer states {info['licence']}; nothing was downloaded")


def fetch(pack: str) -> int:
    """Installs the pack under HOME/<pack> once its licence is confirmed; returns how many models it holds. The index
    names its archive and replaces the old index in one step, so an install cut short leaves the earlier pack working;
    the next one clears what it left."""
    info, folder = PACKS[pack], HOME / pack
    _licensed(info)
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "install.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise RuntimeError(f"{info['title']} is being installed already") from None
        try:
            fd, name = tempfile.mkstemp(dir=folder, prefix="meshes-", suffix=".zip")
            with os.fdopen(fd, "wb") as out:
                _download(info["meshes"], out, MAX_ARCHIVE, ("application/zip", "application/x-zip-compressed"))
            held = _index(Path(name), _text(info["table"], "text/plain")) | {"archive": Path(name).name}
            if not held["models"]:
                raise RuntimeError(f"{info['title']}: no usable model in the archive; its layout may have changed")
            (folder / "manifest.json.part").write_text(json.dumps(held, ensure_ascii=False))
            os.replace(folder / "manifest.json.part", folder / "manifest.json")
        finally:
            kept = (_manifest(pack) or {}).get("archive")
            for archive in folder.glob("meshes-*.zip"):
                if archive.name != kept:
                    archive.unlink(missing_ok=True)
    log.info("%s: %d models installed", info["title"], len(held["models"]))
    return len(held["models"])


def _index(archive: Path, table: str) -> dict:
    """The meshes of the archive by element, with their names, and the models the table makes of them; a model that
    lacks a mesh or is too large to show is left out."""
    files, names, sizes = {}, {}, {}
    try:
        with zipfile.ZipFile(archive) as z:
            for item in z.infolist():
                if (m := MESH.fullmatch(item.filename)) and item.file_size <= MAX_MESH:
                    text = z.read(item)
                    named = MESH_NAME.search(text[:4000].decode("utf-8", "replace"))
                    # In the GLB a vertex is six floats, its place and normal, and a triangle three indices.
                    files[m[1]], sizes[m[1]] = item.filename, 24 * text.count(b"\nv ") + 12 * text.count(b"\nf ")
                    if named:
                        names[m[1]] = named[1]
    except (zipfile.BadZipFile, zlib.error) as e:
        raise RuntimeError(f"the archive is damaged: {e}") from None
    found: dict[str, dict] = {}
    for line in table.splitlines()[1:]:
        cells = [cell.strip() for cell in line.split("\t")]
        if len(cells) == 3 and re.fullmatch(r"[A-Za-z]+\d+", cells[0]):
            found.setdefault(cells[0], {"id": cells[0], "name": cells[1], "elements": []})["elements"].append(cells[2])
    # A mesh whose header names no part is named after the smallest model that holds it.
    for model in sorted(found.values(), key=lambda m: len(m["elements"])):
        for element in model["elements"]:
            names.setdefault(element, model["name"].capitalize())
    usable = [m for m in found.values() if all(sizes.get(e) for e in m["elements"]) and sum(sizes[e] for e in m["elements"]) <= MAX_MODEL]
    return {"files": files, "names": names, "models": usable}


def _node(name: str, taken) -> str:
    """The part's name as a node name a lesson can link to, unlike those taken."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    base = re.sub(r"[^a-z0-9]+", "_", plain).strip("_")[:NODE_CHARS] or "part"
    node, n = base, 1
    while node in taken:
        n += 1
        node = f"{base}_{n}"
    return node


def _mesh(text: str, points: array.array, normals: array.array, faces: array.array) -> None:
    """Appends an OBJ's triangles; its millimetres, z up and facing -y, become glTF's metres, y up and facing z."""
    at, facing, seen = [], [], {}
    for line in text.splitlines():
        kind, _, rest = line.partition(" ")
        if kind in ("v", "vn"):
            x, y, z = map(float, rest.split()[:3])
            (at if kind == "v" else facing).append((x, z, -y))
        elif kind == "f":
            corners = []
            for corner in rest.split():
                v, _, vn = corner.split("/")
                if (v, vn) not in seen:
                    seen[v, vn] = len(points) // 3
                    if not (0 < int(v) <= len(at) and 0 < int(vn) <= len(facing)):
                        raise ValueError(f"no vertex {corner}")
                    points.extend(c / 1000 for c in at[int(v) - 1])
                    normals.extend(facing[int(vn) - 1])
                corners.append(seen[v, vn])
            for i in range(1, len(corners) - 1):
                faces.extend((corners[0], corners[i], corners[i + 1]))


def _find(model_id: str) -> tuple[str, dict, dict]:
    """The pack, its index and the model an ID names; raises ValueError when there is none."""
    if not installed():
        raise ValueError("no model pack is installed on this server: build the model yourself (model_help) or draw a figure")
    pack, _, wanted = model_id.removeprefix(PREFIX).partition("/")
    held = _manifest(pack) if pack in PACKS else None
    model = next((m for m in held["models"] if m["id"] == wanted), None) if held else None
    if model is None:
        raise ValueError(f"no model with id {model_id!r}; find ids with find_model")
    return pack, held, model


def _parts(held: dict, model: dict) -> dict[str, tuple[str, list[str]]]:
    """Each part's node name, its name in the library and its meshes; meshes of one name are one part."""
    named: dict[str, list[str]] = {}
    for element in model["elements"]:
        named.setdefault(held["names"][element], []).append(element)
    parts: dict[str, tuple[str, list[str]]] = {}
    for name, elements in named.items():
        parts[_node(name, parts)] = (name, elements)
    return parts


def part_names(model_id: str) -> dict[str, str]:
    """The model's parts, node name to name in the library; raises ValueError for an id there is none of."""
    _, held, model = _find(model_id)
    return {node: name for node, (name, _) in _parts(held, model).items()}


async def take(model_id: str) -> bytes:
    """The model as a GLB that carries its credit; raises ValueError, fit for the tutor to read, when there is none."""
    pack, held, model = _find(model_id)
    try:
        raw = await asyncio.to_thread(_build_alone, pack, held, model)
    except (OSError, KeyError, ValueError, zipfile.BadZipFile, zlib.error) as e:
        log.warning("model %s cannot be built: %r", model_id, e)
        raise ValueError(f"{model['name']} cannot be read: the {PACKS[pack]['title']} pack on this server is damaged or being replaced. Build or draw it yourself") from None
    if len(raw) > models.MAX_BYTES:
        raise ValueError(f"{model['name']} is over {models.MAX_BYTES // 1_000_000} MB; take a smaller part of it")
    return raw


def _build_alone(pack: str, held: dict, model: dict) -> bytes:
    with _converting:
        return build(pack, held, model)


def build(pack: str, held: dict, model: dict) -> bytes:
    """The model as a GLB, one node per part."""
    info = PACKS[pack]
    gltf = GLTF2(asset=Asset(version="2.0", generator="wise-scholar", copyright=f"{model['name']}: {info['credit']}. Converted to glTF."), scene=0)
    blob = bytearray()

    def store(values: array.array, kind: str, target: int, **bounds) -> int:
        gltf.bufferViews.append(BufferView(buffer=0, byteOffset=len(blob), byteLength=len(values) * 4, target=target))
        blob.extend(values.tobytes())
        width = {"VEC3": 3, "SCALAR": 1}[kind]
        gltf.accessors.append(Accessor(bufferView=len(gltf.bufferViews) - 1, componentType=UINT if width == 1 else FLOAT, count=len(values) // width, type=kind, **bounds))
        return len(gltf.accessors) - 1

    with zipfile.ZipFile(HOME / pack / held["archive"]) as z:
        for node, (_, elements) in _parts(held, model).items():
            points, normals, faces = array.array("f"), array.array("f"), array.array("I")
            for element in elements:
                _mesh(z.read(held["files"][element]).decode("utf-8", "replace"), points, normals, faces)
            attributes = Attributes(
                POSITION=store(points, "VEC3", ARRAY_BUFFER, min=[min(points[i::3]) for i in range(3)], max=[max(points[i::3]) for i in range(3)]),
                NORMAL=store(normals, "VEC3", ARRAY_BUFFER),
            )
            gltf.meshes.append(Mesh(primitives=[Primitive(attributes=attributes, indices=store(faces, "SCALAR", ELEMENT_ARRAY_BUFFER))]))
            gltf.nodes.append(Node(name=node, mesh=len(gltf.meshes) - 1))
    gltf.scenes = [Scene(nodes=list(range(len(gltf.nodes))))]
    gltf.buffers = [Buffer(byteLength=len(blob))]
    gltf.set_binary_blob(bytes(blob))
    return b"".join(gltf.save_to_bytes())


def main() -> None:
    parser = argparse.ArgumentParser(description="install the libraries of 3D models the tutor may show")
    sub = parser.add_subparsers(dest="command", required=True)
    get = sub.add_parser("fetch", help="download and install a pack")
    get.add_argument("pack", choices=sorted(PACKS))
    sub.add_parser("list", help="show the packs and whether they are installed")
    args = parser.parse_args()
    if args.command == "fetch":
        print(f"{PACKS[args.pack]['title']}: {fetch(args.pack)} models installed under {HOME / args.pack}")
    else:
        have = {p["pack"]: p for p in installed()}
        for pack, info in PACKS.items():
            state = f"{have[pack]['models']} models installed" if pack in have else f"not installed ({info['download']} download)"
            print(f"{pack}: {info['title']}, {info['licence']}, {state}")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    main()
