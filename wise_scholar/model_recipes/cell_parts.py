# /// script
# requires-python = ">=3.10"
# dependencies = ["pyvista>=0.44", "trimesh>=4.0", "numpy", "scipy"]
# ///
"""Chromosomes and cells built from a few shapes, one named node per part, written as a GLB:
uv run cell_parts.py model.glb [SCENE] [PAIRS]
Scenes: chromosome, homologues, mitosis_metaphase, mitosis_anaphase, meiosis_1_metaphase, meiosis_1_anaphase,
meiosis_2_metaphase, meiosis_2_anaphase, animal_cell, plant_cell. PAIRS is how many homologous pairs a dividing cell
has (default 2). chr1a and chr1b are homologues; chr1a_from_b is the piece chr1a got from chr1b by crossing over. The
stages of meiosis follow one cell: the second division shows what the first sent to pole 1."""
import sys

import numpy as np
import pyvista as pv
import trimesh

parts: dict[str, list[pv.PolyData]] = {}
colours: dict[str, tuple] = {}
# The colour of each homologue, blue and orange, told apart by colour-blind learners too.
HOMOLOGUE = {"a": (0.0, 0.45, 0.70), "b": (0.90, 0.62, 0.0)}


def put(name, *shapes, colour=None):
    """Adds shapes to the part of this name; everything put under one name is one node, in one colour or in none."""
    parts.setdefault(name, []).extend(shapes)
    if colour:
        colours[name] = colour


def painted(mesh, colour):
    """The mesh with its colour at each vertex, shaded by which way the surface faces: the viewer adds no light to a
    part that brings its own colours. glTF stores them linear."""
    shade = 0.68 + 0.32 * mesh.vertex_normals @ (np.array([1, 1.6, 1.4]) / np.linalg.norm([1, 1.6, 1.4]))
    rgb = (np.outer(shade, colour) ** 2.2 * 255).round().astype(np.uint8)
    mesh.visual = trimesh.visual.ColorVisuals(mesh, vertex_colors=np.c_[rgb, np.full(len(rgb), 255, np.uint8)])
    return mesh


def tube(points, radius):
    """A tube along the points, its radius given at each of them or once for all."""
    line = pv.Spline(np.asarray(points, float), len(points))
    line["r"] = np.broadcast_to(np.asarray(radius, float), len(points)).copy()
    return line.tube(scalars="r", absolute=True, n_sides=20, capping=True)


def ball(centre, size, detail=32):
    """An ellipsoid; size is its radius, or one radius per axis."""
    return pv.Sphere(radius=1, theta_resolution=detail, phi_resolution=detail).scale(np.broadcast_to(size, 3)).translate(centre)


def block(centre, size):
    """A box with rounded edges; size is its half width per axis."""
    return pv.ParametricSuperEllipsoid(xradius=1, yradius=1, zradius=1, n1=0.3, n2=0.3, u_res=60, v_res=60).scale(size).translate(centre)


def chromatid(centre, side, long, short, r=0.16, lean=0.0, frm=None, to=None):
    """One chromatid along y, thin at the centromere, its arms bending to the given side (-1 or 1) in x; lean trails
    the arms behind the centromere, as when it is pulled to a pole. frm and to cut out a piece of its length."""
    y = np.linspace(-long, short, 90)
    ends = np.minimum(y + long, short - y)
    radius = r * np.sqrt(np.clip(1 - (1 - np.clip(ends / r, 0.02, 1)) ** 2, 0.01, 1)) * (1 - 0.4 * np.exp(-((y / 0.12) ** 2)))
    x = side * (0.75 * r + 0.18 * np.abs(y)) + lean * np.abs(y)
    piece = (y >= (-long if frm is None else frm)) & (y <= (short if to is None else to))
    return tube((np.c_[x, y, 0 * y] + centre)[piece], radius[piece])


def strand(name, number, centre, side, long, short, partner=None, lean=0.0):
    """Chromatid 1 or 2 of a chromosome; with a partner, its long arm ends in the piece crossed over from it, in the
    partner's colour."""
    put(f"{name}_chromatid_{number}", chromatid(centre, side, long, short, lean=lean, frm=-0.55 * long if partner else None), colour=HOMOLOGUE[name[-1]])
    if partner:
        put(f"{name}_from_{partner}", chromatid(centre, side, long, short, lean=lean, to=-0.58 * long), colour=HOMOLOGUE[partner])


