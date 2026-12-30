import asyncio
import itertools
import math
import os
import shutil
import subprocess

import pytest
from pygltflib import GLTF2

from wise_scholar import models, sandbox
from wise_scholar.tools import visuals as visual_tools

UV = shutil.which("uv")
ENV = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}


def uv_run(folder, file: str, *args: str, fails: bool = False) -> str:
    """Runs a uv script as the tutor does, `uv run <file> ...` in the workspace with the dependencies its script block
    names, and returns what it printed, or with fails what it refused with; skips when uv is missing or cannot fetch
    them, which is a network matter, not the recipe's."""
    if not UV:
        pytest.skip("uv is not installed")
    sync = [UV, "sync", "--script", file]
    fetched = subprocess.run([*sync, "--offline"], cwd=folder, env=ENV, capture_output=True, text=True, check=False)
    if fetched.returncode:
        fetched = subprocess.run(sync, cwd=folder, env=ENV, capture_output=True, text=True, timeout=900, check=False)
        assert "No solution found" not in fetched.stderr, fetched.stderr
        if fetched.returncode:
            pytest.skip(f"uv could not fetch the dependencies of {file}: {fetched.stderr.strip()[-300:]}")
    done = subprocess.run([UV, "run", file, *args], cwd=folder, env=ENV, capture_output=True, text=True, timeout=300, check=False)
    assert bool(done.returncode) == fails, done.stderr or done.stdout
    return done.stderr if fails else done.stdout


def run(recipe: str, folder, *args: str) -> list[str]:
    """Writes a recipe into the folder, runs it and returns the node names of the GLB it wrote, read as add_model reads them."""
    (folder / f"my_{recipe}.py").write_text(asyncio.run(visual_tools.model_help(recipe)))
    uv_run(folder, f"my_{recipe}.py", "model.glb", *args)
    return models.load(folder, "model.glb")[1]


def inputs(folder, dependency: str, body: str) -> None:
    """Writes the input files of a recipe with a uv script of its own."""
    (folder / "inputs.py").write_text(f'# /// script\n# requires-python = ">=3.10"\n# dependencies = ["{dependency}"]\n# ///\n{body}')
    uv_run(folder, "inputs.py")


def test_model_help_gives_the_guide_and_each_recipe_by_name(monkeypatch):
    monkeypatch.setattr(sandbox, "networked", lambda: True)
    guide = asyncio.run(visual_tools.model_help())
    assert models.recipes() == ["cadquery", "cell", "colourmap", "field", "mesh", "ocp"]
    assert all(f"- {name}:" in guide for name in models.recipes())
    assert "ask_network with `uv run <file> <out>.glb`" in guide and "{fetch}" not in guide
    assert asyncio.run(visual_tools.model_help(" ocp ")).startswith("# /// script")
    assert asyncio.run(visual_tools.model_help("blender")) == "error: no recipe named 'blender'; the recipes are cadquery, cell, colourmap, field, mesh, ocp"

    monkeypatch.setattr(sandbox, "networked", lambda: False)
    guide = asyncio.run(visual_tools.model_help())
    assert "There is no ask_network on this server" in guide and "ask_network with" not in guide


def test_the_cadquery_recipe_names_each_part(tmp_path):
    names = run("cadquery", tmp_path)
    assert names == ["impeller", "hub", "blade_1", "blade_2", "blade_3", "blade_4"]
    assert models.parts(names, {"hub": "Hub", "blade_3": "Blade"})


def test_the_ocp_recipe_names_each_part(tmp_path):
    assert run("ocp", tmp_path) == ["hub", "blade_1", "blade_2", "blade_3", "blade_4"]


def test_the_mesh_recipe_names_each_part(tmp_path):
    assert run("mesh", tmp_path) == ["base", "column", "arm"]


def test_the_mesh_recipe_names_given_files_and_thins_a_heavy_one(tmp_path):
    inputs(tmp_path, "trimesh>=4.0", 'import trimesh\ntrimesh.creation.icosphere(subdivisions=7).export("dome.stl")\ntrimesh.creation.box().export("plinth.obj")\n')
    assert run("mesh", tmp_path, "dome=dome.stl", "plinth=plinth.obj") == ["dome", "plinth"]
    gltf = GLTF2().load(str(tmp_path / "model.glb"))
    dome = gltf.meshes[gltf.nodes[0].mesh].primitives[0]
    assert gltf.accessors[dome.indices].count // 3 <= 200_000


def test_the_field_recipe_names_the_walls_and_each_level(tmp_path):
    assert run("field", tmp_path) == ["cylinder", "speed_0.5", "speed_1.5"]


