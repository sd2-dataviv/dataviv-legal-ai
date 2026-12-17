"""FND-06: model gateway, INSTAVIV backend (OpenAI-compatible, model "auto"). Offline: the API is a stand-in that
follows its user guide: 2,048 tokens an answer, problem+json errors, 60 requests a minute."""

import json
from collections.abc import Callable, Iterator
from typing import Any

import httpx
import pytest
from httpx import AsyncClient
from pydantic import SecretStr

from app.core import llm
from app.core.config import get_settings
from app.core.llm import InstavivBackend, LLMError, Message, Notice, TextDelta, Usage, gateway_for
from tests.conftest import World

URL = "https://llm.instaviv.test/v1"
ASK = [Message("system", "You are careful."), Message("user", "q")]
SCHEMA = {
    "title": "check",
    "type": "object",
    "additionalProperties": False,
    "required": ["ok"],
    "properties": {"ok": {"type": "boolean"}},
}


@pytest.fixture(autouse=True)
def _forget_refused_options() -> Iterator[None]:
    llm._unsupported.clear()
    yield
    llm._unsupported.clear()


def backend(handler: Callable[[httpx.Request], httpx.Response], sleeps: list[float] | None = None) -> Any:
    async def fake_sleep(s: float) -> None:
        (sleeps if sleeps is not None else []).append(s)

    return InstavivBackend(
        "key-for-tests", base_url=URL, transport=httpx.MockTransport(handler), sleep=fake_sleep
    )


def reply(text: str, finish: str = "stop", used: tuple[int, int] = (10, 5)) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": finish}],
            "usage": {"prompt_tokens": used[0], "completion_tokens": used[1]},
        },
    )


def sse(*words: str, finish: str | None = "stop", used: tuple[int, int] = (10, 5)) -> httpx.Response:
    chunks: list[dict[str, Any]] = [{"choices": [{"delta": {"content": w}}]} for w in words]
    if finish:
        chunks.append({"choices": [{"delta": {}, "finish_reason": finish}]})
    chunks.append({"choices": [], "usage": {"prompt_tokens": used[0], "completion_tokens": used[1]}})
    body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
    return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})


def problem(status: int, detail: str = "", **headers: str) -> httpx.Response:
    return httpx.Response(
        status, json={"type": "about:blank", "status": status, "detail": detail}, headers=headers
    )


async def test_stream_follows_the_guide() -> None:
    seen: dict[str, Any] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen.update(url=str(req.url), auth=req.headers["authorization"], body=json.loads(req.content))
        return sse("On ", "bail. [S1]")

    items = [i async for i in backend(handler).stream("auto", ASK, max_tokens=500)]
    assert items == [TextDelta("On "), TextDelta("bail. [S1]"), Usage(10, 5)]
    assert seen["url"] == f"{URL}/chat/completions" and seen["auth"] == "Bearer key-for-tests"
    # our instructions go in the user message: the API hardly follows a caller's system message
    [sent] = seen["body"]["messages"]
    assert sent["role"] == "user" and sent["content"].startswith("q\n\n<rules>\nYou are careful.\n</rules>")
    assert (seen["body"]["model"], seen["body"]["max_tokens"], seen["body"]["stream"]) == ("auto", 500, True)


