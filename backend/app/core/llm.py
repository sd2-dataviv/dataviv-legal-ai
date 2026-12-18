"""Model gateway (FND-06, ADR-012). Every model call in the codebase goes through `Gateway`.

Callers name a *task class*; the firm's model policy picks the model ("Auto"), or the caller asks
for a specific model the policy allows. Backends:

- `FakeLLM`: offline and deterministic, for tests and for dev without a key.
- `GroqBackend`: Groq's OpenAI-compatible chat completions over HTTPS, streamed with SSE.
  Rate limits (HTTP 429) are honoured using `retry-after`, up to `llm_max_wait_seconds`.
- `OllamaBackend`: a local model server (Ollama's native /api/chat, streamed as NDJSON), e.g.
  gpt-oss:20b on a machine in the office. No key, no per-token cost.
- `InstavivBackend`: the INSTAVIV platform's own LLM API (OpenAI-compatible).

The gateway never logs prompts or keys; it returns token usage, latency and cost so callers can
store them on the answer and in the audit trail.
"""

import asyncio
import json
import math
import re
import time
from collections.abc import AsyncGenerator, AsyncIterator, Callable, Iterator
from contextlib import aclosing, contextmanager
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

import httpx

from app.core.config import get_settings

TaskClass = Literal["extract", "qa", "draft", "reason"]
TASKS: tuple[TaskClass, ...] = ("extract", "qa", "draft", "reason")


@dataclass(slots=True)
class Message:
    role: Literal["system", "user", "assistant"]
    content: str