def test_the_field_recipe_reads_a_result_file_and_a_vector_field_by_its_magnitude(tmp_path):
    inputs(tmp_path, "pyvista>=0.44", (
        "import pyvista as pv\n"
        "box = pv.ImageData(dimensions=(11, 11, 11), spacing=(0.1, 0.1, 0.1)).cast_to_unstructured_grid()\n"
        "box.cell_data['U'] = box.cell_centers().points * [2, 0, 0]\n"
        "box.save('result.vtu')\n"
    ))
    assert run("field", tmp_path, "result.vtu", "U", "0.5", "1.5", "9") == ["boundary", "U_0.5", "U_1.5"]


def colours(folder) -> dict[str, set[tuple[int, ...]]]:
    """Each node's name and the distinct RGB vertex colours of its mesh."""
    gltf = GLTF2().load(str(folder / "model.glb"))
    blob = gltf.binary_blob()
    found = {}
    for node in gltf.nodes:
        if node.mesh is None or gltf.meshes[node.mesh].primitives[0].attributes.COLOR_0 is None:
            continue
        colour = gltf.accessors[gltf.meshes[node.mesh].primitives[0].attributes.COLOR_0]
        start = gltf.bufferViews[colour.bufferView].byteOffset + (colour.byteOffset or 0)
        found[node.name] = {tuple(blob[i:i + 3]) for i in range(start, start + colour.count * 4, 4)}
    return found


def centres(folder) -> dict[str, list[float]]:
    """The middle of each node's bounding box."""
    gltf = GLTF2().load(str(folder / "model.glb"))
    boxes = {n.name: gltf.accessors[gltf.meshes[n.mesh].primitives[0].attributes.POSITION] for n in gltf.nodes if n.mesh is not None}
    return {name: [(a + b) / 2 for a, b in zip(box.min, box.max)] for name, box in boxes.items()}


def colourmap(folder, *args: str, fails: bool = False) -> str:
    (folder / "my_colourmap.py").write_text(asyncio.run(visual_tools.model_help("colourmap")))
    return uv_run(folder, "my_colourmap.py", "model.glb", *args, fails=fails)


def result(folder, field: str = "box.cell_centers().points * [2, 0, 0]", cells: str = "11, 11, 11") -> None:
    inputs(folder, "pyvista>=0.44", (
        "import pyvista as pv\n"
        f"box = pv.ImageData(dimensions=({cells}), spacing=(0.1, 0.1, 0.1)).cast_to_unstructured_grid()\n"
        f"box.cell_data['U'] = {field}\n"
        "box.save('result.vtu')\n"
    ))


def test_the_colourmap_recipe_paints_each_part_in_linear_viridis_and_prints_its_legend(tmp_path):
    printed = colourmap(tmp_path)
    assert models.load(tmp_path, "model.glb")[1] == ["cylinder", "speed_slice"]
    found = colours(tmp_path)
    assert all(len(c) > 10 for c in found.values()), "each part is painted by the field, not in one colour"
    # viridis at its top, #fde725, stored linear as glTF asks, so the viewer shows the legend's own colour
    assert any(all(abs(a - b) <= 2 for a, b in zip(c, (251, 204, 5))) for c in found["cylinder"])
    assert printed.strip() == "legend: field=speed unit=m/s min=0 max=2"


def test_the_colourmap_recipe_reads_a_result_file_in_the_range_given(tmp_path):
    result(tmp_path)
    printed = colourmap(tmp_path, "result.vtu", "U", "0", "4")
    assert models.load(tmp_path, "model.glb")[1] == ["boundary", "u_slice"]
    assert printed.splitlines() == ["legend: field=U unit=none min=0 max=4", "a result file names no unit: pass add_model the unit U is in"]


def test_the_colourmap_recipe_refuses_what_it_cannot_paint(tmp_path):
    result(tmp_path)
    assert "give min and max together" in colourmap(tmp_path, "result.vtu", "U", "0", fails=True)
    assert "result.vtu has no field 'p'; its fields are: U" in colourmap(tmp_path, "result.vtu", "p", fails=True)
    assert "U spans no range (1 to 1)" in colourmap(tmp_path, "result.vtu", "U", "1", "1", fails=True)
    result(tmp_path, field="[3.0] * box.n_cells")
    assert "U spans no range (3 to 3)" in colourmap(tmp_path, "result.vtu", "U", fails=True)
    result(tmp_path, cells="1, 1, 1")
    assert "the result has no surface to paint" in colourmap(tmp_path, "result.vtu", "U", fails=True)


def test_the_cell_recipe_names_the_chromatids_and_the_pieces_that_crossed_over(tmp_path):
    names = run("cell", tmp_path)
    assert names == ["chr1a_chromatid_1", "chr1a_chromatid_2", "chr1a_from_b", "chr1a_centromere", "chr1b_chromatid_1", "chr1b_from_a", "chr1b_chromatid_2", "chr1b_centromere"]
    assert all(models.LINKABLE.fullmatch(name) for name in names)