def chromosome(name, centre, long, short, partner=None, crossed=2):
    """A chromosome of two sister chromatids; with a partner, the crossed one (1 or 2) carries a piece of it."""
    for number, side in ((1, -1), (2, 1)):
        strand(name, number, centre, side, long, short, partner if number == crossed else None)
    put(f"{name}_centromere", ball(centre, (0.2, 0.11, 0.13)))


def arms(pair):
    """Arm lengths of a pair, so the pairs differ in size and in where the centromere sits."""
    return 1.1 - 0.12 * pair, 0.75 - 0.17 * (pair % 4)


def spindle(pulled):
    """The membrane, the two poles and a fibre from each pole to the centromeres it pulls on."""
    put("membrane", ball((0, 0, 0), (REACH + 0.7, SPREAD, SPREAD), 60))
    for number, x in ((1, -REACH), (2, REACH)):
        pole = np.array([x, 0, 0])
        put(f"pole_{number}", ball(pole, 0.2))
        for at in pulled[number]:
            put(f"fibres_{number}", tube(np.linspace(pole, at, 12), 0.025))


def ring(count):
    """Places for the chromosomes on the plate halfway between the poles."""
    if count == 1:
        return [np.zeros(3)]
    turn = 2 * np.pi * np.arange(count) / count
    return list(np.c_[0 * turn, PLATE * np.cos(turn), PLATE * np.sin(turn)])


def pole(pair, h):
    """The pole the first division sends this homologue to: the pairs line up either way round, here in turn."""
    return 1 if h == "ab"[pair % 2] else 2


def divide(kind, phase, pairs):
    """The dividing cell: what lines up on the plate, or what has moved to each pole."""
    homologues = [(pair, h) for pair in range(pairs) for h in "ab"]
    apart = 1.6
    pulled = {1: [], 2: []}
    if kind == "meiosis_1":
        for pair, at in enumerate(ring(pairs)):
            for h, other in ("ab", "ba"):
                to = pole(pair, h)
                centre = at + ((-1 if to == 1 else 1) * (0.62 if phase == "metaphase" else apart), 0, 0)
                chromosome(f"chr{pair + 1}{h}", centre, *arms(pair), partner=other, crossed=CROSSED[to])
                pulled[to].append(centre)
    else:
        present = homologues if kind == "mitosis" else [(pair, h) for pair, h in homologues if pole(pair, h) == 1]
        for (pair, h), at in zip(present, ring(len(present))):
            name = f"chr{pair + 1}{h}"
            other = {"a": "b", "b": "a"}[h] if kind == "meiosis_2" else None
            if phase == "metaphase":
                chromosome(name, at, *arms(pair), partner=other, crossed=CROSSED[1])
            for number, side in ((1, -1), (2, 1)):
                centre = at if phase == "metaphase" else at + (side * apart, 0, 0)
                if phase == "anaphase":
                    strand(name, number, centre, 0, *arms(pair), partner=other if number == CROSSED[1] else None, lean=-side * 0.6)
                    put(f"{name}_centromere_{number}", ball(centre, 0.13))
                pulled[number].append(centre)
    spindle(pulled)


def mitochondrion(number, centre):
    put(f"mitochondrion_{number}", ball(centre, (0.8, 0.38, 0.38)))
    for x in np.linspace(-0.5, 0.5, 6):
        height = 0.32 * np.sqrt(1 - (x / 0.8) ** 2)
        put(f"cristae_{number}", pv.Cylinder(center=(centre[0] + x, centre[1], centre[2]), direction=(1, 0, 0), radius=height, height=0.05, resolution=24))


def chloroplast(number, centre):
    put(f"chloroplast_{number}", ball(centre, (0.9, 0.42, 0.55)))
    for x in (-0.45, 0, 0.45):
        for level in range(4):
            put(f"thylakoids_{number}", pv.Cylinder(center=(centre[0] + x, centre[1] - 0.18 + 0.12 * level, centre[2]), direction=(0, 1, 0), radius=0.18, height=0.07, resolution=24))


def nucleus(centre, r):
    put("nucleus", ball(centre, r, 48))
    put("nucleolus", ball(np.add(centre, (0.25 * r, 0.1 * r, 0.2 * r)), 0.35 * r))
    # The endoplasmic reticulum: folded sheets around one side of the nucleus.
    for fold in range(3):
        put("endoplasmic_reticulum", pv.Sphere(radius=r + 0.25 + 0.22 * fold, center=centre, start_theta=100, end_theta=230, start_phi=50, end_phi=130, theta_resolution=40, phi_resolution=24))


