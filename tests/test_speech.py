import importlib.util
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock

import pytest

os.environ.setdefault("WISE_SCHOLAR_DB", os.path.join(tempfile.mkdtemp(), "test.db"))

from wise_scholar import speech  # noqa: E402

_spec = importlib.util.spec_from_file_location("speech_worker", speech.PROJECT / "worker.py")
worker = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(worker)


def test_word_match_marks_what_the_recogniser_heard():
    words = speech.word_match("Der Kühlschrank ist voll, wir müssen nicht einkaufen.", "der kühlschrank ist leer wir müssen einkaufen")
    assert [w["word"] for w in words] == ["Der", "Kühlschrank", "ist", "voll", "wir", "müssen", "nicht", "einkaufen"]
    assert [w["score"] for w in words] == [1.0, 1.0, 1.0, 0.0, 1.0, 1.0, 0.0, 1.0]
    assert all(w["score"] == 0.0 for w in speech.word_match("Guten Morgen", ""))


def test_make_podcast_checks_the_dialogue_before_rendering():
    import asyncio

    from wise_scholar import db
    from wise_scholar.tools import language as language_tools

    profile = db.conn.execute("INSERT INTO profiles (name) VALUES ('Pod')").lastrowid
    lesson = db.create_lesson(db.create_course("Rust", profile)["id"], "Ownership", "lesson")
    line = language_tools.Line(speaker="Anna", text="Heute reden wir über Ownership. " * 4)
    other = language_tools.Line(speaker="Tom", text="Ja, und über Borrowing. " * 4)
    run = lambda **kw: asyncio.run(language_tools.make_podcast(lesson, "Cast", "de-DE", **kw))  # noqa: E731

    assert "exactly two speakers" in run(lines=[line] * 10)
    assert "words" in run(lines=[line, other] * 5)
    assert "split them" in run(lines=[language_tools.Line(speaker="Anna", text="x " * 200), other] * 50)
    full = [line, other] * 28
    assert "outside the dialogue" in run(lines=full, questions=[language_tools.CastQuestion(after_line=60, question="q", kind="open", answer_key="a", explanation="e")])
    assert "glossary words" in run(lines=full, glossary=[language_tools.Gloss(word="Nope", meaning="x")])
    assert sum(len(l.text.split()) for l in full) in range(*language_tools.CAST_WORDS)


def test_a_clip_is_not_reused_once_phonon_reads_the_language(tmp_path, monkeypatch):
    monkeypatch.setattr(speech, "PROJECT", tmp_path)
    german, french = (speech.tts_path("Hallo.", lang) for lang in ("de-DE", "fr-FR"))
    (tmp_path / "models" / "phonon" / "de").mkdir(parents=True)
    assert speech.tts_path("Hallo.", "de-DE") != german
    assert speech.tts_path("Hallo.", "fr-FR") == french
    assert speech.tts_path("Hallo.", "de-DE", "b") != speech.tts_path("Hallo.", "de-DE")


class FakePhonon:
    def save(self, out, text, voice):
        with open(out, "w") as f:
            f.write(f"{voice}: {text}")


def test_an_installed_language_is_read_by_phonon_in_both_voices(tmp_path, monkeypatch):
    monkeypatch.setattr(worker, "MODELS", tmp_path)
    monkeypatch.setattr(worker, "level", lambda path: None)
    worker.phonon_dir("de").mkdir(parents=True)
    voices = worker.Speech()
    voices.phonon["de"] = FakePhonon()
    voices.tts_engine = "piper"
    for voice in "ab":
        out = tmp_path / f"{voice}.wav"
        assert voices.tts("Hallo.", "de-DE", str(out), voice) == {"ok": True, "engine": "phonon"}
        assert out.read_text() == f"{voice}: Hallo."
    assert not voices.tts("Bonjour.", "fr-FR", str(tmp_path / "fr.wav"))["ok"]


def test_a_clip_that_could_not_be_levelled_is_not_served(tmp_path, monkeypatch):
    def fail(path):
        raise RuntimeError("no level")

    monkeypatch.setattr(worker, "MODELS", tmp_path)
    monkeypatch.setattr(worker, "level", fail)
    worker.phonon_dir("de").mkdir(parents=True)
    voices = worker.Speech()
    voices.phonon["de"] = FakePhonon()
    out = tmp_path / "clip.wav"
    with pytest.raises(RuntimeError):
        voices.tts("Hallo.", "de", str(out))
    assert not out.exists()


def test_a_cast_that_ffmpeg_cannot_encode_leaves_no_wav(tmp_path, monkeypatch):
    torch, torchaudio = MagicMock(), MagicMock()
    torch.cat.return_value.abs.return_value.max.return_value.item.return_value = 1.0
    torchaudio.save.side_effect = lambda path, *_, **__: Path(path).write_bytes(b"raw")
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setitem(sys.modules, "torchaudio", torchaudio)

    def ffmpeg(command, check):
        assert Path(command[command.index("-i") + 1]).exists()
        raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(worker.subprocess, "run", ffmpeg)
    with pytest.raises(subprocess.CalledProcessError):
        worker.Speech().concat([], 0.5, str(tmp_path / "7.opus"))
    assert torchaudio.save.called and not list(tmp_path.iterdir())