def test_the_cell_recipe_shares_out_the_chromosomes_as_each_division_does(tmp_path):
    held = lambda *args: {n for n in run("cell", tmp_path, *args) if n.startswith("chr")}  # noqa: E731
    mitosis = held("mitosis_metaphase", "3")
    assert {n[:5] for n in mitosis} == {"chr1a", "chr1b", "chr2a", "chr2b", "chr3a", "chr3b"} and not any("_from_" in n for n in mitosis)
    first = held("meiosis_1_metaphase", "3")
    assert first == held("meiosis_1_anaphase", "3") and {n[:5] for n in first} == {n[:5] for n in mitosis}
    second = held("meiosis_2_metaphase", "3")
    assert {n[:5] for n in second} == {"chr1a", "chr2b", "chr3a"} and second < first, "one homologue of each pair, as the first division left it"
    apart = held("meiosis_2_anaphase", "3")
    assert {n for n in apart if "_centromere" not in n} == {n for n in second if "_centromere" not in n}


@pytest.mark.parametrize("pairs", [1, 2, 3])
def test_the_cell_recipe_counts_chromosomes_and_chromatids_as_each_stage_has_them(tmp_path, pairs):
    """The centres say where each centromere is: on the plate, or left (pole 1) and right (pole 2) of it."""
    both, one = 2 * pairs, pairs
    for scene, chromosomes, centromeres in (
        ("mitosis_metaphase", both, (0, both, 0)), ("mitosis_anaphase", both, (both, 0, both)),
        ("meiosis_1_metaphase", both, (one, 0, one)), ("meiosis_1_anaphase", both, (one, 0, one)),
        ("meiosis_2_metaphase", one, (0, one, 0)), ("meiosis_2_anaphase", one, (one, 0, one)),
    ):
        names = run("cell", tmp_path, scene, str(pairs))
        assert len({n[:5] for n in names if n.startswith("chr")}) == chromosomes, scene
        assert sum("_chromatid_" in n for n in names) == 2 * chromosomes, scene
        at = centres(tmp_path)
        found = [c for n, c in at.items() if "_centromere" in n]
        assert (sum(x < -0.1 for x, *_ in found), sum(abs(x) <= 0.1 for x, *_ in found), sum(x > 0.1 for x, *_ in found)) == centromeres, scene
        assert min((math.dist(a, b) for a, b in itertools.combinations(found, 2)), default=9) > 0.5, f"{scene}: no two chromosomes in one place"


def test_the_second_division_shows_the_cell_the_first_one_made_at_pole_1(tmp_path):
    run("cell", tmp_path, "meiosis_1_anaphase", "3")
    at_pole_1 = {n for n, (x, *_) in centres(tmp_path).items() if n.startswith("chr") and x < 0}
    assert {n[:5] for n in at_pole_1} == {"chr1a", "chr2b", "chr3a"}
    assert {n for n in run("cell", tmp_path, "meiosis_2_metaphase", "3") if n.startswith("chr")} == at_pole_1


def test_a_crossed_over_piece_has_the_colour_of_the_homologue_it_came_from(tmp_path):
    run("cell", tmp_path)
    paint = {name: max(found) for name, found in colours(tmp_path).items() if "_centromere" not in name}
    a, b = paint["chr1a_chromatid_1"], paint["chr1b_chromatid_2"]
    assert a[2] > 2 * a[0] and b[0] > 2 * b[2], "blue and orange"
    close = lambda one, other: all(abs(x - y) < 25 for x, y in zip(one, other))  # noqa: E731
    assert close(paint["chr1a_from_b"], b) and close(paint["chr1b_from_a"], a)


@pytest.mark.parametrize(("scene", "some"), [
    ("mitosis_anaphase", {"chr1a_chromatid_1", "chr1a_centromere_2", "pole_1", "fibres_2", "membrane"}),
    ("animal_cell", {"membrane", "nucleus", "golgi", "mitochondrion_1", "centrioles"}),
    ("plant_cell", {"cell_wall", "membrane", "vacuole", "chloroplast_1", "thylakoids_1"}),
])
def test_the_cell_recipe_builds_whole_cells_add_model_can_label(tmp_path, scene, some):
    names = run("cell", tmp_path, scene)
    assert some <= set(names)
    assert len(models.parts(names, dict.fromkeys(names, "x"))) == len(names)


def test_the_cell_recipe_refuses_a_scene_or_a_number_of_pairs_it_cannot_build(tmp_path):
    (tmp_path / "my_cell.py").write_text(asyncio.run(visual_tools.model_help("cell")))
    assert "no scene named telophase" in uv_run(tmp_path, "my_cell.py", "model.glb", "telophase", fails=True)
    assert "PAIRS is 1 to 4" in uv_run(tmp_path, "my_cell.py", "model.glb", "mitosis_metaphase", "9", fails=True)
