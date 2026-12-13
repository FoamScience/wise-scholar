"""Whether a research course's papers come from one field: each paper's opening, embedded with the search model, is
set against the center of the others, and a paper far below the rest is named so the learner can check it. Only a
paper from another field sits that far; an off-topic paper from the same field scores like the rest and is not
named. Language alone does not set a paper apart: the model is multilingual. A warning only; nothing is removed."""
import numpy as np

from . import db, search

HEAD = 4000  # characters of a paper's opening sections: its title, abstract and introduction
FEWEST = 3  # with two papers neither one is the odd one
# A paper is off the theme when its cosine to the others' center is far below the course's median, both against
# the spread of the scores (robust z) and outright, so a tight set does not flag a paper that is only a little apart.
# Calibrated on 70 real papers with the real model: two planted off-theme texts at z -7.1 and -7.9, the lowest of
# the Japanese and Chinese papers on the theme at z -3.2. Off-topic papers from the course's own field score z 0.1..0.3.
FAR_Z = 5.0
FAR_GAP = 0.2


def far(vectors: np.ndarray) -> list[int]:
    """Indices of the unit vectors that sit far from the center of the others."""
    if len(vectors) < FEWEST:
        return []
    total = vectors.sum(axis=0)
    rest = total - vectors
    scores = np.einsum("ij,ij->i", vectors, rest) / np.maximum(np.linalg.norm(rest, axis=1), 1e-12)
    median = np.median(scores)
    spread = max(float(np.median(np.abs(scores - median))) * 1.4826, 1e-6)
    return [i for i, s in enumerate(scores) if median - s >= FAR_GAP and (median - s) / spread >= FAR_Z]


def off_theme(course: dict) -> list[int] | None:
    """Ids of the course's read papers that look like another field than the others; None when the search model is not
    installed, so nothing was checked."""
    if course["kind"] != "research":
        return []
    if not search.available():
        return None
    heads: dict[int, list[str]] = {}
    # only the sections that start within HEAD characters, cut; their titles carry the file's name, so they are left out
    for s in db.rows(
        "SELECT source_id, text FROM ("
        " SELECT s.source_id, s.id, substr(s.text, 1, ?) AS text, sum(length(s.text)) OVER (PARTITION BY s.source_id ORDER BY s.id) - length(s.text) AS before"
        " FROM source_sections s JOIN sources src ON src.id = s.source_id WHERE src.course_id = ? AND src.status = 'ready'"
        ") WHERE before < ? ORDER BY source_id, id",
        HEAD, course["id"], HEAD,
    ):
        heads.setdefault(s["source_id"], []).append(s["text"])
    if len(heads) < FEWEST:
        return []
    ids = list(heads)
    return [ids[i] for i in far(search.encode(["\n".join(parts)[:HEAD] for parts in heads.values()]))]
