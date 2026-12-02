import uuid

import pytest
from fastapi import HTTPException
from test_bundle import places  # noqa: F401

from wise_scholar import app, bundle, db, redraw
from wise_scholar.routes import sharing as sharing_routes


@pytest.mark.parametrize("stated, ids", [
    ("CC BY-SA 4.0", {"CC-BY-SA"}),
    ("cc-by-nc-sa-3.0", {"CC-BY-NC-SA"}),
    ("Creative Commons Attribution-NonCommercial 4.0 International", {"CC-BY-NC"}),
    ("https://creativecommons.org/licenses/by/2.0/", {"CC-BY"}),
    ("CC BY-NC-ND 4.0", {"CC-BY-NC-ND"}),
    ("CC0 1.0", {"CC0"}),
    ("Public domain", {"PD"}),
    ("CC BY-SA 3.0 or GFDL", {"CC-BY-SA"}),
    ("CC BY 4.0 / CC BY-SA 4.0", {"CC-BY", "CC-BY-SA"}),
    ("no derivatives", {"ND"}),
    ("drawn by A. Botanist, free to use", set()),
])
def test_a_stated_licence_is_known_by_its_id(stated, ids):
    assert redraw.licence_ids(stated) == ids


@pytest.mark.parametrize("stated, refused", [
    ("CC BY-ND 4.0", True), ("Attribution-NoDerivatives 4.0", True), ("CC BY-ND 4.0 or CC BY-SA 4.0", False), ("see the page", False),
])
def test_a_redraw_of_an_image_that_allows_no_derivatives_is_refused(tmp_path, stated, refused):
    (tmp_path / "a.png").write_bytes(b"x")
    problem = redraw.source_problem("a.png", ["wall"], "A", "B", stated, "https://example.org", tmp_path)
    assert (problem or "").startswith("refused:") == refused


def _course_with_boards(*licences: str) -> int:
    who = db.conn.execute("INSERT INTO profiles (name) VALUES (?)", (f"Licences {uuid.uuid4()}",)).lastrowid
    course = db.create_course("Plant cells", who)["id"]
    lesson = db.create_lesson(course, "The cell wall", "lesson", None)
    for i, stated in enumerate(licences):
        source = {"title": f"Image {i}", "author": "A. Botanist", "licence": stated, "source": "https://example.org"}
        db.add_block(lesson, "board", "", {"script": 'board "x"\n', "doc": {}, "teaches": {}, "redrawn": [source]})
    db.add_block(lesson, "done", "", {})
    return course


@pytest.mark.parametrize("stated, fits", [
    ("CC BY-SA 4.0", {"CC-BY-SA-4.0"}),
    ("CC BY-NC 4.0", {"CC-BY-NC-SA-4.0"}),
    ("CC BY-NC-SA 2.0", {"CC-BY-NC-SA-4.0"}),
    ("CC BY 4.0", set(bundle.LICENCES)),
    ("Public domain", set(bundle.LICENCES)),
    ("CC BY-NC-ND 4.0", set()),
    ("free to use", set(bundle.LICENCES)),
])
def test_a_version_takes_only_a_licence_its_redrawn_images_allow(places, monkeypatch, stated, fits):  # noqa: F811
    monkeypatch.setattr(app, "SOURCES", places["source_dir"])
    monkeypatch.setattr(app, "VERSIONS", places["store"])
    course = _course_with_boards("CC BY 4.0", stated)
    assert bundle.preview(course)["clashes"] == {lic: ["Image 1"] for lic in bundle.LICENCES if lic not in fits}
    for lic in set(bundle.LICENCES) - fits:
        with pytest.raises(HTTPException) as refused:
            sharing_routes.publish_version(course, sharing_routes.Publish(licence=lic))
        assert refused.value.status_code == 409
        assert refused.value.detail == "an image redrawn on a board does not allow this licence; choose one the publish page offers"
    assert not db.rows("SELECT 1 FROM versions WHERE course_id = ?", course)
