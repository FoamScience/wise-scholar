import asyncio
import io
import json
import os
import re
import struct
import tempfile
import time
import zipfile
from contextlib import contextmanager

os.environ.setdefault("WISE_SCHOLAR_DB", os.path.join(tempfile.mkdtemp(), "test.db"))

import pytest  # noqa: E402
from markdown_it import MarkdownIt  # noqa: E402
from pygltflib import GLTF2  # noqa: E402
from test_bundle import places  # noqa: E402, F401
from test_model_blocks import glb  # noqa: E402
from test_model_bundle import _import, _modelled, _models, machines  # noqa: E402, F401

from wise_scholar import app, db, figures, model_packs, models, obsidian, sandbox  # noqa: E402
from wise_scholar.routes import sharing as sharing_routes  # noqa: E402
from wise_scholar.tools import visuals as visual_tools  # noqa: E402

INFO = model_packs.PACKS["bodyparts3d"]
# The library's own answers, cut to the sentences and rows used here.
LICENCE = """<html><head><title>License - BodyParts3D | LSDB Archive</title></head><body><h1>License to Use This Database</h1>
<p>Last updated : 2025/02/27</p><p>The license for this database is specified in the <a rel="license"
href="https://creativecommons.org/licenses/by/4.0/">Creative Commons Attribution 4.0 International</a>.
If you use data from this database, please be sure attribute this database as follows:
"BodyParts3D, &copy; The Database Center for Life Science licensed under CC Attribution 4.0 International".</p></body></html>"""
TABLE = """concept id\tname\telement file id
FMA7088\theart\tFJ2417
FMA7088\theart\tFJ2650
FMA7088\theart\tFJ2651M
FMA7088\theart\tFJ2652
FMA7101\tleft ventricle\tFJ2417
FMA7163\tskin\tFJ9999
FMA3862\tsystem of vessels\tFJ1656
FMA3862\tsystem of vessels\tFJ2650
FMA50542\tbasilar artery\tFJ1656
FMA9496\tfibrous skeleton of heart\tFJ2652
"""


def obj(name: str, corner: float = 0) -> str:
    """A right triangle in the library's OBJ dialect: millimetres, z up, a header naming the part."""
    return (
        "#\n# Please refer to the following page for license information:\n"
        "# https://dbarchive.biosciencedbc.jp/en/bodyparts3d/lic.html\n#\n# Compatibility version : 4.0\n"
        f"# File ID : FJ1\n# English name : {name}\n#\n"
        f"v {corner} -20 1000\nv {corner + 10} -20 1000\nv {corner} -20 1030\nvn 0 -1 0\nvn 0 -1 0\nvn 0 -1 0\n"
        "g part\nusemtl part\nf 1//1 2//2 3//3 \n"
    )


def archive(**extra: str) -> bytes:
    root = "partof_BP3D_4.0_obj_99/"
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr(root, "")
        z.writestr(f"{root}FJ2417.obj", obj("Cavity of left ventricle"))
        z.writestr(f"{root}FJ2650.obj", obj("Marginal branch of right coronary artery"))
        z.writestr(f"{root}FJ2651M.obj", obj("Marginal branch of right coronary artery", 50))
        z.writestr(f"{root}FJ2652.obj", obj("Posterior leaflet of mitral valve"))
        z.writestr(f"{root}FJ1656.obj", obj(""))
        for name, text in extra.items():
            z.writestr(f"{root}{name}", text)
    return out.getvalue()


@pytest.fixture
def library(tmp_path, monkeypatch):
    """The library's answers by URL as (content type, bytes), and the URLs asked, in order."""
    answers = {INFO["licence_page"]: ("text/html; charset=utf-8", LICENCE.encode()), INFO["table"]: ("text/plain; charset=UTF-8", TABLE.encode()), INFO["meshes"]: ("application/zip", archive())}
    asked = []

    @contextmanager
    def stream(method, url, **kwargs):
        asked.append(url)
        kind, body = answers[url]

        class Response:
            headers = {"content-type": kind}

            def raise_for_status(self):
                pass

            def iter_bytes(self):
                yield from (body[i:i + 512] for i in range(0, len(body), 512))

        yield Response()

    monkeypatch.setattr(model_packs, "HOME", tmp_path / "packs")
    monkeypatch.setattr(model_packs.httpx, "stream", stream)
    monkeypatch.setattr(models, "MODELS", tmp_path / "models")
    model_packs._manifests.clear()
    return answers, asked


def left_over(tmp_path) -> list[str]:
    return [p.name for p in (tmp_path / "packs").rglob("*")] if (tmp_path / "packs").exists() else []


