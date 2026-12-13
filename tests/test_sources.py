import asyncio
import os
import re
import tempfile
from pathlib import Path

import pytest
from fastapi import HTTPException

os.environ.setdefault("WISE_SCHOLAR_DB", os.path.join(tempfile.mkdtemp(), "test.db"))

from wise_scholar import app, db, search, sources  # noqa: E402
from wise_scholar.routes import blocks as blocks_routes  # noqa: E402
from wise_scholar.tools import lesson_flow as flow_tools  # noqa: E402


def test_files_become_searchable_sections_read_one_at_a_time(tmp_path: Path):
    md = tmp_path / "notes.md"
    md.write_text("# Ownership\n\nEach value has one owner. " * 3 + "\n\n# Borrowing\n\n" + "A reference borrows. " * 400 + "\n\n# Lifetimes\n\nShort.")
    cut = sources.sections(sources.extract(md), md.name)
    titles = [t for t, _ in cut]
    assert titles[0] == "notes.md · Ownership" and titles[1].startswith("notes.md · Borrowing · part 1") and titles[-1] == "notes.md · Lifetimes"
    assert all(len(text) <= sources.SECTION_CHARS for _, text in cut)

    import pymupdf

    pdf = tmp_path / "book.pdf"
    doc = pymupdf.open()
    for i in range(2):
        doc.new_page().insert_text((72, 72), f"Chapter {i + 1}: the borrow checker rejects dangling references.")
    doc.save(pdf)
    pages = sources.extract(pdf)
    assert len(pages) == 2 and "borrow checker" in pages[0][1]

    who = db.conn.execute("INSERT INTO profiles (name) VALUES ('Src')").lastrowid
    course = db.create_course("Rust", who)["id"]
    source = db.add_source(course, "notes.md", md.stat().st_size)
    assert source["status"] == "processing"
    done = db.finish_source(source["id"], cut)
    assert done["status"] == "ready" and done["sections"] == len(cut)
    hits = search.search(course, "borrows", 3, ("source",))
    assert hits and hits[0]["title"].startswith("notes.md · Borrowing") and f"{search.MARK[0]}borrows{search.MARK[1]}" in hits[0]["snippet"]
    assert search.search(course, "dangling", 3, ("source",)) == []
    section = db.source_section(int(hits[0]["ref"]))
    assert section["course_id"] == course and "A reference borrows." in section["text"]
    db.delete_source(source["id"])
    assert search.search(course, "borrows", 3, ("source",)) == [] and db.sources(course) == []

    failed = db.finish_source(db.add_source(course, "x.bin", 1)["id"], [], "unsupported")
    assert failed["status"] == "failed" and failed["error"] == "unsupported"
    assert db.finish_source(999_999, cut) is None
    code = tmp_path / "tool.py"
    code.write_text("# a comment\nx = 1\n# another\ny = 2\n")
    assert len(sources.sections(sources.extract(code), code.name)) == 1
    assert sources.html_text("<p>a</p></script><p>b</p>") .strip() != "a"


def test_a_course_search_finds_its_cards_chats_and_code_and_follows_their_changes(monkeypatch, tmp_path: Path):
    import asyncio

    from wise_scholar.tools import lookup as lookup_tools
    from wise_scholar.routes import courses as courses_routes

    monkeypatch.setattr(db, "WORKSPACE", tmp_path)
    who = db.conn.execute("INSERT INTO profiles (name) VALUES ('Finder')").lastrowid
    course = db.create_course("Geometry kernels", who)
    concept = db.conn.execute("INSERT INTO concepts (course_id, module, title) VALUES (?, 'Shapes', 'Faces')", (course["id"],)).lastrowid
    lesson = db.create_lesson(course["id"], "Faces", "lesson", concept)
    card = db.add_block(lesson, "prose", "A face orientation tells which side of the surface is outside.")
    chat = db.add_message(lesson, "learner", "why does the explorer visit a corner twice")
    (tmp_path / course["slug"] / "faces").mkdir(parents=True)
    (tmp_path / course["slug"] / "faces" / "orient.py").write_text("def outward(face):\n    return face.Orientation() == 0\n")
    for hidden in ("tools/fc", ".venv/lib"):
        (tmp_path / course["slug"] / hidden).mkdir(parents=True)
        (tmp_path / course["slug"] / hidden / "outward.py").write_text("outward = 1\n")

    hits = search.search(course["id"], "orientation outside", 5)
    assert hits[0]["kind"] == "card" and hits[0]["ref"] == str(card["id"]) and hits[0]["concept_id"] == concept
    assert [h["ref"] for h in search.search(course["id"], "outward", 5)] == ["faces/orient.py:1-2"]
    assert search.search(course["id"], "explorer corner", 1)[0]["by"] == "both"
    found = asyncio.run(lookup_tools.search_course(course["id"], "explorer corner"))
    assert found.startswith(f"chat {chat['id']} · Faces · learner: why does the [explorer] visit a [corner]")
    assert "nothing found" in asyncio.run(lookup_tools.search_course(course["id"], "lattice"))
    assert courses_routes.search_course(course["id"], "explorer")[0]["snippet"][1] == ("explorer", True)

    db.conn.execute("UPDATE messages SET text = 'a lattice of points' WHERE id = ?", (chat["id"],))
    db.delete_block(card["id"])
    (tmp_path / course["slug"] / "faces" / "orient.py").unlink()
    assert search.search(course["id"], "orientation outward explorer", 5) == []
    assert search.search(course["id"], "lattice", 5)[0]["ref"] == str(chat["id"])
    db.delete_course(course["id"])
    assert db.rows("SELECT id FROM passages WHERE course_id = ?", course["id"]) == []


