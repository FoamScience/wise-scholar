import asyncio
import json
import logging
import os
import subprocess
import sys
import threading
import time
from contextlib import asynccontextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import anyio
import pytest
from mcp.types import CallToolResult, ImageContent, TextContent
from test_api_backend import FakeTools, session
from test_i18n import LOCALES

from wise_scholar import backends, db, settings
from wise_scholar.backends import api, openai

KEY = "sk-local-secret"


def chunk(delta: dict | None = None, finish: str | None = None, usage: dict | None = None) -> dict:
    choices = [] if delta is None else [{"index": 0, "delta": delta, "logprobs": None, "finish_reason": finish}]
    return {"id": "chatcmpl-1", "object": "chat.completion.chunk", "created": 1, "model": "some-model", "choices": choices, "usage": usage}


def call(index: int, arguments: str, id: str | None = None, name: str | None = None) -> dict:
    """One fragment of a tool call; the first one carries the id and the name."""
    first = {"id": id, "type": "function"} if id else {}
    return chunk({"tool_calls": [{"index": index, **first, "function": {**({"name": name} if name else {}), "arguments": arguments}}]})


def usage(prompt: int = 100, completion: int = 20, cached: int = 0) -> dict:
    return chunk(usage={"prompt_tokens": prompt, "completion_tokens": completion, "total_tokens": prompt + completion,
                        "prompt_tokens_details": {"cached_tokens": cached}})


def says(text: str) -> list[dict]:
    return [chunk({"role": "assistant", "content": ""}), *(chunk({"content": word}) for word in text.split(" ")), chunk({}, "stop"), usage()]


class Refuses:
    def __init__(self, status: int, code: str | None, message: str, headers: dict | None = None):
        self.status = status
        self.headers = headers or {}
        self.body = {"error": {"message": message, "type": "some_error", "param": None, "code": code}}


class Cut(list):
    """Chunks after which the server drops the connection."""


class Stall(list):
    """Chunks after which the server says nothing until the test ends."""