def test_nothing_is_downloaded_or_kept_when_the_licence_page_no_longer_states_the_licence(library, tmp_path):
    answers, asked = library
    for changed in ("Attribution-ShareAlike 4.0 International", "Attribution-NonCommercial 4.0 International", "Attribution 5.0"):
        answers[INFO["licence_page"]] = ("text/html", LICENCE.replace("Attribution 4.0 International</a>", f"{changed}</a>").encode())
        with pytest.raises(RuntimeError, match="no longer states CC BY 4.0; nothing was downloaded"):
            model_packs.fetch("bodyparts3d")
    assert set(asked) == {INFO["licence_page"]} and left_over(tmp_path) == [] and model_packs.installed() == []


def test_a_download_of_the_wrong_type_or_over_its_limit_is_refused_and_an_earlier_install_stays(library, tmp_path, monkeypatch):
    answers, asked = library
    assert model_packs.fetch("bodyparts3d") == 5
    assert asked[0] == INFO["licence_page"], "the licence is read before anything else"
    whole = answers[INFO["meshes"]][1]
    answers[INFO["meshes"]] = ("text/html", b"<html>busy</html>")
    with pytest.raises(RuntimeError, match="is text/html, not application/zip"):
        model_packs.fetch("bodyparts3d")
    answers[INFO["meshes"]] = ("application/zip", b"not a zip")
    with pytest.raises(RuntimeError, match="the archive is damaged"):
        model_packs.fetch("bodyparts3d")
    answers[INFO["meshes"]] = ("application/zip", whole)
    monkeypatch.setattr(model_packs, "MAX_ARCHIVE", 1000)
    with pytest.raises(RuntimeError, match="is over 0 MB"):
        model_packs.fetch("bodyparts3d")
    assert model_packs.installed()[0]["models"] == 5 and asyncio.run(model_packs.take("pack:bodyparts3d/FMA7088"))
    assert len(list((tmp_path / "packs" / "bodyparts3d").glob("meshes-*.zip"))) == 1


def test_an_install_cut_short_leaves_the_earlier_pack_and_the_next_one_clears_up(library, tmp_path, monkeypatch):
    model_packs.fetch("bodyparts3d")
    folder = tmp_path / "packs" / "bodyparts3d"
    [first] = folder.glob("meshes-*.zip")
    (folder / "meshes-killed.zip").write_bytes(b"half")
    (folder / "notes.txt").write_text("not the installer's")
    with monkeypatch.context() as m:
        m.setattr(model_packs.os, "replace", lambda *_: (_ for _ in ()).throw(KeyboardInterrupt))
        with pytest.raises(KeyboardInterrupt):
            model_packs.fetch("bodyparts3d")
    assert list(folder.glob("meshes-*.zip")) == [first] and asyncio.run(model_packs.take("pack:bodyparts3d/FMA7088"))
    model_packs.fetch("bodyparts3d")
    [second] = folder.glob("meshes-*.zip")
    assert second != first and asyncio.run(model_packs.take("pack:bodyparts3d/FMA7088")) and (folder / "notes.txt").exists()
    with (folder / "install.lock").open("w") as lock:
        model_packs.fcntl.flock(lock, model_packs.fcntl.LOCK_EX)
        with pytest.raises(RuntimeError, match="is being installed already"):
            model_packs.fetch("bodyparts3d")


def test_a_damaged_pack_is_told_without_the_servers_paths(library, tmp_path):
    answers, _ = library
    none = "error: no model pack is installed on this server"
    assert asyncio.run(visual_tools.model_parts("pack:bodyparts3d/FMA7088")).startswith(none)
    answers[INFO["meshes"]] = ("application/zip", archive(**{"FJ9999.obj": obj("Skin").replace("3//3", "0//9")}))
    model_packs.fetch("bodyparts3d")
    [meshes] = (tmp_path / "packs" / "bodyparts3d").glob("meshes-*.zip")
    told = lambda model: str(pytest.raises(ValueError, asyncio.run, model_packs.take(f"pack:bodyparts3d/{model}")).value)  # noqa: E731
    assert told("FMA7163").startswith("skin cannot be read: the BodyParts3D pack on this server is damaged"), "a face names a vertex there is none of"
    meshes.write_bytes(meshes.read_bytes()[:900])
    broken = told("FMA7088")
    meshes.unlink()
    assert broken == told("FMA7088") and str(tmp_path) not in broken and ".zip" not in broken
    (tmp_path / "packs" / "bodyparts3d" / "manifest.json").write_text("{")
    assert model_packs.installed() == [] and asyncio.run(visual_tools.find_model("heart")).startswith("no model packs are installed")


