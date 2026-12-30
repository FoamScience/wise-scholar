A 3D model is a .glb in the course workspace, written by a program there; add_model shows it. When a `[tools]` line
names a model pack that covers the shape, find_model gives a ready one, shown by its ID. Else pick the recipe that
fits the source of the shape, adapt it, and run it:

- cadquery: solids you build (a part, an assembly, a mechanism), with CadQuery's sketch, extrude, revolve and
  boolean operations. The first choice for anything designed.
- ocp: the same solids through OCCT directly (OCP), when CadQuery lacks an operation or the shapes come from OCCT
  code; names reach the GLB through an XCAF document.
- mesh: triangle meshes you have or make (STL, OBJ, PLY, OFF files from a scan, a slicer or another program).
- field: a simulation result (CFD, FEA) as iso-surfaces at chosen levels of one field.
- colourmap: a simulation result painted with a colour map on the domain's boundary and a slice; pass add_model
  the legend it prints.
- cell: chromosomes and cells for biology (a replicated chromosome, homologues that crossed over, the stages of
  mitosis and meiosis, an animal or a plant cell), each chromatid and organelle a part. It prints the node names;
  label them in the course's language, hide the membrane or wall first, and add what the lesson needs with its shapes.
  Homologues have a colour each, which needs no legend: say in the lesson text what the colours it prints stand for.

How to run one:

1. model_help("<recipe>") gives the program. It is a uv script: the `# /// script` block names its dependencies.
2. write_file it into the workspace under a name of your own, never the name of a library it imports (the file
   would hide the library). Change the shapes, the part names and the input files; keep the export.
3. {fetch}
4. add_model the .glb with parts naming the nodes the program wrote; a part that covers the idea (a shroud, a
   casing) goes in hidden too, so the learner first sees what it hides.

Node names are the part ids add_model checks: short, lowercase, no spaces (hub, blade_1, inlet). Every part has
its own name; two parts with one name are refused. The viewer paints every part in one colour, or in the file's
vertex colours (colourmap, cell), and lights up the one the learner picks, so a part is told apart by its shape and place,
never by colour: a field becomes iso-surfaces, one named node per level, or a colour map with its legend. Explode
pulls the top-level nodes apart from the centre; keep the parts the learner should see separately at the top level.
A file over 20 MB is refused; mesh coarser (a larger tolerance) or decimate.