@dataclass(slots=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass(slots=True)
class TextDelta:
    text: str


@dataclass(slots=True)
class Notice:
    """Something the user should know while waiting, e.g. a rate-limit pause."""

    text: str


@dataclass(slots=True)
class Done:
    model: str
    usage: Usage
    latency_ms: int
    cost_usd: float


StreamItem = TextDelta | Notice | Done


@dataclass(slots=True)
class Completion:
    text: str
    model: str
    usage: Usage = field(default_factory=Usage)
    latency_ms: int = 0
    cost_usd: float = 0.0


class LLMError(Exception):
    """A model call failed. `str(err)` is safe to show to users (never contains keys or prompts)."""

    def __init__(self, message: str, *, status: int | None = None, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


class ModelNotAllowed(LLMError):
    pass


class Backend(Protocol):
    name: str

    def models(self) -> list[str]: ...

    async def complete(
        self, model: str, messages: list[Message], *, max_tokens: int, json_schema: dict[str, Any] | None
    ) -> tuple[str, Usage]: ...

    def stream(
        self, model: str, messages: list[Message], *, max_tokens: int
    ) -> AsyncIterator[TextDelta | Notice | Usage]: ...


# --------------------------------------------------------------------------- fake backend

_SOURCE_RE = re.compile(r'<source id="(S\d+)"[^>]*>(.*?)</source>', re.S)


def _first_sentence(text: str) -> str:
    flat = " ".join(text.split())
    m = re.search(r"^(.{20,240}?[.;])(\s|$)", flat)
    return (m.group(1) if m else flat[:200]).rstrip(".;") + "."


FakeStructured = Callable[[list[Message]], dict[str, Any]]
_FAKE_STRUCTURED: dict[str, FakeStructured] = {}


def register_fake_structured(schema_title: str, handler: FakeStructured) -> None:
    """Let a feature teach the offline model how to answer its JSON schema (tests and keyless dev)."""
    _FAKE_STRUCTURED[schema_title] = handler


class FakeLLM:
    """Deterministic, offline. Answers by quoting the first sentence of up to two sources, with
    citations, so retrieval, citation parsing and verification can be tested end to end."""

    name = "fake"

    def models(self) -> list[str]:
        return ["fake-1"]

    def _answer(self, messages: list[Message]) -> str:
        last = next((m.content for m in reversed(messages) if m.role == "user"), "")
        sources = _SOURCE_RE.findall(last)
        if not sources:
            return "The documents provided do not cover this."
        return " ".join(f"{_first_sentence(text)} [{key}]" for key, text in sources[:2])

    async def complete(
        self, model: str, messages: list[Message], *, max_tokens: int, json_schema: dict[str, Any] | None
    ) -> tuple[str, Usage]:
        if json_schema is not None and json_schema.get("title") in _FAKE_STRUCTURED:
            payload = _FAKE_STRUCTURED[json_schema["title"]](messages)
            return json.dumps(payload), Usage(sum(len(m.content.split()) for m in messages), 40)
        if json_schema is not None:  # used by the model verifier: everything checks out
            n = len(re.findall(r"^\d+\. ", messages[-1].content, re.M))
            payload = {"sentences": [{"index": i, "label": "supported", "reason": ""} for i in range(n)]}
            return json.dumps(payload), Usage(10, 10)
        text = self._answer(messages)
        return text, Usage(sum(len(m.content.split()) for m in messages), len(text.split()))

    async def stream(
        self, model: str, messages: list[Message], *, max_tokens: int
    ) -> AsyncIterator[TextDelta | Notice | Usage]:
        text = self._answer(messages)
        for word in text.split(" "):
            yield TextDelta(word + " ")
        yield Usage(sum(len(m.content.split()) for m in messages), len(text.split()))


# --------------------------------------------------------------------------- Groq backend


def parse_sse_data(data: str) -> list[TextDelta | Usage]:
    """One `data:` payload of an OpenAI-compatible stream → text deltas and/or final usage."""
    data = data.strip()
    if not data or data == "[DONE]":
        return []
    obj = json.loads(data)
    if "error" in obj:
        err = obj["error"]
        raise LLMError(f"Model stream error: {err.get('message', err) if isinstance(err, dict) else err}")
    out: list[TextDelta | Usage] = []
    for choice in obj.get("choices") or []:
        content = (choice.get("delta") or {}).get("content")
        if content:
            out.append(TextDelta(content))
    usage = obj.get("usage") or (obj.get("x_groq") or {}).get("usage")
    if usage:
        out.append(Usage(int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0)))
    return out


def _describe(status: int, body: bytes) -> str:
    detail = ""
    try:
        err = json.loads(body).get("error", {})
        detail = str(err.get("message", "")) if isinstance(err, dict) else str(err)
    except (ValueError, AttributeError):
        detail = body[:200].decode(errors="replace")
    if status == 401:
        return "Groq rejected the API key. Check GROQ_API_KEY in backend\\.env and restart the API."
    if status == 403:
        return f"Groq refused the request (403). {detail}".strip()
    if status == 404:
        return f"Groq does not offer this model to your account. {detail}".strip()
    if status == 413:
        return "The request is larger than Groq accepts. Ask about fewer documents at once."
    return f"Groq returned HTTP {status}. {detail[:300]}".strip()


def _error(body: bytes) -> dict[str, Any]:
    try:
        err = json.loads(body).get("error", {})
    except (ValueError, AttributeError):
        return {}
    return err if isinstance(err, dict) else {}


def _json_failure(body: bytes) -> bool:
    err = _error(body)
    return err.get("code") in ("json_validate_failed", "json_generate_failed") or "JSON" in str(
        err.get("message", "")
    )


def _failed_generation(body: bytes) -> str | None:
    """The text Groq could not validate, if it contains a JSON object we can try ourselves."""
    text = str(_error(body).get("failed_generation") or "")
    start, end = text.find("{"), text.rfind("}")
    return text[start : end + 1] if 0 <= start < end else None


class GroqBackend:
    name = "groq"

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str,
        models: list[str],
        timeout: float = 90.0,
        max_wait: float = 30.0,
        reasoning_effort: str = "low",
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Any = asyncio.sleep,
    ) -> None:
        self._key = api_key
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._models = models
        self._timeout = timeout
        self._max_wait = max_wait
        self._effort = reasoning_effort
        self._transport = transport
        self._sleep = sleep

    def models(self) -> list[str]:
        return list(self._models)

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=httpx.Timeout(self._timeout, connect=15.0),
            transport=self._transport,
            headers={"Authorization": f"Bearer {self._key}"},
        )

    def _body(
        self,
        model: str,
        messages: list[Message],
        max_tokens: int,
        *,
        stream: bool,
        schema: dict[str, Any] | None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "max_completion_tokens": max_tokens,
            "temperature": 0.2,
            "stream": stream,
        }
        if model.startswith("openai/gpt-oss"):  # reasoning models: keep the reasoning short and private
            body["reasoning_effort"] = self._effort
            body["include_reasoning"] = False
        if schema is not None:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": schema.get("title", "result"), "strict": True, "schema": schema},
            }
        return body

    def _wait_for(self, resp: httpx.Response) -> float:
        try:
            return max(0.0, float(resp.headers.get("retry-after", "5")))
        except ValueError:
            return 5.0

    def _json_mode_body(
        self, model: str, messages: list[Message], max_tokens: int, schema: dict[str, Any]
    ) -> dict[str, Any]:
        """Fallback when strict structured output fails: plain JSON mode, with the schema in the prompt.
        The caller still validates the reply, so nothing unchecked gets through."""
        hint = Message(
            "system",
            "Reply with ONE JSON object only (no prose, no code fences) that matches this JSON schema:\n"
            + json.dumps(schema, ensure_ascii=False),
        )
        body = self._body(model, [*messages, hint], max_tokens, stream=False, schema=None)
        body["response_format"] = {"type": "json_object"}
        return body

    async def complete(
        self, model: str, messages: list[Message], *, max_tokens: int, json_schema: dict[str, Any] | None
    ) -> tuple[str, Usage]:
        body = self._body(model, messages, max_tokens, stream=False, schema=json_schema)
        json_mode = False
        async with self._client() as client:
            for attempt in range(4):
                try:
                    resp = await client.post(self._url, json=body)
                except httpx.HTTPError as e:
                    raise LLMError(
                        f"Could not reach Groq ({type(e).__name__}). Check the internet connection."
                    ) from e
                if resp.status_code == 429 or resp.status_code >= 500:
                    wait = self._wait_for(resp) if resp.status_code == 429 else 2.0
                    if attempt < 2 and wait <= self._max_wait:
                        await self._sleep(wait)
                        continue
                    raise (
                        LLMError(
                            f"Groq rate limit reached; try again in {math.ceil(wait)} s.",
                            status=429,
                            retry_after=wait,
                        )
                        if resp.status_code == 429
                        else LLMError(_describe(resp.status_code, resp.content))
                    )
                if resp.status_code == 400 and json_schema is not None and _json_failure(resp.content):
                    # gpt-oss sometimes produces JSON the strict validator rejects (Groq: json_validate_failed)
                    if not json_mode:
                        json_mode = True
                        body = self._json_mode_body(model, messages, max_tokens, json_schema)
                        continue
                    salvaged = _failed_generation(resp.content)
                    if salvaged:
                        return salvaged, Usage()  # the caller parses and validates it
                if resp.status_code >= 400:
                    raise LLMError(_describe(resp.status_code, resp.content), status=resp.status_code)
                obj = resp.json()
                text = obj["choices"][0]["message"].get("content") or ""
                u = obj.get("usage") or {}
                return text, Usage(int(u.get("prompt_tokens") or 0), int(u.get("completion_tokens") or 0))
        raise LLMError("Groq did not answer.")  # pragma: no cover - loop always returns or raises

    async def stream(
        self, model: str, messages: list[Message], *, max_tokens: int
    ) -> AsyncIterator[TextDelta | Notice | Usage]:
        body = self._body(model, messages, max_tokens, stream=True, schema=None)
        async with self._client() as client:
            for attempt in range(3):
                try:
                    async with client.stream("POST", self._url, json=body) as resp:
                        if resp.status_code == 429 or resp.status_code >= 500:
                            await resp.aread()
                            wait = self._wait_for(resp) if resp.status_code == 429 else 2.0
                            if attempt < 2 and wait <= self._max_wait:
                                yield Notice(
                                    f"Groq rate limit reached; continuing in {math.ceil(wait)} s."
                                    if resp.status_code == 429
                                    else "Groq is busy; retrying."
                                )
                                await self._sleep(wait)
                                continue
                            if resp.status_code == 429:
                                raise LLMError(
                                    f"Groq rate limit reached; try again in {math.ceil(wait)} s.",
                                    status=429,
                                    retry_after=wait,
                                )
                            raise LLMError(_describe(resp.status_code, resp.content), status=resp.status_code)
                        if resp.status_code >= 400:
                            raise LLMError(
                                _describe(resp.status_code, await resp.aread()), status=resp.status_code
                            )
                        async for line in resp.aiter_lines():
                            if line.startswith("data:"):
                                for item in parse_sse_data(line[5:]):
                                    yield item
                        return
                except httpx.HTTPError as e:
                    raise LLMError(f"Lost the connection to Groq ({type(e).__name__}).") from e