def test_only_models_that_fit_the_viewers_limit_are_listed_and_one_is_converted_at_a_time(library, monkeypatch):
    monkeypatch.setattr(model_packs, "MAX_MODEL", 24 * 3 * 3 + 12 * 3)  # three triangles
    model_packs.fetch("bodyparts3d")
    assert "heart" not in {m["name"] for m in model_packs._manifest("bodyparts3d")["models"]}, "it has four"
    running, most, whole = [], [], model_packs.build

    def build(*args):
        running.append(1)
        most.append(len(running))
        time.sleep(0.05)
        running.pop()
        return whole(*args)

    async def three():
        await asyncio.gather(*(model_packs.take("pack:bodyparts3d/FMA7101") for _ in range(3)))

    async def cancelled():
        first = asyncio.create_task(model_packs.take("pack:bodyparts3d/FMA7101"))
        while not running:
            await asyncio.sleep(0.001)
        first.cancel()
        await model_packs.take("pack:bodyparts3d/FMA7101")

    monkeypatch.setattr(model_packs, "build", build)
    asyncio.run(three())
    asyncio.run(cancelled())
    assert most == [1] * 5, "a cancelled call's conversion is waited out too"


def test_only_meshes_of_a_size_that_can_be_shown_are_taken_from_the_archive(library, monkeypatch):
    answers, _ = library
    answers[INFO["meshes"]] = ("application/zip", archive(**{"FJ9999.obj": obj("Skin") + "#" * 5000, "run.sh": "echo", "FJ1.exe": "MZ"}))
    monkeypatch.setattr(model_packs, "MAX_MESH", 4000)
    model_packs.fetch("bodyparts3d")
    held = model_packs._manifest("bodyparts3d")
    assert sorted(held["files"]) == ["FJ1656", "FJ2417", "FJ2650", "FJ2651M", "FJ2652"]
    assert [m["name"] for m in held["models"]] == ["heart", "left ventricle", "system of vessels", "basilar artery", "fibrous skeleton of heart"], "a model lacking a mesh is left out"
    assert held["names"]["FJ1656"] == "Basilar artery", "a mesh without a name takes that of the smallest model it is in"


def test_a_search_puts_the_thing_itself_before_what_mentions_it_and_asks_the_network_nothing(library):
    _, asked = library
    find = lambda query: asyncio.run(visual_tools.find_model(query))  # noqa: E731
    assert find("heart").startswith("no model packs are installed")
    model_packs.fetch("bodyparts3d")
    asked.clear()
    author = "The Database Center for Life Science | CC BY 4.0"
    assert find("heart").splitlines() == [f"pack:bodyparts3d/FMA7088 | heart | {author} | 3", f"pack:bodyparts3d/FMA9496 | fibrous skeleton of heart | {author} | 1"]
    assert find("Left Ventricle") == f"pack:bodyparts3d/FMA7101 | left ventricle | {author} | 1"
    assert find("zebra").startswith("nothing found") and find(" ").startswith("nothing found")
    assert model_packs.search("heart", limit=1)[1] is True
    assert asked == []


def lesson_for(name: str) -> tuple[dict, int]:
    who = db.conn.execute("INSERT INTO profiles (name) VALUES (?)", (name,)).lastrowid
    course = db.create_course(name, who)
    db.conn.execute("UPDATE courses SET started = 1 WHERE id = ?", (course["id"],))
    return course, db.create_lesson(course["id"], "Chambers", "lesson", None)


TEACHES = figures.Teaches(claim="The left ventricle is the largest chamber.", notice="Pick the cavity.")
CREDIT = (
    "heart: BodyParts3D (https://dbarchive.biosciencedbc.jp/en/bodyparts3d/desc.html), © The Database Center for Life Science "
    "licensed under CC Attribution 4.0 International (https://creativecommons.org/licenses/by/4.0/). Converted to glTF."
)