def test_without_model2vec_a_search_goes_by_words_and_vectors_come_once_it_is_installed(monkeypatch):
    who = db.conn.execute("INSERT INTO profiles (name) VALUES ('Words only')").lastrowid
    course = db.create_course("Shells", who)
    lesson = db.create_lesson(course["id"], "Shells", "lesson")
    db.add_message(lesson, "tutor", "The outer shell holds the valence electrons.")
    monkeypatch.setattr(search, "available", lambda: False)
    assert [(h["kind"], h["by"]) for h in search.search(course["id"], "valence", 3)] == [("chat", "words")]
    assert search.search(course["id"], "outermost electron layer", 3) == []
    assert db.row("SELECT vector FROM passages WHERE course_id = ?", course["id"])["vector"] is None
    monkeypatch.setattr(search, "available", lambda: True)
    assert search.search(course["id"], "shell electrons", 3)[0]["kind"] == "chat"
    assert db.row("SELECT vector FROM passages WHERE course_id = ?", course["id"])["vector"] is not None


def test_lesson_text_cites_paper_sections_of_its_own_course_only():
    who = db.conn.execute("INSERT INTO profiles (name) VALUES ('Citer')").lastrowid
    course = db.create_course("Wetting", who, "research")["id"]
    paper = db.add_source(course, "contact_angle.pdf", 10)
    db.finish_source(paper["id"], [("contact_angle.pdf · Results", "Der Kontaktwinkel sinkt mit der Rauheit.")])
    section = db.row("SELECT id FROM source_sections WHERE source_id = ?", paper["id"])["id"]
    other = db.create_course("Elsewhere", who, "research")["id"]
    db.finish_source(db.add_source(other, "foreign.pdf", 1)["id"], [("foreign.pdf · Intro", "Not this course.")])
    foreign = db.row("SELECT s.id FROM source_sections s JOIN sources src ON src.id = s.source_id WHERE src.course_id = ?", other)["id"]
    lesson = db.create_lesson(course, "Roughness", "lesson", None)

    for unknown in (foreign, 999_999):
        refused = asyncio.run(flow_tools.add_block(lesson, "prose", f"Roughness matters [source](#source-{unknown})."))
        assert refused.startswith("refused") and str(unknown) in refused
    for miswritten in (f"[source](#source-0{section})", f"[the paper](#source-{section})"):
        assert asyncio.run(flow_tools.add_block(lesson, "prose", f"Roughness matters {miswritten}.")).startswith("refused: write a citation")
    assert db.blocks(lesson) == []

    assert asyncio.run(flow_tools.add_block(lesson, "prose", f"> Der Kontaktwinkel sinkt. [source](#source-{section})\n>\n> The angle drops.")) == "shown"
    assert asyncio.run(flow_tools.add_block(lesson, "prose", f"Roughness lowers it [source][paper].\n\n[paper]: #source-{section}")) == "shown"
    assert asyncio.run(flow_tools.add_block(lesson, "prose", "Surface tension pulls a drop round.")) == "shown"
    unlinked = (
        "Write `[source](#source-999999)` or \\[source](#source-999999), $x [source](#source-999999)$ and "
        "$$\\theta [source](#source-999999)$$.\n\n```\n[source](#source-999999)\n```"
    )
    assert asyncio.run(flow_tools.add_block(lesson, "example", unlinked)) == "shown"
    cited, by_reference, background, code = db.blocks(lesson)
    assert cited["data"] == by_reference["data"] == {"sections": {str(section): "contact_angle.pdf · Results"}}
    assert background["data"] == code["data"] == {"background": True}

    shown = blocks_routes.read_section(cited["id"], section)
    assert shown == {"title": "contact_angle.pdf · Results", "text": "Der Kontaktwinkel sinkt mit der Rauheit."}
    for block_id, section_id in ((background["id"], section), (cited["id"], foreign)):
        with pytest.raises(HTTPException) as no:
            blocks_routes.read_section(block_id, section_id)
        assert no.value.status_code == 404
    db.conn.execute("UPDATE sources SET course_id = ? WHERE id = ?", (other, paper["id"]))
    with pytest.raises(HTTPException):
        blocks_routes.read_section(cited["id"], section)

    plain = db.create_lesson(db.create_course("Fluids", who)["id"], "Drops", "lesson", None)
    assert asyncio.run(flow_tools.add_block(plain, "prose", "Plain.")) == "shown"
    assert db.blocks(plain)[0]["data"] is None