@pytest.fixture
def fake(monkeypatch, tmp_path):
    """A server on this machine that answers each chat completions request with the next reply."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    replies, requests, tools, over = [], [], FakeTools(), threading.Event()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append({"path": self.path, "key": self.headers["Authorization"], "body": body})
            answer = replies.pop(0)
            if isinstance(answer, Refuses):
                sent = json.dumps(answer.body).encode()
                self.send_response(answer.status)
                for name, value in answer.headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(sent)))
                self.end_headers()
                self.wfile.write(sent)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            for part in answer:
                self._send(json.dumps(part))
            if isinstance(answer, Stall):
                over.wait(20)
            if isinstance(answer, (Cut, Stall)):
                self.close_connection = True
                return
            self._send("[DONE]")
            self.wfile.write(b"0\r\n\r\n")

        def _send(self, data: str):
            line = f"data: {data}\n\n".encode()
            self.wfile.write(f"{len(line):x}\r\n".encode() + line + b"\r\n")

    @asynccontextmanager
    async def connect(token):
        async with anyio.create_task_group():
            yield tools

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    monkeypatch.setenv("OPENAI_BASE_URL", f"http://127.0.0.1:{server.server_port}/private/v1")
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    monkeypatch.setattr(api, "_tools", connect)
    monkeypatch.setattr(api, "model_for", lambda phase: "some-model")

    def use(*answers):
        replies[:] = answers
        requests.clear()
        return requests, tools

    yield use
    over.set()
    server.shutdown()
    server.server_close()


def turn(prompt="hi", *, session_id="s1", resume=False, retries=0) -> list[dict]:
    async def run():
        await openai.start()
        if openai._client:
            openai._client.max_retries = retries
        try:
            return [e async for e in openai.run_turn(
                prompt, session_id=session_id, resume=resume, name="n", cwd=Path("/workspace/course"), phase="lesson", token="t",
            )]
        finally:
            await openai.stop()

    return asyncio.run(run())


def fragment(id: str | None = None, name: str | None = None, arguments: str | None = None, **index) -> dict:
    return chunk({"tool_calls": [{**index, "id": id, "function": {"name": name, "arguments": arguments}}]})


def test_a_text_reply_streams_and_the_next_turn_goes_on_in_the_session(fake):
    requests, _ = fake([*says("Hello there")[:-1], usage(100, 20, cached=60)], says("Again"))
    events = turn("first")
    assert events[:-1] == [
        {"type": "session.started", "session_id": "s1"}, {"type": "chat.break"},
        {"type": "chat.delta", "text": "Hello"}, {"type": "chat.delta", "text": "there"},
    ]
    assert events[-1] == {"type": "turn.done", "ok": True, "error": None, "usage": {
        "model": "some-model", "input": 40, "output": 20, "cache_read": 60, "cache_write": 0, "cost": None}}
    assert requests[0]["path"] == "/private/v1/chat/completions" and requests[0]["key"] == f"Bearer {KEY}"
    body = requests[0]["body"]
    assert body["model"] == "some-model" and body["stream"] is True and body["stream_options"] == {"include_usage": True}
    assert body["tools"] == [{"type": "function", "function": {"name": "add_block", "description": "Add a block.", "parameters": {"type": "object"}}}]
    assert turn("second", resume=True)[-1]["ok"]
    assert requests[1]["body"]["messages"] == [
        {"role": "system", "content": backends.system_prompt("lesson")}, {"role": "user", "content": "first"},
        {"role": "assistant", "content": "Hellothere"}, {"role": "user", "content": "second"},
    ]


def test_several_tool_calls_in_one_turn_run_in_order_and_each_gets_its_reply(fake):
    requests, tools = fake([
        chunk({"role": "assistant", "content": "Two."}), call(0, "", "c1", "add_block"), call(0, '{"text": '), call(0, '"x"}'),
        call(1, "", "c2", "Add_Note"), call(1, '{"text": "y"}'), chunk({}, "tool_calls"), usage(),
    ], says("Done"))
    events = turn()
    assert events[-1]["ok"] and events[-1]["usage"]["input"] == 200
    assert [e["tool"] for e in events if e["type"] == "activity"] == ["add_block", "add_note"]
    assert tools.calls == [("add_block", {"text": "x"}), ("Add_Note", {"text": "y"})]
    assert requests[1]["body"]["messages"][2:] == [
        {"role": "assistant", "content": "Two.", "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "add_block", "arguments": '{"text": "x"}'}},
            {"id": "c2", "type": "function", "function": {"name": "Add_Note", "arguments": '{"text": "y"}'}},
        ]},
        {"role": "tool", "tool_call_id": "c1", "content": "added"}, {"role": "tool", "tool_call_id": "c2", "content": "added"},
    ]


def test_a_failed_tool_call_and_unreadable_arguments_answer_as_errors(fake):
    requests, tools = fake(
        [call(0, "{}", "c1", "add_block"), call(1, '{"text": ', "c2", "add_block"), chunk({}, "tool_calls"), usage()], says("Sorry"),
    )
    tools.fail = True
    assert turn()[-1]["ok"]
    assert tools.calls == [("add_block", {})]
    asked, first, second = requests[1]["body"]["messages"][2:]
    assert first["content"] == "error: refused" and second["content"] == "error: the arguments are not a JSON object"
    assert asked["tool_calls"][1]["function"]["arguments"] == "{}"


def test_pictures_a_tool_returns_follow_all_the_tool_replies_in_a_user_message(fake, monkeypatch):
    requests, tools = fake([call(0, "", "c1", "look"), call(1, "", "c2", "look"), chunk({}, "tool_calls"), usage()], says("Nice"))

    async def look(name, arguments):
        return CallToolResult(content=[TextContent(type="text", text="A."), ImageContent(type="image", data="QUJD", mime_type="image/png")])

    monkeypatch.setattr(tools, "call_tool", look)
    assert turn()[-1]["ok"]
    sent = requests[1]["body"]["messages"][3:]
    assert [m["role"] for m in sent] == ["tool", "tool", "user"]
    assert sent[2]["content"][1:] == [{"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}}] * 2


@pytest.mark.parametrize("ending", [Cut, list], ids=["connection dropped", "stream ended early"])
def test_a_cut_off_stream_ends_the_turn_and_never_runs_the_half_call(fake, ending):
    _, tools = fake(ending([chunk({"role": "assistant", "content": "Half"}), call(0, '{"text": "x"}', "c1", "add_block")]))
    events = turn()
    assert {"type": "chat.delta", "text": "Half"} in events
    assert events[-1] == {"type": "turn.done", "ok": False, "usage": None,
                          "error": "the model API could not be reached, or its reply was cut off"}
    assert tools.calls == [] and [m["role"] for m in session()] == ["user"]


def test_a_rate_limit_is_retried_and_then_ends_the_turn_with_its_code(fake):
    limit = Refuses(429, "rate_limit_exceeded", "Rate limit reached for requests")
    requests, _ = fake(limit, says("Through"))
    assert turn(retries=1)[-1]["ok"] and len(requests) == 2
    requests, _ = fake(Refuses(429, "rate_limit_exceeded", "Slow down", {"Retry-After": "1"}), says("Through"))
    began = time.monotonic()
    assert turn(session_id="s3", retries=1)[-1]["ok"] and len(requests) == 2
    # Without the header the first retry waits half a second at most.
    assert time.monotonic() - began >= 1
    fake(limit)
    done = turn(session_id="s2")[-1]
    assert not done["ok"] and done["error"] == "the model API answered 429 (rate_limit_exceeded)"


def test_the_key_and_the_server_paths_never_reach_the_learner_or_the_key_the_log(fake, caplog):
    caplog.set_level(logging.DEBUG)
    for status in (401, 403, 404, 500):
        fake(Refuses(status, None, f"no {KEY} at /private/v1, model file /srv/models/x"))
        assert turn(session_id=f"s{status}")[-1]["error"] == f"the model API answered {status}"
    fake([chunk({"content": "Hm"}), {"error": {"message": f"{KEY} /srv/models/x", "type": "server_error", "code": None}}])
    assert turn(session_id="s5")[-1]["error"] == "the model API failed during its reply"
    ours = [r.getMessage() for r in caplog.records if r.name == openai.__name__]
    assert len(ours) == 3 and all("[key]" in line for line in ours)
    assert KEY not in caplog.text


def test_a_refusal_and_a_reply_past_the_token_limit_end_the_turn(fake):
    fake([chunk({"refusal": "No."}), chunk({}, "stop"), usage()])
    assert "declined" in turn()[-1]["error"]
    fake([chunk({"content": "x"}), chunk({}, "content_filter"), usage()])
    assert "declined" in turn(session_id="s2")[-1]["error"]
    _, tools = fake([call(0, '{"te', "c1", "add_block"), chunk({}, "length"), usage()])
    done = turn(session_id="s3")[-1]
    assert "token limit" in done["error"] and done["usage"]["output"] == 20
    assert tools.calls == [] and [m["role"] for m in session("s3")] == ["user"]


@pytest.mark.parametrize("ending", [[chunk({}, "content_filter")], [chunk({"refusal": "No."}), chunk({}, "tool_calls")]])
def test_a_refused_reply_with_calls_stays_out_of_the_session(fake, ending):
    requests, tools = fake([call(0, "{}", "c1", "add_block"), *ending, usage()], says("Fine"))
    assert "declined" in turn()[-1]["error"] and tools.calls == []
    assert turn("again", resume=True)[-1]["ok"]
    assert [m["role"] for m in requests[1]["body"]["messages"]] == ["system", "user", "user"]


def test_without_a_key_the_server_starts_and_the_turn_says_so(fake, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY")
    requests, _ = fake(says("Hi"))
    assert turn()[-1]["ok"] and len(requests) == 1
    monkeypatch.delenv("OPENAI_BASE_URL")
    requests, _ = fake(says("Hi"))
    done = turn(session_id="s2")[-1]
    assert not done["ok"] and "no OPENAI_API_KEY" in done["error"] and requests == []


@pytest.mark.parametrize("parts", [
    [fragment("c1", "one", '{"n":', index=0), fragment(None, None, "1}", index=0), fragment("c2", "two", '{"n": 2}', index=0)],
    [fragment("c1", "one", '{"n":'), fragment(None, None, "1}"), fragment("c2", "two", '{"n":'), fragment("c2", None, "2}")],
    [fragment("c1", "one", '{"n":', index=0), fragment(None, None, "1}"), fragment("c2", "two", '{"n": 2}')],
    [fragment("c1", "one", '{"n":', index=0), fragment("c2", "two", '{"n":', index=1),
     fragment(None, None, "1}", index=0), fragment(None, None, "2}", index=1)],
], ids=["index 0 for all", "no index", "some without an index", "interleaved"])
def test_calls_stay_apart_however_the_server_numbers_them(fake, parts):
    requests, tools = fake([*parts, chunk({}, "tool_calls"), usage()], says("Done"))
    assert turn()[-1]["ok"]
    assert tools.calls == [("one", {"n": 1}), ("two", {"n": 2})]
    assert [m["tool_call_id"] for m in requests[1]["body"]["messages"] if m["role"] == "tool"] == ["c1", "c2"]


def test_calls_without_an_id_get_one_of_their_own(fake):
    requests, _ = fake([fragment(None, "one", "{}", index=0), fragment("", "two", "{}", index=1), chunk({}, "tool_calls"), usage()], says("Done"))
    assert turn()[-1]["ok"]
    asked, *answers = requests[1]["body"]["messages"][2:]
    ids = [c["id"] for c in asked["tool_calls"]]
    assert all(ids) and len(set(ids)) == 2 and [m["tool_call_id"] for m in answers] == ids


@pytest.mark.parametrize("index", [{}, {"index": 0}], ids=["no index", "index 0 for all"])
@pytest.mark.parametrize("second", ["two", "one"], ids=["another tool", "the same tool"])
def test_a_name_after_the_arguments_starts_a_new_call_when_there_are_no_ids(fake, index, second):
    _, tools = fake([
        fragment(None, "one", '{"n":', **index), fragment(None, None, "1}", **index),
        fragment(None, second, '{"n":', **index), fragment(None, None, "2}", **index), chunk({}, "tool_calls"), usage(),
    ], says("Done"))
    assert turn()[-1]["ok"] and tools.calls == [("one", {"n": 1}), (second, {"n": 2})]


@pytest.mark.parametrize("index", [{}, {"index": 0}], ids=["no index", "index 0"])
def test_a_name_repeated_in_every_fragment_is_one_call(fake, index):
    parts = [fragment(None, "one", text, **index) for text in ("", '{"n":', " 1", "}", "")]
    _, tools = fake([*parts, chunk({}, "tool_calls"), usage()], says("Done"))
    events = turn()
    assert tools.calls == [("one", {"n": 1})] and [e["tool"] for e in events if e["type"] == "activity"] == ["one"]


def test_chunks_with_missing_fields_count_as_empty(fake):
    fake([
        {**chunk(), "choices": None}, {**chunk(), "choices": [{"index": 0}]}, {**chunk(), "choices": [{"index": 0, "delta": None}]},
        chunk({"content": "Hi"}), chunk({}, "stop"), chunk(usage={"completion_tokens": 3}),
    ])
    done = turn()[-1]
    assert done["ok"] and (done["usage"]["input"], done["usage"]["output"]) == (0, 3)


def test_a_claude_model_behind_a_gateway_records_no_cost(fake):
    fake([{**c, "model": "claude-sonnet-5-5"} for c in says("Hi")])
    done = turn()[-1]
    assert done["usage"]["model"] == "claude-sonnet-5-5" and done["usage"]["cost"] is None


def test_a_cancelled_turn_ends_at_once_and_the_session_goes_on(fake):
    requests, tools = fake(Stall([chunk({"content": "Half"}), call(0, "{}", "c1", "add_block")]), says("Back"))

    async def run():
        await openai.start()
        events = openai.run_turn("hi", session_id="s1", resume=False, name="n", cwd=Path("/workspace/course"), phase="lesson", token="t")
        async for event in events:
            if event["type"] == "activity":
                break
        await events.aclose()
        await openai.stop()

    began = time.monotonic()
    asyncio.run(run())
    assert time.monotonic() - began < 5
    assert tools.calls == [] and [m["role"] for m in session()] == ["user"]
    assert turn("again", resume=True)[-1]["ok"] and len(requests) == 2


def test_a_field_that_is_too_long_drops_no_turns(fake):
    fake(says("0"), says("1"))
    turn("turn 0")
    turn("turn 1", resume=True)
    requests, _ = fake(Refuses(400, "string_above_max_length", "Invalid 'tools[0].function.name': string too long."))
    assert turn("turn 2", resume=True)[-1]["error"] == "the model API answered 400 (string_above_max_length)"
    assert len(requests) == 1 and [m["content"] for m in session() if m["role"] == "user"] == ["turn 0", "turn 1", "turn 2"]


@pytest.mark.parametrize("code, message", [
    ("context_length_exceeded", "too many tokens"), (None, "This model's maximum context length is 8192 tokens."),
])
def test_a_session_past_the_context_drops_its_older_turns_and_asks_again(fake, code, message):
    fake(says("0"), says("1"), says("2"))
    for n in range(3):
        turn(f"turn {n}", resume=n > 0)
    requests, _ = fake(Refuses(400, code, message), says("Still here"))
    assert turn("turn 3", resume=True)[-1]["ok"]
    assert [m["content"] for m in requests[1]["body"]["messages"] if m["role"] == "user"] == ["turn 2", "turn 3"]


@pytest.mark.parametrize("agent, refused", [("openai/some/model", False), ("openai", True), ("openai/", True)])
def test_the_backend_starts_only_with_a_model(agent, refused):
    env = {**os.environ, "WISE_SCHOLAR_AGENT": agent, "WISE_SCHOLAR_MODELS": ""}
    code = "from wise_scholar.backends import model_for; print(model_for('lesson'), model_for('cards'))"
    run = subprocess.run([sys.executable, "-c", code], env=env, cwd=Path(__file__).parents[1], capture_output=True, text=True)
    assert "needs a model" in run.stderr if refused else run.stdout == "some/model some/model\n"


def test_the_settings_page_messages_are_translated():
    for value in ("codex", "openai"):
        for code in ("fr", "ar"):
            assert settings._value_problem(settings.BY_NAME["WISE_SCHOLAR_AGENT"], value) in LOCALES[code]["server"]