def test_a_found_model_is_shown_by_its_id_with_its_credit_and_never_enters_the_workspace(library):
    model_packs.fetch("bodyparts3d")
    parts = lambda model: asyncio.run(visual_tools.model_parts(model))  # noqa: E731
    assert parts("pack:bodyparts3d/FMA1") == "error: no model with id 'pack:bodyparts3d/FMA1'; find ids with find_model"
    assert parts("pack:../x/FMA7088").startswith("error: no model with id")
    assert parts("pack:bodyparts3d/FMA7088").splitlines() == [
        "cavity_of_left_ventricle: Cavity of left ventricle",
        "marginal_branch_of_right_coronary_artery: Marginal branch of right coronary artery",
        "posterior_leaflet_of_mitral_valve: Posterior leaflet of mitral valve",
    ]
    course, lesson = lesson_for("Heart")
    show = lambda file, node: asyncio.run(visual_tools.add_model(lesson, file, "Herz", "ein Herz", {node: "Linke Kammer"}, TEACHES))  # noqa: E731
    assert show("pack:bodyparts3d/FMA1", "x").startswith("error: no model with id")
    assert show("pack:bodyparts3d/FMA7088", "x").startswith("error: no node named x; the file's named nodes are: cavity_of_left_ventricle")
    reply = show("pack:bodyparts3d/FMA7088", "cavity_of_left_ventricle")
    [block] = [b for b in db.blocks(lesson) if b["kind"] == "model"]
    assert reply.startswith(f"shown as model {block['id']}") and block["data"]["credit"] == CREDIT
    assert not [f for f in db.workspace(course["slug"]).rglob("*") if f.suffix == ".glb"], "no program can take it and drop the credit"

    gltf = GLTF2.load_from_bytes(models.path(block["data"]["url"].split("/")[-1].removesuffix(".glb")).read_bytes())
    assert gltf.asset.copyright == CREDIT, "an installed copy of the course reads it from there"
    first, branches = (gltf.accessors[gltf.meshes[i].primitives[0].attributes.POSITION] for i in (0, 1))
    assert [round(v, 4) for v in first.min + first.max] == [0, 1, 0.02, 0.01, 1.03, 0.02], "metres, y up, the front facing z"
    assert branches.count == 6, "meshes of one name are one part"
    for inline in (False, True):
        note = obsidian.Vault(course["id"], inline=inline)._model_text(block)
        assert "<https://creativecommons.org/licenses/by/4.0/>" in note and "<https://dbarchive.biosciencedbc.jp/en/bodyparts3d/desc.html>" in note


def test_a_course_from_elsewhere_can_put_only_text_and_web_links_in_a_credit():
    said = obsidian._model_credit('A <img src="http://x.example/a.png"> !https://x.example/b.png ![c](http://x.example/c.png) javascript:alert(1) [d](file:///etc/passwd)')
    assert "<img" not in said and "![" not in said and "](" not in said
    assert "!<https://x.example/b.png>" in said and "<file:" not in said and "<javascript:" not in said
    assert obsidian._model_credit("") == ""
    for mark in ("$x$", "%%x%%", "~~x~~", "==x==", "`x`", "obsidian://open?vault=a", "[[x]]", "#tag"):
        for text in (mark, f"https://x.example/{mark}"):
            said = obsidian._model_credit(text)
            links = re.findall(r"<(https://[^>]*)>", said)
            assert not any(m in link for link in links for m in ("$", "%%", "~~", "==", "`")), said
            assert not re.search(r"(?<!\\)[$%~=`\[#:]", re.sub(r"<https://[^>]*>", "", said)), said
    shown = MarkdownIt("commonmark").render(obsidian._model_credit("A $1$ %%b%% ==c== obsidian://open (https://x.example/a?b=1)"))
    assert shown == '<p><em>A $1$ %%b%% ==c== obsidian://open (<a href="https://x.example/a?b=1">https://x.example/a?b=1</a>)</em></p>\n'


def test_a_model_that_states_no_one_has_no_credit(library):
    raw = glb("hub")
    assert models.credit(raw) == ""
    size = struct.unpack("<I", raw[12:16])[0]
    head = json.dumps(json.loads(raw[20:20 + size]) | {"asset": None}).encode()
    head += b" " * (-len(head) % 4)
    chunks = struct.pack("<I4s", len(head), b"JSON") + head + raw[20 + size:]
    assert models.credit(raw[:8] + struct.pack("<I", 12 + len(chunks)) + chunks) == "", "an asset of null states no one"


def test_the_tutor_hears_of_a_pack_only_where_it_can_use_one(library, monkeypatch):
    line = lambda: [x for x in app._tool_lines() if "Model pack installed" in x]  # noqa: E731
    monkeypatch.setattr(sandbox, "commands", lambda: True)
    assert line() == []
    model_packs.fetch("bodyparts3d")
    assert len(line()) == 1 and "BodyParts3D (5 3D models; human anatomy" in line()[0]
    monkeypatch.setattr(sandbox, "commands", lambda: False)
    assert line() == []


def test_an_installed_course_credits_its_model_as_the_file_does(places, machines):  # noqa: F811
    gltf = GLTF2.load_from_bytes(glb("hub", "blade"))
    gltf.asset.copyright = "Hub: A Library (https://example.org)"
    machines("author")
    course, _ = _modelled(b"".join(gltf.save_to_bytes()))
    version = sharing_routes.publish_version(course, sharing_routes.Publish())
    data = (places["store"] / f"{version['hash']}.zip").read_bytes()
    machines("reader")
    assert _models(_import(data))["Impeller"]["credit"] == "Hub: A Library (https://example.org)"