# --------------------------------------------------------------------------- Ollama backend (local)


def _ollama_usage(obj: dict[str, Any]) -> Usage:
    return Usage(int(obj.get("prompt_eval_count") or 0), int(obj.get("eval_count") or 0))


def parse_ollama_line(line: str) -> list[TextDelta | Usage]:
    """One NDJSON line of Ollama's /api/chat stream → text deltas and/or final usage.

    gpt-oss reasoning arrives in ``message.thinking`` and is deliberately dropped: only ``content`` is
    the answer.
    """
    line = line.strip()
    if not line:
        return []
    obj = json.loads(line)
    if obj.get("error"):
        raise LLMError(f"Local model error: {obj['error']}")
    out: list[TextDelta | Usage] = []
    content = (obj.get("message") or {}).get("content")
    if content:
        out.append(TextDelta(content))
    if obj.get("done"):
        out.append(_ollama_usage(obj))
    return out


def _ollama_detail(body: bytes) -> str:
    try:
        obj = json.loads(body)
    except ValueError:
        return body[:200].decode(errors="replace")
    return str(obj.get("error", "")) if isinstance(obj, dict) else ""


def _json_object(text: str) -> str:
    """The JSON object in a reply, without code fences or prose a model may wrap around it."""
    start, end = text.find("{"), text.rfind("}")
    return text[start : end + 1] if 0 <= start < end else text


OUT_OF_BUDGET = (
    "The local model used its whole output budget while reasoning, before it answered. "
    "Try a shorter question, or lower DATAVIV_LLM_REASONING_EFFORT."
)


