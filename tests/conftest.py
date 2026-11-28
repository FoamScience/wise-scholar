import os
import re
import tempfile
import zlib

import numpy as np
import pytest

os.environ.setdefault("WISE_SCHOLAR_DB", os.path.join(tempfile.mkdtemp(), "test.db"))


class Words:
    """Stands in for the search model: a text's vector is the sum of one fixed random vector per word, so texts
    sharing words are close and texts sharing none are not."""

    def encode(self, texts: list[str]) -> np.ndarray:
        return np.array([
            sum((np.random.default_rng(zlib.crc32(w.encode())).standard_normal(64) for w in re.findall(r"\w+", t.lower())), np.zeros(64))
            for t in texts
        ])


@pytest.fixture(autouse=True)
def search_model(monkeypatch):
    from wise_scholar import search

    monkeypatch.setattr(search, "_model", Words())


@pytest.fixture
def hints(monkeypatch):
    """The hint ladder on, as WISE_SCHOLAR_HINTS=1 sets it; off is the default."""
    from wise_scholar import challenge

    monkeypatch.setattr(challenge, "HINTS", True)


@pytest.fixture(autouse=True)
def model_drawing(monkeypatch):
    """A model's snapshot drawn by a stub, so no test starts a browser; a test of the real drawing puts it back."""
    import io

    from PIL import Image

    from wise_scholar import model_snapshot

    async def drawn(digest: str) -> bytes:
        out = io.BytesIO()
        Image.new("RGB", (4, 3), "teal").save(out, "PNG")
        return out.getvalue()

    monkeypatch.setattr(model_snapshot, "_draw", drawn)