async def test_a_long_document_is_written_in_parts_and_joined() -> None:
    bodies: list[dict[str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(req.content))
        n = len(bodies)
        return sse(f"part{n} ", finish="length" if n < 3 else "stop", used=(100, 2048 if n < 3 else 300))

    items = [i async for i in backend(handler).stream("auto", ASK, max_tokens=6000)]
    assert "".join(i.text for i in items if isinstance(i, TextDelta)) == "part1 part2 part3 "
    assert [b["max_tokens"] for b in bodies] == [2048, 2048, 1904]  # never more than the API allows
    assert bodies[2]["messages"][-2] == {"role": "assistant", "content": "part1 part2 "}
    assert "Continue" in bodies[2]["messages"][-1]["content"]
    assert items[-1] == Usage(300, 4396)


async def test_a_stream_that_does_not_say_why_it_ended_is_judged_by_its_length() -> None:
    """The real API streams no finish_reason: a 24-clause contract once stopped at clause 14 without a word."""
    parts = iter(
        [sse("clauses 1-14 ", finish=None, used=(600, 2048)), sse("15-24", finish=None, used=(2700, 900))]
    )
    items = [i async for i in backend(lambda _: next(parts)).stream("auto", ASK, max_tokens=6000)]
    assert [i.text for i in items if isinstance(i, TextDelta)] == ["clauses 1-14 ", "15-24"]
    assert items[-1] == Usage(3300, 2948)


async def test_our_instructions_never_end_up_in_the_document() -> None:
    """Seen live: a contract that began with a copy of the drafting rules."""
    rules = (
        "You are Dataviv Drafting Studio. Rules: 1. Use the facts the lawyer gives and never invent names."
    )
    ask = [Message("system", rules), Message("user", "Draft a lease for Asha Traders in Pune." * 3)]
    for copied in (rules, ask[1].content, f"<rules>\n{rules}\n</rules>"):
        replies = iter([sse(*(w + "  " for w in copied.split())), sse("LEASE ", "DEED")])
        items = [i async for i in backend(lambda _, r=replies: next(r)).stream("auto", ask, max_tokens=900)]
        assert [i.text for i in items if isinstance(i, TextDelta)] == ["LEASE ", "DEED"]
    text, _ = await backend(lambda _, r=iter([reply(rules), reply("LEASE DEED")]): next(r)).complete(
        "auto", ask, max_tokens=900, json_schema=None
    )
    assert text == "LEASE DEED"
    with pytest.raises(LLMError, match="repeated its instructions"):
        _ = [i async for i in backend(lambda _: sse(rules)).stream("auto", ask, max_tokens=900)]
    # a short answer may well use words from the prompt
    items = [i async for i in backend(lambda _: sse("Asha", " Traders")).stream("auto", ask, max_tokens=9)]
    assert "".join(i.text for i in items if isinstance(i, TextDelta)) == "Asha Traders"
    short = [Message("user", "Yes or no: is it signed?")]
    items = [i async for i in backend(lambda _: sse("Yes")).stream("auto", short, max_tokens=9)]
    assert items[0] == TextDelta("Yes")


async def test_a_text_still_unfinished_at_the_limit_says_so() -> None:
    """The studio warns that the end may be missing when the output reaches its limit."""
    r = [i async for i in backend(lambda _: sse("x", finish="length")).stream("auto", ASK, max_tokens=3000)]
    assert r[-1].output_tokens >= 3000
    with pytest.raises(LLMError, match="before it answered"):
        _ = [i async for i in backend(lambda _: sse(finish="length")).stream("auto", ASK, max_tokens=3000)]


async def test_an_answer_lost_in_thought_is_asked_again() -> None:
    """Seen live with gpt-oss:20b: 2,048 tokens of hidden reasoning and not one word of the contract."""
    bodies: list[dict[str, Any]] = []
    lost = sse(finish=None, used=(600, 2048))

    def play(*replies: httpx.Response) -> Callable[[httpx.Request], httpx.Response]:
        left = iter(replies)

        def handler(req: httpx.Request) -> httpx.Response:
            bodies.append(json.loads(req.content))
            return next(left)

        return handler

    half = sse("clauses 1-9 ", finish=None, used=(600, 2048))
    api = backend(play(lost, half, lost, sse("10-20")))  # at the start, and again in the middle
    items = [i async for i in api.stream("gpt-oss:20b", ASK, max_tokens=4096)]
    assert [i.text for i in items if isinstance(i, TextDelta)] == ["clauses 1-9 ", "10-20"]
    assert ["Reasoning: low" in b["messages"][-1]["content"] for b in bodies] == [False, True, False, True]
    assert items[-1].input_tokens == 1810  # what the lost ones cost is counted

    api = backend(play(reply("", "length"), reply('{"ok": true}')))
    text, _ = await api.complete("gpt-oss:20b", ASK, max_tokens=2500, json_schema=SCHEMA)
    assert json.loads(text) == {"ok": True}


async def test_json_carries_the_schema_in_the_prompt_and_asks_for_strict_output() -> None:
    bodies: list[dict[str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(req.content))
        return reply('Sure:\n```json\n{"ok": true}\n```')

    text, usage = await backend(handler).complete("auto", ASK, max_tokens=2500, json_schema=SCHEMA)
    assert json.loads(text) == {"ok": True} and usage == Usage(10, 5)
    assert bodies[0]["response_format"]["json_schema"]["schema"] == SCHEMA
    assert [m["role"] for m in bodies[0]["messages"]] == ["user"]
    assert '"required": ["ok"]' in bodies[0]["messages"][0]["content"]


async def test_a_server_without_structured_output_is_asked_once_then_remembered() -> None:
    bodies: list[dict[str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(req.content))
        if "response_format" in bodies[-1]:
            return problem(422, "response_format: extra fields not permitted")
        return reply('{"ok": true}')

    for _ in range(2):
        text, _u = await backend(handler).complete("auto", ASK, max_tokens=50, json_schema=SCHEMA)
        assert json.loads(text) == {"ok": True}
    assert ["response_format" in b for b in bodies] == [True, False, False]


async def test_a_blocked_text_does_not_switch_structured_output_off() -> None:
    refuse = backend(lambda _: problem(422, "Blocked by the safety check"))
    with pytest.raises(LLMError, match="safety check blocked this") as e:
        await refuse.complete("auto", ASK, max_tokens=50, json_schema=SCHEMA)
    assert e.value.status == 422 and not llm._unsupported


async def test_json_longer_than_one_answer_is_completed_or_refused_never_half_read() -> None:
    parts = iter([reply('{"ok"', "length"), reply(": true}")])
    text, usage = await backend(lambda _: next(parts)).complete(
        "auto", ASK, max_tokens=2500, json_schema=SCHEMA
    )
    assert json.loads(text) == {"ok": True} and usage == Usage(20, 10)

    again = iter([reply('{"ok": tr', "length"), reply('{"ok": true}')])  # it started over instead
    text, _ = await backend(lambda _: next(again)).complete("auto", ASK, max_tokens=2500, json_schema=SCHEMA)
    assert json.loads(text) == {"ok": True}

    with pytest.raises(LLMError, match="JSON"):
        await backend(lambda _: reply('{"a": [1,', "length")).complete(
            "auto", ASK, max_tokens=2500, json_schema=SCHEMA
        )
    with pytest.raises(LLMError, match="valid JSON"):
        await backend(lambda _: reply("I cannot do that.")).complete(
            "auto", ASK, max_tokens=50, json_schema=SCHEMA
        )


async def test_rate_limits_and_a_starting_model_are_waited_out() -> None:
    sleeps: list[float] = []
    short = iter([problem(429, **{"retry-after": "7"}), problem(503), sse("ok")])
    items = [i async for i in backend(lambda _: next(short), sleeps).stream("auto", ASK, max_tokens=10)]
    assert [type(i) for i in items] == [Notice, Notice, TextDelta, Usage] and sleeps == [7.0, 6.0]

    # no time given: the guide says to wait a minute, which background work does and a person is told
    with pytest.raises(LLMError, match="60 s") as e:
        await backend(lambda _: problem(429)).complete("auto", ASK, max_tokens=10, json_schema=None)
    assert (e.value.status, e.value.retry_after) == (429, 60)
    with pytest.raises(LLMError, match="busy or starting"):
        await backend(lambda _: problem(503)).complete("auto", ASK, max_tokens=10, json_schema=None)


@pytest.mark.parametrize(
    ("status", "says"), [(401, "Create a new one"), (402, "no credits"), (404, "auto"), (413, "too large")]
)
async def test_errors_say_what_to_do_and_never_show_the_key(status: int, says: str) -> None:
    with pytest.raises(LLMError, match=says) as e:
        await backend(lambda _: problem(status, "x")).complete("auto", ASK, max_tokens=10, json_schema=None)
    assert "key-for-tests" not in str(e.value)

    def offline(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=req)

    with pytest.raises(LLMError, match="Could not reach INSTAVIV"):
        await backend(offline).complete("auto", ASK, max_tokens=10, json_schema=None)
    with pytest.raises(LLMError, match="could not be read"):
        await backend(lambda _: httpx.Response(200, content=b"<html>")).complete(
            "auto", ASK, max_tokens=10, json_schema=None
        )


async def test_settings_select_it_and_old_model_names_do_not_matter(
    client: AsyncClient, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    s = get_settings()
    monkeypatch.setattr(s, "llm_backend", "instaviv")
    monkeypatch.setattr(s, "llm_default_model", "llama3.2:1b")  # left over from Ollama
    monkeypatch.setattr(s, "llm_models", ["llama3.2:1b"])
    monkeypatch.setattr(s, "instaviv_api_key", SecretStr(""))
    with pytest.raises(LLMError, match="INSTAVIV_API_KEY is empty"):
        gateway_for({})
    monkeypatch.setattr(s, "instaviv_api_key", SecretStr("key-for-tests"))
    monkeypatch.setattr(s, "instaviv_model", "gpt-oss:20b")
    gw = gateway_for({"allowed": ["openai/gpt-oss-120b"]})
    assert isinstance(gw.backend, InstavivBackend) and gw.policy.resolve("qa") == "gpt-oss:20b"
    r = await client.get("/v1/assistant/models", headers=world.associate_a.headers)
    assert (r.json()["backend"], r.json()["default"]) == ("instaviv", "gpt-oss:20b")
    assert "key-for-tests" not in r.text