def golgi(centre):
    for level in range(5):
        disc = ball(centre, (0.75 - 0.07 * level, 0.05, 0.45 - 0.04 * level)).translate((0, 0.17 * level, 0))
        disc.points[:, 1] += 0.25 * (disc.points[:, 0] - centre[0]) ** 2
        put("golgi", disc)
    for x, z in ((0.95, 0.2), (-0.95, 0.1), (0.8, -0.35)):
        put("vesicles", ball(np.add(centre, (x, 0.45, z)), 0.12, 16))


def animal_cell():
    put("membrane", ball((0, 0, 0), (4, 3.4, 3.4), 72))
    nucleus((-0.5, 0.2, 0), 1.25)
    golgi((1.8, 0.4, 0.6))
    for number, at in enumerate(((0.9, -1.9, 0.6), (-2, -1.6, -0.6), (0.6, 2.2, -0.6)), 1):
        mitochondrion(number, at)
    for at, along in (((1.6, -0.6, -1), (1, 0, 0)), ((2, -0.6, -1), (0, 1, 0))):
        put("centrioles", pv.Cylinder(center=at, direction=along, radius=0.12, height=0.5))
    for number, at in enumerate(((2.4, -1.2, 0.8), (-2.2, 1.7, 0.6)), 1):
        put(f"lysosome_{number}", ball(at, 0.3))


def plant_cell():
    put("cell_wall", block((0, 0, 0), (4.4, 3.2, 2.7)))
    put("membrane", block((0, 0, 0), (4.15, 2.95, 2.45)))
    put("vacuole", ball((0.9, 0.3, 0), (2.2, 1.7, 1.6), 48))
    nucleus((-2.5, 0.6, 0), 0.9)
    golgi((-2.3, -1.3, 1))
    for number, at in enumerate(((0, 2.4, 0.5), (2.4, 2.35, -0.6), (0.6, -2, 0.8), (2.9, -1.9, -0.4)), 1):
        chloroplast(number, at)
    for number, at in enumerate(((-1.3, -2.1, -0.9), (-0.9, 1.9, -1.4)), 1):
        mitochondrion(number, at)


scene_name = sys.argv[2] if len(sys.argv) > 2 else "homologues"
pairs = int(sys.argv[3]) if len(sys.argv) > 3 else 2
PLATE = 1 + 0.3 * pairs
REACH, SPREAD = 2.8, PLATE + 1.5
# The chromatid that faces the other homologue, the one that crosses over, by the pole its chromosome goes to.
CROSSED = {1: 2, 2: 1}
if not 1 <= pairs <= 4:
    sys.exit("PAIRS is 1 to 4: more parts than that cannot be told apart, nor labelled by add_model")
if scene_name == "chromosome":
    chromosome("chr1a", np.zeros(3), 1.1, 0.75)
elif scene_name == "homologues":
    chromosome("chr1a", np.array([-0.62, 0, 0]), 1.1, 0.75, partner="b", crossed=CROSSED[1])
    chromosome("chr1b", np.array([0.62, 0, 0]), 1.1, 0.75, partner="a", crossed=CROSSED[2])
elif scene_name == "animal_cell":
    animal_cell()
elif scene_name == "plant_cell":
    plant_cell()
elif scene_name in {f"{kind}_{phase}" for kind in ("mitosis", "meiosis_1", "meiosis_2") for phase in ("metaphase", "anaphase")}:
    kind, _, phase = scene_name.rpartition("_")
    divide(kind, phase, pairs)
else:
    sys.exit(f"no scene named {scene_name}; the scenes are in the docstring")

scene = trimesh.Scene()
for name, shapes in parts.items():
    meshes = []
    for shape in shapes:
        surface = shape.triangulate().clean()
        meshes.append(trimesh.Trimesh(surface.points, surface.regular_faces, process=False))
    mesh = trimesh.util.concatenate(meshes)
    scene.add_geometry(painted(mesh, colours[name]) if name in colours else mesh, node_name=name, geom_name=name)
scene.export(sys.argv[1] if len(sys.argv) > 1 else "model.glb")
print("nodes:", " ".join(parts))
if colours:
    print("colours: homologue a is blue, homologue b orange; a crossed-over piece keeps the colour of the one it came from")