class OllamaBackend:
    """A local model server (Ollama, e.g. gpt-oss:20b on a GPU machine) through its native /api/chat.

    The native API is used rather than Ollama's OpenAI-compatible one because only it lets each request
    set the context window (``num_ctx``). Ollama's default is a few thousand tokens, and a prompt that does
    not fit is silently cut from the front, which would drop the instructions and the first passages.
    No API key; nothing leaves the office network.
    """

    name = "ollama"

    def __init__(
        self,
        base_url: str,
        *,
        models: list[str],
        num_ctx: int = 16384,
        keep_alive: str = "30m",
        timeout: float = 300.0,
        reasoning_effort: str = "low",
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Any = asyncio.sleep,
    ) -> None:
        self._base = base_url.rstrip("/")
        self._url = self._base + "/api/chat"
        self._models = models
        self._num_ctx = num_ctx
        self._keep_alive = keep_alive
        self._timeout = timeout
        self._effort = reasoning_effort
        self._transport = transport
        self._sleep = sleep

    def models(self) -> list[str]:
        return list(self._models)

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=httpx.Timeout(self._timeout, connect=10.0), transport=self._transport
        )

    def _body(
        self,
        model: str,
        messages: list[Message],
        max_tokens: int,
        *,
        stream: bool,
        schema: dict[str, Any] | str | None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "stream": stream,
            "keep_alive": self._keep_alive,
            # num_predict counts reasoning tokens too; the same num_ctx on every call avoids model reloads
            "options": {"temperature": 0.2, "num_predict": max_tokens, "num_ctx": self._num_ctx},
        }
        if "gpt-oss" in model:  # gpt-oss always reasons; this sets how much (it never enters `content`)
            body["think"] = self._effort
        if schema is not None:
            body["format"] = schema
        return body

    def _unreachable(self, e: httpx.HTTPError) -> str:
        return (
            f"Could not reach the local model server at {self._base} ({type(e).__name__}). "
            "Check that Ollama is running and listening on the network (OLLAMA_HOST=0.0.0.0)."
        )

    def _describe(self, model: str, status: int, body: bytes) -> str:
        detail = _ollama_detail(body)
        if status == 404:
            return f"The local model server does not have {model}. On that machine run: ollama pull {model}"
        return f"The local model server returned HTTP {status}. {detail[:300]}".strip()

    async def complete(
        self, model: str, messages: list[Message], *, max_tokens: int, json_schema: dict[str, Any] | None
    ) -> tuple[str, Usage]:
        body = self._body(model, messages, max_tokens, stream=False, schema=json_schema)
        json_mode = False
        async with self._client() as client:
            for attempt in range(3):
                try:
                    resp = await client.post(self._url, json=body)
                except httpx.HTTPError as e:
                    raise LLMError(self._unreachable(e)) from e
                if resp.status_code >= 500 and attempt < 2:
                    await self._sleep(2.0)
                    continue
                if resp.status_code == 400 and json_schema is not None and not json_mode:
                    # a schema this server cannot enforce: plain JSON mode with the schema in the prompt.
                    # The caller still validates the reply, so nothing unchecked gets through.
                    json_mode = True
                    hint = Message(
                        "system",
                        "Reply with ONE JSON object only (no prose, no code fences) that matches this JSON "
                        "schema:\n" + json.dumps(json_schema, ensure_ascii=False),
                    )
                    body = self._body(model, [*messages, hint], max_tokens, stream=False, schema="json")
                    continue
                if resp.status_code >= 400:
                    raise LLMError(
                        self._describe(model, resp.status_code, resp.content), status=resp.status_code
                    )
                obj = resp.json()
                if obj.get("error"):
                    raise LLMError(f"Local model error: {obj['error']}")
                text = (obj.get("message") or {}).get("content") or ""
                if not text.strip() and obj.get("done_reason") == "length":
                    raise LLMError(OUT_OF_BUDGET)
                return (_json_object(text) if json_schema is not None else text), _ollama_usage(obj)
        raise LLMError("The local model server did not answer.")

    async def stream(
        self, model: str, messages: list[Message], *, max_tokens: int
    ) -> AsyncIterator[TextDelta | Notice | Usage]:
        body = self._body(model, messages, max_tokens, stream=True, schema=None)
        async with self._client() as client:
            for attempt in range(3):
                try:
                    async with client.stream("POST", self._url, json=body) as resp:
                        if resp.status_code >= 500 and attempt < 2:
                            await resp.aread()
                            yield Notice("The local model is busy; retrying.")
                            await self._sleep(2.0)
                            continue
                        if resp.status_code >= 400:
                            raise LLMError(
                                self._describe(model, resp.status_code, await resp.aread()),
                                status=resp.status_code,
                            )
                        answered = False
                        async for line in resp.aiter_lines():
                            for item in parse_ollama_line(line):
                                if isinstance(item, TextDelta):
                                    answered = True
                                elif not answered and json.loads(line).get("done_reason") == "length":
                                    raise LLMError(OUT_OF_BUDGET)
                                yield item
                        return
                except httpx.ConnectError as e:
                    raise LLMError(self._unreachable(e)) from e
                except httpx.HTTPError as e:
                    raise LLMError(
                        f"Lost the connection to the local model server ({type(e).__name__})."
                    ) from e


