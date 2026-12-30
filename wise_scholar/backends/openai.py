import json
import logging
import os
import re
import uuid
from collections.abc import AsyncIterator
from dataclasses import asdict, dataclass, field
from types import SimpleNamespace

import openai

from .. import tutor
from . import api, system_prompt

log = logging.getLogger(__name__)

# How servers other than OpenAI, which has an error code for it, refuse a session past the model's context.
TOO_LONG = re.compile(r"context (size|length|window)", re.IGNORECASE)

_client: openai.AsyncOpenAI | None = None


class NoKey(Exception):
    pass


async def start() -> None:
    """OPENAI_BASE_URL names any server that speaks the chat completions API; one of your own may need no key. OpenAI
    does: without a key there is no client, and each turn says so."""
    global _client
    key = os.environ.get("OPENAI_API_KEY")
    if not key and not os.environ.get("OPENAI_BASE_URL"):
        log.warning("OPENAI_API_KEY is not set: every turn will fail")
        _client = None
        return
    # The client refuses to start without a key.
    _client = openai.AsyncOpenAI(api_key=key or "none")


async def stop() -> None:
    if _client:
        await _client.close()


@dataclass
class Text:
    text: str
    type: str = "text"

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ToolUse:
    id: str
    name: str
    input: dict | str  # the text the model wrote, when that is not a JSON object
    type: str = "tool_use"

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Reply:
    """One streamed reply, put together from its chunks into the message the shared turn reads."""

    model: str
    text: str = ""
    refused: bool = False
    finish: str | None = None
    calls: list[dict] = field(default_factory=list)
    usage: SimpleNamespace = field(default_factory=lambda: SimpleNamespace(
        input_tokens=0, output_tokens=0, cache_read_input_tokens=0, cache_creation_input_tokens=0,
    ))

    def add(self, chunk) -> list[dict]:
        """Take in one chunk; returns the events it shows."""
        self.model = chunk.model or self.model
        if chunk.usage:
            cached = (chunk.usage.prompt_tokens_details and chunk.usage.prompt_tokens_details.cached_tokens) or 0
            self.usage.input_tokens = max((chunk.usage.prompt_tokens or 0) - cached, 0)
            self.usage.cache_read_input_tokens = cached
            self.usage.output_tokens = chunk.usage.completion_tokens or 0
        # The chunk that carries the usage has no choices.
        return [event for choice in chunk.choices or () for event in self._choice(choice)]

    def _choice(self, choice) -> list[dict]:
        self.finish = choice.finish_reason or self.finish
        if not (delta := choice.delta):
            return []
        self.refused = self.refused or bool(delta.refusal)
        self.text += delta.content or ""
        shown = [{"type": "chat.delta", "text": delta.content}] if delta.content else []
        return shown + [event for part in delta.tool_calls or () for event in self._fragment(part)]

    def _fragment(self, part) -> list[dict]:
        """A call comes in fragments: the id and the name once, the arguments piece by piece."""
        call = self._call_of(part)
        call["arguments"] += (part.function and part.function.arguments) or ""
        if call["name"] or not (part.function and part.function.name):
            return []
        call["name"] = part.function.name
        return [{"type": "activity", "tool": call["name"].lower()}]

    def _call_of(self, part) -> dict:
        """The call a fragment goes on with. A new id starts one even at the index of another, since some servers send
        0 for every call; a fragment without an index goes on with the last."""
        for call in reversed(self.calls):
            if part.index in (None, call["index"]) and part.id in (None, "", call["id"]):
                if part.id or not _begins_another(call, part.function):
                    return call
                break
        self.calls.append({"index": part.index, "id": part.id or f"call_{uuid.uuid4().hex}", "name": "", "arguments": ""})
        return self.calls[-1]

    @property
    def stop_reason(self) -> str | None:
        if self.refused or self.finish == "content_filter":
            return "refusal"
        return "max_tokens" if self.finish == "length" else self.finish

    @property
    def content(self) -> list[Text | ToolUse]:
        text = [Text(self.text)] if self.text else []
        return text + [ToolUse(c["id"], c["name"], _arguments(c["arguments"])) for c in self.calls]


def _begins_another(call: dict, function) -> bool:
    """Whether a fragment without an id opens a new call: it names a tool once the arguments of this one have begun. The
    same name again may only be repeated, unless the arguments are complete and more follow."""
    if not (function and function.name and call["arguments"]):
        return False
    return function.name != call["name"] or bool(function.arguments) and isinstance(_arguments(call["arguments"]), dict)


def _arguments(text: str) -> dict | str:
    try:
        value = json.loads(text or "{}")
    except ValueError:
        return text
    return value if isinstance(value, dict) else text


def _tool(tool: dict) -> dict:
    return {"type": "function", "function": {
        "name": tool["name"], "description": tool["description"], "parameters": tool["input_schema"],
    }}


