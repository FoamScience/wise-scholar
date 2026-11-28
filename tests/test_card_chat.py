import asyncio
import os
import tempfile

os.environ.setdefault("WISE_SCHOLAR_DB", os.path.join(tempfile.mkdtemp(), "test.db"))

import pytest  # noqa: E402

from wise_scholar import app, challenge, db, speech, tutor  # noqa: E402
from wise_scholar.tools import language, lesson_flow, practice, quizzes  # noqa: E402

REPLY = "What do you already know?"
RECAP = "I posed the opening question."

CAST = [language.Line(speaker="Anna", text="Heute reden wir über Ownership. " * 4), language.Line(speaker="Tom", text="Ja, und über Borrowing. " * 4)] * 28
SORT = [quizzes.SortItem(text=f"item {n}", category="ab"[n % 2]) for n in range(6)]

# Every tool that shows a card the learner answers next, posing it in the given lesson.
CARD_TOOLS = {
    "pose_challenge": lambda lesson: practice.pose_challenge(lesson, "Try."),
    "pose_comparison": lambda lesson: practice.pose_comparison(lesson, "Compare.", "left", "right", "When?"),
    "pose_exercise": lambda lesson: practice.pose_exercise(lesson, "Run.", [practice.ExerciseFile(path="p/a.py", content="x")], "true"),
    "pose_teachback": lambda lesson: practice.pose_teachback(lesson, "Explain.", "Points."),
    "ask_network": lambda lesson: practice.ask_network(lesson, "uv sync", "The packages."),
    "pose_quiz": lambda lesson: quizzes.pose_quiz(lesson, "Which?", "choice", "a", "Because.", ["a", "b"]),
    "pose_sort": lambda lesson: quizzes.pose_sort(lesson, "Sort them.", ["a", "b"], SORT, "Why."),
    "pose_vocab_check": lambda lesson: language.pose_vocab_check(lesson, "de"),
    "pose_writing": lambda lesson: language.pose_writing(lesson, "Write."),
    "pose_speaking": lambda lesson: language.pose_speaking(lesson, "answer", "Say it.", "de-DE"),
    "make_podcast": lambda lesson: language.make_podcast(
        lesson, "Cast", "de-DE", CAST, questions=[language.CastQuestion(after_line=1, question="Who?", kind="open", answer_key="Anna", explanation="She opens.")],
    ),
    "ask": lambda lesson: lesson_flow.ask(lesson, f"Pick one ({len(db.blocks(lesson))})", ["little", "a lot"]),
}


@pytest.fixture
def lesson(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "WORKSPACE", tmp_path / "workspace")
    monkeypatch.setattr(speech, "available", lambda: True)
    monkeypatch.setattr(language, "_start_render", lambda block_id: None)
    who = db.conn.execute("INSERT INTO profiles (name) VALUES (?)", (tmp_path.name,)).lastrowid
    lesson_id = db.create_lesson(db.create_course("Volutes", who)["id"], "Tongue", "lesson")
    db.add_block(lesson_id, "challenge", "Solved before.", {**challenge.new(), "solved": True})
    return lesson_id


def _turn(monkeypatch, lesson_id: int, pose, fresh: int = 0) -> tuple[str, list[str]]:
    """The reply a turn stores when it writes REPLY, poses a card with pose, then writes RECAP; the first `fresh` tries
    end calling a tool the backend lacks."""
    posed = []

    async def run_turn(prompt, **kwargs):
        nonlocal fresh
        yield {"type": "chat.delta", "text": REPLY}
        posed.append(await pose(lesson_id))
        yield {"type": "chat.break"}
        yield {"type": "chat.delta", "text": RECAP}
        if fresh:
            fresh -= 1
            yield {"type": "turn.done", "ok": False, "error": "No such tool available: ask", "fresh": True}
            return
        yield {"type": "turn.done", "ok": True, "error": None}

    monkeypatch.setattr(app.backend, "run_turn", run_turn)
    app._turns[lesson_id] = None
    asyncio.run(app._run_turn(db.lesson(lesson_id), "[learner] go"))
    return db.row("SELECT text FROM messages WHERE lesson_id = ? ORDER BY id DESC", lesson_id)["text"], posed


def test_every_pose_tool_is_a_card_tool():
    posing = {t.name for t in asyncio.run(tutor.mcp.list_tools()) if t.name.startswith("pose_")}
    assert posing <= CARD_TOOLS.keys()


@pytest.mark.parametrize("tool", CARD_TOOLS)
def test_a_recap_written_after_a_card_stays_out_of_the_reply(lesson, monkeypatch, tool):
    reply, [posed] = _turn(monkeypatch, lesson, CARD_TOOLS[tool])
    assert posed.startswith(("shown", "asked")), posed
    assert reply == REPLY


def test_a_fresh_retry_is_a_new_reply_open_until_its_own_card(lesson, monkeypatch):
    tries = []

    async def pose_first(lesson_id):
        # only the first try poses; the retry's whole reply stays when the turn is reopened for it
        tries.append(lesson_id)
        return await CARD_TOOLS["ask"](lesson_id) if len(tries) == 1 else "nothing posed"

    assert _turn(monkeypatch, lesson, pose_first, fresh=1)[0] == f"{REPLY}\n\n{RECAP}"


def test_an_offline_batch_goes_on_past_its_cards(lesson, monkeypatch):
    db.conn.execute("UPDATE lessons SET batch = 1 WHERE id = ?", (lesson,))
    assert _turn(monkeypatch, lesson, CARD_TOOLS["ask"])[0] == f"{REPLY}\n\n{RECAP}"