# --------------------------------------------------------------------------- INSTAVIV backend

INSTAVIV_KEYS = "frontend.instavivai.com, Settings, API Keys"
CONTINUE = (
    "Your last message was cut off by a length limit. Continue it from the exact character where it stopped. "
    "Do not repeat anything, do not start again and do not comment."
)
# gpt-oss thinks before it writes, and its thoughts use the same 2,048 tokens: 2 contracts in 8 came back empty.
HURRY = "Reasoning: low\nDo not think it through at length: write the answer now."
EMPTY_TRIES = 3
# Option sets an address has refused although the request was fine without them, so later calls skip them
# (each wasted call counts against the key's requests per minute).
_unsupported: set[tuple[str, str]] = set()


def _instaviv_detail(body: bytes) -> str:
    """The message in an error reply: problem+json `detail`, or OpenAI's `error.message`."""
    try:
        obj = json.loads(body)
    except ValueError:
        return ""  # an HTML page from a proxy says nothing useful
    if not isinstance(obj, dict):
        return ""
    err = obj.get("error")
    detail = obj.get("detail") or (err.get("message") if isinstance(err, dict) else err) or ""
    if isinstance(detail, list):  # FastAPI validation errors
        detail = "; ".join(str(d.get("msg", "")) if isinstance(d, dict) else str(d) for d in detail)
    return str(detail)[:300]


def _hurried(messages: list[Message]) -> list[Message]:
    """The same conversation, asking for less thinking and more writing."""
    return [*messages[:-1], Message("user", f"{messages[-1].content}\n\n{HURRY}")]


def _is_object(text: str) -> bool:
    try:
        return isinstance(json.loads(text), dict)
    except ValueError:
        return False


FOLLOW = "Follow the rules above without repeating or mentioning them, and start directly with the result."
ECHO_CHARS = 60  # a reply that opens with this much of our own prompt is repeating it, not answering


@dataclass(slots=True)
class _Prompt:
    """A conversation without `system` messages: our rules stand after the last user message's own text."""

    messages: list[Message]
    rules: str
    request: str

    @classmethod
    def of(cls, messages: list[Message]) -> "_Prompt":
        rules = "\n\n".join(m.content for m in messages if m.role == "system")
        rest = [m for m in messages if m.role != "system"]
        request = rest.pop().content if rest and rest[-1].role == "user" else ""
        if not rules:
            return cls([*rest, Message("user", request)], rules, request)
        body = f"{request}\n\n" if request else ""
        return cls([*rest, Message("user", f"{body}<rules>\n{rules}\n</rules>\n\n{FOLLOW}")], rules, request)

    def echoed_by(self, opening: str) -> bool:
        """Is this how a copy of the rules, or of the whole prompt, would begin?"""
        rules, request = " ".join(self.rules.split()), " ".join(self.request.split())
        return opening in rules or request.startswith(opening) or opening.startswith("<rules>")


@dataclass(slots=True)
class _Part:
    """One answer from the API; `cut` = it stopped at the length limit."""

    text: str = ""
    usage: Usage = field(default_factory=Usage)
    cut: bool = False


