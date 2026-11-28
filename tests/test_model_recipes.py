import asyncio
import os
import shutil
import subprocess

import pytest
from pygltflib import GLTF2

from wise_scholar import models, sandbox
from wise_scholar.tools import visuals as visual_tools

UV = shutil.which("uv")
ENV = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}


def uv_run(folder, file: str, *args: str) -> None:
    """Runs a uv script as the tutor does, `uv run <file> ...` in the workspace with the dependencies its script block
    names; skips when uv is missing or cannot fetch them, which is a network matter, not the recipe's."""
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
    assert done.returncode == 0, done.stderr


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
    assert models.recipes() == ["cadquery", "field", "mesh", "ocp"]
    assert all(f"- {name}:" in guide for name in models.recipes())
    assert "ask_network with `uv run <file> <out>.glb`" in guide and "{fetch}" not in guide
    assert asyncio.run(visual_tools.model_help(" ocp ")).startswith("# /// script")
    assert asyncio.run(visual_tools.model_help("blender")) == "error: no recipe named 'blender'; the recipes are cadquery, field, mesh, ocp"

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