def test_the_lesson_prompt_quotes_the_line_that_names_a_research_course():
    prompt = (Path(app.__file__).parent / "prompts" / "lesson.md").read_text()
    quoted = re.search(r'When a `\[known\]` line begins "([^"]+)"', prompt)
    assert quoted and app.MATERIALS_LINE["research"].startswith(quoted[1])


def _garbled_pdf(path: Path) -> Path:
    import pymupdf

    doc = pymupdf.open()
    for _ in range(2):
        doc.new_page().insert_text((72, 72), "\x01\x02\x03 \x04\x05\x06\x07 Ido 2011 \x08\x0e\x0f\x10 \x11\x12\x13\x14")
    doc.save(path)
    return path


def _cjk_pdf(path: Path) -> Path:
    import pymupdf

    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "液滴の濡れ広がりと接触角 " * 4, fontname="japan")
    doc.save(path)
    return path


def _stray_text(path: Path) -> Path:
    path.write_text("A contact line moves when the droplet spreads. " * 40 + "\x0c\x01" * 15)
    return path


@pytest.mark.parametrize(
    ("text", "unreadable"),
    [
        ("a" * 81 + "\x01" * 19, False),
        ("a" * 79 + "\x01" * 21, True),
        ("a" * 79 + "\x01" * 21 + " \n\t\r\u00a0\u3000" * 50, True),
        ("\x1c\x1d\x1e", True),
        ("a" * 79 + "\x0b\x0c\x1f\x85" * 5 + "\x01", True),
        ("液滴の濡れ広がり \n\t", False),
        (" \n\t\r", False),
        ("", False),
    ],
)
def test_text_is_garbled_past_a_fifth_of_control_characters_among_the_rest(text: str, unreadable: bool):
    assert sources.garbled([text]) is unreadable
    assert sources.garbled([text[: len(text) // 2], text[len(text) // 2 :]]) is unreadable


def test_a_file_whose_text_is_mostly_control_characters_cannot_be_extracted(tmp_path: Path):
    with pytest.raises(sources.Unreadable, match=re.escape(sources.GARBLED)):
        sources.extract(_garbled_pdf(tmp_path / "glyphs.pdf"))


@pytest.mark.parametrize("kind", list(app.SOURCE_LIMITS))
@pytest.mark.parametrize(
    ("make", "status", "error"),
    [(_garbled_pdf, "failed", sources.GARBLED), (_cjk_pdf, "ready", None), (_stray_text, "ready", None)],
    ids=["garbled pdf", "cjk pdf", "text with stray controls"],
)
def test_an_uploaded_file_is_failed_only_when_its_text_is_garbled(monkeypatch, tmp_path: Path, kind, make, status, error):
    from wise_scholar.routes import courses as courses_routes

    monkeypatch.setattr(courses_routes.hub, "publish", lambda *a: None)
    path = make(tmp_path / f"1-{make.__name__.strip('_')}{'.txt' if make is _stray_text else '.pdf'}")
    who = db.conn.execute("INSERT INTO profiles (name) VALUES (?)", (f"Garbled {kind} {make.__name__}",)).lastrowid
    course = db.create_course(f"Wetting {kind}", who, kind)["id"]
    source = db.add_source(course, path.name.split("-", 1)[1], path.stat().st_size)
    asyncio.run(courses_routes._process_source(source["id"], course, path))
    done = db.row("SELECT status, error FROM sources WHERE id = ?", source["id"])
    assert (done["status"], done["error"]) == (status, error)