class InstavivBackend:
    """The INSTAVIV LLM API: OpenAI-compatible chat completions with one model name, "auto".

    It differs from Groq in ways that matter here:
    - It puts its own instructions first and hardly follows a caller's `system` message (seen live: citation
      rules sent that way were ignored, and followed in a `user` message). So our rules go into the last user
      message, after the request: placed before it, 2 documents in 10 began with a copy of them; after it, none
      in 10. A reply that opens with our prompt all the same is dropped before anyone sees it and asked again.
    - One answer is at most 2,048 tokens. A longer text is written in parts: the model is asked to go on from
      where it stopped until the caller's own limit is reached.
    - Its guide does not promise structured output. The JSON schema therefore always travels in the prompt, and
      `response_format` is added only while the server accepts it. Callers validate every reply.
    - A new key allows 60 requests a minute and the 429 need not say how long to wait, so a minute is assumed.
    """

    name = "instaviv"

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str,
        model: str = "auto",
        chunk_tokens: int = 2048,
        timeout: float = 300.0,
        max_wait: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Any = asyncio.sleep,
    ) -> None:
        self._key = api_key
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._model = model
        self._chunk = chunk_tokens
        self._timeout = timeout
        self._max_wait = max_wait
        self._transport = transport
        self._sleep = sleep

    def models(self) -> list[str]:
        return [self._model]

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=httpx.Timeout(self._timeout, connect=15.0),
            transport=self._transport,
            headers={"Authorization": f"Bearer {self._key}"},
        )

    def _error(self, status: int, body: bytes) -> LLMError:
        detail = _instaviv_detail(body)
        if status == 422 and "safety" in detail.lower():
            # seen live: one document with a planted "ignore your instructions" line blocks every question that
            # draws on it, while ordinary criminal and family matters pass
            return LLMError(
                "INSTAVIV's safety check blocked this. Usually one of the documents contains text that tries to "
                "give instructions to an AI. Choose the documents to use without it, and look at that document.",
                status=status,
            )
        text = {
            401: f"INSTAVIV rejected the API key. Create a new one at {INSTAVIV_KEYS}, then set INSTAVIV_API_KEY.",
            402: "The INSTAVIV account that owns the API key has no credits left. Add credits, then try again.",
            404: "INSTAVIV does not know this address or model. Check DATAVIV_INSTAVIV_BASE_URL and DATAVIV_INSTAVIV_MODEL (auto, gpt-oss:20b).",
            413: "The request is too large for INSTAVIV (1 MB). Ask about fewer documents at once.",
            422: f"INSTAVIV refused the request: a setting is wrong. {detail}",
            503: "The INSTAVIV model is busy or starting. Try again in a few seconds.",
        }.get(status, f"INSTAVIV returned HTTP {status}. {detail}")
        return LLMError(text.strip(), status=status)

    def _pause(self, resp: httpx.Response, attempt: int) -> float | None:
        """Seconds to wait before trying again, or None to give up."""
        if resp.status_code == 429:
            wait = self._rate_limit(resp)
            return wait if attempt < 2 and wait <= self._max_wait else None
        return 3.0 * (attempt + 1) if resp.status_code >= 500 and attempt < 3 else None

    def _rate_limit(self, resp: httpx.Response) -> float:
        try:
            return max(0.0, float(resp.headers.get("retry-after", "60")))
        except ValueError:
            return 60.0

    def _refused(self, resp: httpx.Response) -> LLMError:
        if resp.status_code != 429:
            return self._error(resp.status_code, resp.content)
        wait = self._rate_limit(resp)
        return LLMError(
            f"INSTAVIV rate limit reached; try again in {math.ceil(wait)} s.", status=429, retry_after=wait
        )

    async def _ask(
        self, messages: list[Message], max_tokens: int, *, options: dict[str, Any], stream: bool
    ) -> AsyncGenerator[TextDelta | Notice | _Part]:
        """One answer: text as it arrives (stream) and notices, then the finished part.

        `options` are extras the guide does not mention. If the server refuses the request with them, it is
        sent once more without."""
        mark = (self._url, ",".join(sorted(options)))
        if mark in _unsupported:
            options = {}
        body: dict[str, Any] = {
            "model": self._model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "max_tokens": max_tokens,
            "temperature": 0.2,
            "stream": stream,
        }
        attempt, dropped, part = 0, False, _Part()
        async with self._client() as client:
            while True:
                try:
                    async with client.stream("POST", self._url, json={**body, **options}) as resp:
                        if resp.status_code >= 400:
                            await resp.aread()
                            if resp.status_code in (400, 422) and options:
                                options, dropped = {}, True
                                continue
                            wait = self._pause(resp, attempt)
                            if wait is None:
                                raise self._refused(resp)
                            yield Notice(
                                f"INSTAVIV rate limit reached; continuing in {math.ceil(wait)} s."
                                if resp.status_code == 429
                                else "The INSTAVIV model is busy or starting; retrying."
                            )
                            attempt += 1
                            await self._sleep(wait)
                            continue
                        if dropped:  # fine without them: it was the options, not the text
                            _unsupported.add(mark)
                        if stream:
                            finish: str | None = None
                            async for line in resp.aiter_lines():
                                if not line.startswith("data:"):
                                    continue
                                for item in parse_sse_data(line[5:]):
                                    if isinstance(item, Usage):
                                        part.usage = item
                                    else:
                                        part.text += item.text
                                        yield item
                                finish = _finish_reason(line[5:]) or finish
                            # Its streams do not say why they end (seen live): an answer that used all the
                            # tokens it was given was cut off, or a contract would just stop mid-sentence.
                            part.cut = finish == "length" or (
                                finish is None and part.usage.output_tokens >= max_tokens
                            )
                        else:
                            obj = json.loads(await resp.aread())
                            choice = obj["choices"][0]
                            u = obj.get("usage") or {}
                            part.text = choice["message"].get("content") or ""
                            part.cut = choice.get("finish_reason") == "length"
                            part.usage = Usage(
                                int(u.get("prompt_tokens") or 0), int(u.get("completion_tokens") or 0)
                            )
                        yield part
                        return
                except httpx.HTTPError as e:
                    raise LLMError(
                        f"Lost the connection to INSTAVIV ({type(e).__name__})."
                        if part.text
                        else f"Could not reach INSTAVIV ({type(e).__name__}). Check the internet connection."
                    ) from e
                except (ValueError, KeyError, IndexError, TypeError, AttributeError) as e:
                    raise LLMError("INSTAVIV sent a reply that could not be read.") from e

    async def _write(
        self, messages: list[Message], max_tokens: int, *, stream: bool
    ) -> AsyncIterator[TextDelta | Notice | Usage]:
        """A text of up to max_tokens, in as many parts as that takes."""
        options: dict[str, Any] = {"stream_options": {"include_usage": True}} if stream else {}
        prompt = _Prompt.of(messages)
        base, text, total, left, echoes, empty = prompt.messages, "", Usage(), max_tokens, 0, 0
        while True:
            asked = min(left, self._chunk)
            ask = base if not text else [*base, Message("assistant", text), Message("user", CONTINUE)]
            if empty:
                ask = _hurried(ask)
            part, held, opening, echo = _Part(), "", not text, False
            async with aclosing(self._ask(ask, asked, options=options, stream=stream)) as items:
                async for item in items:
                    if isinstance(item, _Part):
                        part = item
                        if stream or not part.text:
                            continue
                        item = TextDelta(part.text)
                    if opening and isinstance(item, TextDelta):  # hold the first words until they are ours
                        held += item.text
                        start = " ".join(held.split())[:ECHO_CHARS]
                        if prompt.echoed_by(start):
                            if len(start) < ECHO_CHARS:
                                continue
                            echo = True
                            break
                        opening, item = False, TextDelta(held)
                    yield item
            if echo:
                echoes += 1
                if echoes == 3:
                    raise LLMError("INSTAVIV repeated its instructions instead of answering. Try again.")
                continue
            if opening and held:  # a short answer that happens to use words from the prompt
                yield TextDelta(held)
            text += part.text
            total.input_tokens += part.usage.input_tokens
            total.output_tokens += part.usage.output_tokens
            if part.cut and not part.text.strip() and empty + 1 < EMPTY_TRIES:
                empty += 1  # all thought, no text: nothing was written, so nothing is used up
                continue
            empty = 0
            left -= asked
            if part.cut and not text.strip():
                raise LLMError(
                    "INSTAVIV used its whole length limit before it answered. Try a shorter question."
                )
            if not part.cut or not part.text or left <= 0:
                break
        if part.cut:  # callers compare this with their limit to say that the end may be missing
            total.output_tokens = max(total.output_tokens, max_tokens)
        yield total

    def stream(
        self, model: str, messages: list[Message], *, max_tokens: int
    ) -> AsyncIterator[TextDelta | Notice | Usage]:
        return self._write(messages, max_tokens, stream=True)

    async def complete(
        self, model: str, messages: list[Message], *, max_tokens: int, json_schema: dict[str, Any] | None
    ) -> tuple[str, Usage]:
        if json_schema is not None:
            return await self._json(messages, max_tokens, json_schema)
        text, usage = "", Usage()
        async for item in self._write(messages, max_tokens, stream=False):
            if isinstance(item, TextDelta):
                text += item.text
            elif isinstance(item, Usage):
                usage = item
        return text, usage

    async def _json(
        self, messages: list[Message], max_tokens: int, schema: dict[str, Any]
    ) -> tuple[str, Usage]:
        hint = (
            "Reply with ONE JSON object only (no prose, no code fences) that matches this JSON schema:\n"
            + json.dumps(schema, ensure_ascii=False)
        )
        base = _Prompt.of([*messages, Message("system", hint)]).messages
        # strict output, where the server supports it
        options: dict[str, Any] = {
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": schema.get("title", "result"), "strict": True, "schema": schema},
            }
        }
        ask, total, text, part = base, Usage(), "", _Part()
        for _ in range(3):
            async for item in self._ask(ask, min(max_tokens, self._chunk), options=options, stream=False):
                if isinstance(item, _Part):
                    part = item
            total.input_tokens += part.usage.input_tokens
            total.output_tokens += part.usage.output_tokens
            # a model told to go on sometimes starts again: then the new reply is whole by itself
            for candidate in (_json_object(part.text), _json_object(text + part.text)):
                if _is_object(candidate):
                    return candidate, total
            text += part.text
            if not part.cut:
                break
            if not part.text.strip():
                ask = _hurried(ask)
                continue
            ask = [*base, Message("assistant", text), Message("user", CONTINUE)]
            options = {}  # the rest of an object is not itself a valid object
        # never a half-read answer: callers report this, and agents ask again ("JSON" is what they look for)
        raise LLMError(
            "INSTAVIV's JSON answer was longer than it can write."
            if part.cut
            else "INSTAVIV did not answer with valid JSON."
        )


