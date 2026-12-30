"""Bridge to the speech worker in speech/, which runs in its own environment and is installed by `make speech`."""
import asyncio
import difflib
import hashlib
import json
import logging
import os
import re
from pathlib import Path

from . import db

PROJECT = db.ROOT / "speech"
AUDIO = db.DB_PATH.parent / "audio"
IDLE_SECONDS = 600
REQUEST_TIMEOUT = 300
WORD = re.compile(r"[^\W_]+(?:['’-][^\W_]+)*")
PODCASTS = os.environ.get("WISE_SCHOLAR_PODCASTS") == "1"
HINT = "Speech is off. Run `make speech` once to install the local voices and the recogniser (about 7 GB)."

log = logging.getLogger(__name__)


def available() -> bool:
    return (PROJECT / ".venv").exists() and (PROJECT / "models").exists()


class Worker:
    def __init__(self):
        self.proc: asyncio.subprocess.Process | None = None
        self.log = None
        self.lock = asyncio.Lock()
        self.idle: asyncio.TimerHandle | None = None

    async def request(self, payload: dict) -> dict:
        if not available():
            raise RuntimeError(HINT)
        async with self.lock:
            if self.proc is None or self.proc.returncode is not None:
                await self._start()
            self.proc.stdin.write((json.dumps(payload) + "\n").encode())
            await self.proc.stdin.drain()
            try:
                line = await asyncio.wait_for(self.proc.stdout.readline(), REQUEST_TIMEOUT)
            except TimeoutError:
                self.stop()
                raise RuntimeError(f"the speech worker did not answer within {REQUEST_TIMEOUT} s and was stopped") from None
            self._touch()
        if not line:
            raise RuntimeError("the speech worker stopped; see data/speech.log")
        res = json.loads(line)
        if not res.get("ok"):
            raise RuntimeError(res.get("error", "speech worker error"))
        return res

    async def _start(self) -> None:
        # Offline: models were fetched by `make speech`; nothing is downloaded while learning.
        env = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"} | {"HF_HUB_OFFLINE": "1"}
        AUDIO.mkdir(parents=True, exist_ok=True)
        self.log = open(AUDIO.parent / "speech.log", "ab")
        self.proc = await asyncio.create_subprocess_exec(
            "uv", "run", "--no-sync", "--project", str(PROJECT), "python", str(PROJECT / "worker.py"),
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=self.log,
        )

    def _touch(self) -> None:
        if self.idle:
            self.idle.cancel()
        self.idle = asyncio.get_running_loop().call_later(IDLE_SECONDS, self.stop)

    def stop(self) -> None:
        if self.proc and self.proc.returncode is None:
            self.proc.terminate()
        if self.log:
            self.log.close()
            self.log = None


worker = Worker()


def tts_path(text: str, lang: str, voice: str = "a") -> Path:
    phonon = (PROJECT / "models" / "phonon" / lang.split("-")[0].lower()).exists()
    key = f"{'phonon' if phonon else 'chatterbox'}\n{lang}\n{voice}\n{text}"
    return AUDIO / "tts" / f"{hashlib.sha1(key.encode()).hexdigest()}.wav"


async def tts(text: str, lang: str, voice: str = "a") -> Path:
    path = tts_path(text, lang, voice)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        await worker.request({"op": "tts", "text": text, "lang": lang, "out": str(path), "voice": voice})
    return path


async def concat(parts: list[Path], out: Path, gap: float = 0.5) -> dict:
    """One opus file from clips with a pause between them: {starts: [seconds per clip], duration}."""
    out.parent.mkdir(parents=True, exist_ok=True)
    return await worker.request({"op": "concat", "parts": [str(p) for p in parts], "gap": gap, "out": str(out)})


def podcast_path(block_id: int) -> Path:
    return AUDIO / "podcasts" / f"{block_id}.opus"


def podcast_ids(lesson_ids: list[int]) -> list[int]:
    """The podcast blocks of the lessons, read before they are deleted."""
    marks = ",".join("?" * len(lesson_ids))
    return [r["id"] for r in db.rows(f"SELECT id FROM blocks WHERE kind = 'podcast' AND lesson_id IN ({marks})", *lesson_ids)]


def remove_podcasts(block_ids: list[int]) -> None:
    """Remove the audio of deleted podcast blocks, once the delete has committed, and the .wav a worker stopped while
    encoding leaves beside it. Never raises: what it cannot remove is logged and left."""
    for block_id in block_ids:
        out = podcast_path(block_id)
        for path in (out, out.with_name(f"{out.name}.wav")):
            try:
                path.unlink(missing_ok=True)
            except OSError as e:
                log.warning("audio of podcast %s not removed: %r", block_id, e)


async def stt(path: Path, lang: str | None) -> dict:
    res = await worker.request({"op": "stt", "path": str(path), "lang": lang})
    return {k: res[k] for k in ("text", "language", "words")}


async def align(path: Path, text: str) -> list[dict]:
    """Per-word confidence of a recording read against text: [{word, score, start, end}]."""
    return (await worker.request({"op": "align", "path": str(path), "text": text}))["words"]


def word_match(text: str, heard: str) -> list[dict]:
    """When a recording does not match its text at all: which target words the recogniser heard (1.0) and which not (0.0)."""
    target = WORD.findall(text)
    said = [w.lower() for w in WORD.findall(heard)]
    matched: set[int] = set()
    for tag, i1, i2, _, _ in difflib.SequenceMatcher(None, [w.lower() for w in target], said).get_opcodes():
        if tag == "equal":
            matched.update(range(i1, i2))
    return [{"word": w, "score": 1.0 if i in matched else 0.0} for i, w in enumerate(target)]