def _assistant(blocks: list[dict]) -> dict:
    message = {"role": "assistant", "content": "".join(b["text"] for b in blocks if b["type"] == "text")}
    # Arguments that were not a JSON object go back as an empty one: some servers refuse a history they cannot parse.
    calls = [
        {"id": b["id"], "type": "function", "function": {
            "name": b["name"], "arguments": json.dumps(b["input"] if isinstance(b["input"], dict) else {}),
        }}
        for b in blocks if b["type"] == "tool_use"
    ]
    return message | ({"tool_calls": calls} if calls else {})


def _results(results: list[dict]) -> list[dict]:
    """The replies to a turn's tool calls. They hold text only and have no error flag, so an error says so in its text,
    and the pictures follow in a user message."""
    replies, pictures = [], []
    for result in results:
        parts = result["content"]
        if isinstance(parts, str):
            parts = [{"type": "text", "text": parts}]
        text = "\n\n".join(p["text"] for p in parts if p["type"] == "text")
        images = [p["source"] for p in parts if p["type"] == "image"]
        if result["is_error"] and not text.startswith(tutor.REFUSALS):
            text = f"error: {text}"
        if images:
            text = f"{text}\n\n(its pictures follow the tool results)".strip()
        replies.append({"role": "tool", "tool_call_id": result["tool_use_id"], "content": text})
        pictures += [
            {"type": "image_url", "image_url": {"url": f"data:{i['media_type']};base64,{i['data']}"}} for i in images
        ]
    if pictures:
        replies.append({"role": "user", "content": [{"type": "text", "text": "[the pictures of the tool results]"}, *pictures]})
    return replies


def _messages(phase: str, messages: list[dict]) -> list[dict]:
    sent = [{"role": "system", "content": system_prompt(phase)}]
    for message in messages:
        if message["role"] == "assistant":
            sent.append(_assistant(message["content"]))
        elif isinstance(message["content"], str):
            sent.append(message)
        else:
            sent += _results(message["content"])
    return sent


def _request(model: str, phase: str, tools: list[dict], messages: list[dict]) -> dict:
    # No token limit: models differ in the highest they accept, and refuse a request above it.
    request = {
        "model": model, "messages": _messages(phase, messages), "stream": True, "stream_options": {"include_usage": True},
    }
    return request | ({"tools": [_tool(t) for t in tools]} if tools else {})


async def _stream(
    model: str, phase: str, listed: list, messages: list[dict], usage: api.Usage, got: list
) -> AsyncIterator[dict]:
    """One request, its events as they stream; the reply goes into got."""
    if not _client:
        raise NoKey
    stream = await _client.chat.completions.create(**_request(model, phase, listed, messages))
    reply = Reply(model)
    async with stream:
        yield {"type": "chat.break"}
        try:
            async for chunk in stream:
                for event in reply.add(chunk):
                    yield event
            if not reply.finish:
                raise openai.APIConnectionError(message="the stream ended before the reply did", request=stream.response.request)
        except openai.APIError:
            # The usage comes last, so a reply cut off before it leaves none to record.
            if reply.usage.input_tokens or reply.usage.output_tokens:
                usage.add(reply)
            raise
    got.append(reply)


def _too_long(e: Exception) -> bool:
    return isinstance(e, openai.BadRequestError) and (e.code == "context_length_exceeded" or bool(TOO_LONG.search(e.message)))


def _log(e: openai.APIError) -> None:
    """The provider's own words, for the server log only; those about a refused key can quote part of it."""
    if isinstance(e, (openai.AuthenticationError, openai.PermissionDeniedError)):
        return
    key = os.environ.get("OPENAI_API_KEY")
    log.warning("model API: %s", (e.message.replace(key, "[key]") if key else e.message)[:500])


def _failure(e: Exception) -> str:
    """A status and an error code only: a provider's message can quote part of the key, or name paths of its server."""
    if isinstance(e, NoKey):
        return "the server has no OPENAI_API_KEY, so it cannot ask the model"
    _log(e)
    if isinstance(e, openai.APIConnectionError):
        return "the model API could not be reached, or its reply was cut off"
    code = f" ({e.code})" if re.fullmatch(r"[a-z_]{1,64}", e.code or "") else ""
    if isinstance(e, openai.APIStatusError):
        return f"the model API answered {e.status_code}{code}"
    return f"the model API failed during its reply{code}"


def _price(model: str, usage) -> None:
    """No price is known here, not even for a Claude model behind a gateway, which sets its own."""


OPENAI = api.Provider(
    _stream, (openai.APIError, NoKey), _failure, _too_long, _price, "the reply ran past the model's token limit",
)


def run_turn(prompt: str, **turn) -> AsyncIterator[dict]:
    return api.run_turn(prompt, **turn, provider=OPENAI)