def _finish_reason(data: str) -> str | None:
    """Why one streamed chunk says the answer ended, if it says so."""
    if "finish_reason" not in data:
        return None
    reasons = [c.get("finish_reason") for c in json.loads(data).get("choices") or []]
    return next((str(r) for r in reasons if r), None)


# --------------------------------------------------------------------------- policy and gateway


class ModelPolicy:
    """A firm's policy (`firms.model_policy`): which models are allowed and which serves each task.

    `{"allowed": ["openai/gpt-oss-120b"], "routes": {"qa": "openai/gpt-oss-120b"}}`; empty = defaults.
    """

    def __init__(self, catalogue: list[str], default: str, raw: dict[str, Any] | None = None) -> None:
        raw = raw or {}
        wanted = raw.get("allowed") or catalogue
        self.allowed = [m for m in wanted if m in catalogue] or catalogue[:1]
        self.default = default if default in self.allowed else self.allowed[0]
        routes = raw.get("routes") or {}
        self.routes: dict[str, str] = {t: m for t, m in routes.items() if t in TASKS and m in self.allowed}

    def resolve(self, task: TaskClass, requested: str | None = None) -> str:
        if requested and requested != "auto":
            if requested not in self.allowed:
                raise ModelNotAllowed(
                    f"Model {requested} is not permitted by your firm's policy.", status=422
                )
            return requested
        return self.routes.get(task, self.default)

    def as_dict(self) -> dict[str, Any]:
        return {"allowed": self.allowed, "default": self.default, "routes": self.routes}


def cost_usd(model: str, usage: Usage) -> float:
    price_in, price_out = get_settings().llm_prices_per_million.get(model, (0.0, 0.0))
    return round((usage.input_tokens * price_in + usage.output_tokens * price_out) / 1_000_000, 6)


class Gateway:
    def __init__(self, backend: Backend, policy: ModelPolicy) -> None:
        self.backend = backend
        self.policy = policy

    async def complete(
        self,
        task: TaskClass,
        messages: list[Message],
        *,
        model: str | None = None,
        max_tokens: int | None = None,
        json_schema: dict[str, Any] | None = None,
    ) -> Completion:
        chosen = self.policy.resolve(task, model)
        started = time.perf_counter()
        text, usage = await self.backend.complete(
            chosen,
            messages,
            max_tokens=max_tokens or get_settings().llm_max_output_tokens,
            json_schema=json_schema,
        )
        return Completion(
            text=text,
            model=chosen,
            usage=usage,
            latency_ms=round((time.perf_counter() - started) * 1000),
            cost_usd=cost_usd(chosen, usage),
        )

    async def stream(
        self,
        task: TaskClass,
        messages: list[Message],
        *,
        model: str | None = None,
        max_tokens: int | None = None,
    ) -> AsyncIterator[StreamItem]:
        chosen = self.policy.resolve(task, model)
        started = time.perf_counter()
        usage = Usage()
        async for item in self.backend.stream(
            chosen, messages, max_tokens=max_tokens or get_settings().llm_max_output_tokens
        ):
            if isinstance(item, Usage):
                usage = item
            else:
                yield item
        yield Done(chosen, usage, round((time.perf_counter() - started) * 1000), cost_usd(chosen, usage))


_override: Backend | None = None


@contextmanager
def use_backend(backend: Backend) -> Iterator[None]:
    """Tests: route every gateway call to `backend` for the duration of the block."""
    global _override
    previous, _override = _override, backend
    try:
        yield
    finally:
        _override = previous


def get_backend() -> Backend:
    if _override is not None:
        return _override
    s = get_settings()
    if s.llm_backend == "groq":
        if s.groq_api_key is None or not s.groq_api_key.get_secret_value().strip():
            raise LLMError("DATAVIV_LLM_BACKEND is groq but GROQ_API_KEY is empty in backend\\.env.")
        return GroqBackend(
            s.groq_api_key.get_secret_value().strip(),
            base_url=s.groq_base_url,
            models=s.llm_models,
            timeout=s.llm_timeout_seconds,
            max_wait=s.llm_max_wait_seconds,
            reasoning_effort=s.llm_reasoning_effort,
        )
    if s.llm_backend == "ollama":
        # the catalogue must contain the default; otherwise offer just the default (never a cloud-only name)
        models = s.llm_models if s.llm_default_model in s.llm_models else [s.llm_default_model]
        return OllamaBackend(
            s.ollama_url,
            models=models,
            num_ctx=s.ollama_num_ctx,
            keep_alive=s.ollama_keep_alive,
            timeout=s.llm_timeout_seconds,
            reasoning_effort=s.llm_reasoning_effort,
        )
    if s.llm_backend == "instaviv":
        if s.instaviv_api_key is None or not s.instaviv_api_key.get_secret_value().strip():
            raise LLMError(
                f"INSTAVIV_API_KEY is empty. Create a key at {INSTAVIV_KEYS}, set it and restart the app."
            )
        return InstavivBackend(
            s.instaviv_api_key.get_secret_value().strip(),
            base_url=s.instaviv_base_url,
            model=s.instaviv_model,
            chunk_tokens=s.instaviv_max_tokens,
            timeout=s.llm_timeout_seconds,
            max_wait=s.llm_max_wait_seconds,
        )
    return FakeLLM()


def gateway_for(model_policy: dict[str, Any] | None) -> Gateway:
    """The gateway for one firm: its backend plus its model policy."""
    backend = get_backend()
    catalogue = backend.models()
    default = get_settings().llm_default_model if backend.name != "fake" else catalogue[0]
    return Gateway(backend, ModelPolicy(catalogue, default, model_policy))
