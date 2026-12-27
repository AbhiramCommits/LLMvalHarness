"""Behaviour that matters once a real model answers."""

import asyncio
from decimal import Decimal

import pytest
from app.providers import CompletionResult, OpenAIProvider, RetryableProviderError
from app.workers.execute import JudgeProvider, RetryConfig

REPLY = (
    b'{"choices":[{"message":{"content":"4"}}],"usage":{"prompt_tokens":9,"completion_tokens":1}}'
)


async def serve(delays: list[float], seen: list[bytes]):
    """A server that sends headers, then spaces to keep the connection busy, then the reply."""

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = await reader.readuntil(b"\r\n\r\n")
        length = int(head.lower().split(b"content-length: ")[1].split(b"\r\n")[0])
        seen.append(await reader.readexactly(length))
        size = len(REPLY) + len(delays)
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % size)
        try:
            for delay in delays:
                await asyncio.sleep(delay)
                writer.write(b" ")
                await writer.drain()
            writer.write(REPLY)
            await writer.drain()
        except ConnectionError:
            pass
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    return server, f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"


async def test_timeout_covers_the_whole_request() -> None:
    server, url = await serve([0.1] * 10, [])
    provider = OpenAIProvider("key", base_url=url, timeout_seconds=0.3)
    with pytest.raises(RetryableProviderError, match="timed out"):
        await provider.complete("2+2", "m")
    server.close()


async def test_extra_options_are_sent() -> None:
    seen: list[bytes] = []
    server, url = await serve([], seen)
    provider = OpenAIProvider("key", base_url=url, extra_body={"temperature": 0})
    result = await provider.complete("2+2", "m")
    assert (result.text, result.prompt_tokens) == ("4", 9)
    assert b'"temperature":0' in seen[0].replace(b" ", b"")
    server.close()


class Flaky:
    def __init__(self, failures: int) -> None:
        self.failures = failures

    async def complete(self, prompt: str, model_id: str) -> CompletionResult:
        if self.failures:
            self.failures -= 1
            raise RetryableProviderError("busy")
        return CompletionResult("ok", prompt_tokens=1000, completion_tokens=100, latency_ms=1)

    def with_base_url(self, base_url: str) -> "Flaky":
        return self


async def test_judge_calls_are_retried_and_priced() -> None:
    retry = RetryConfig(max_attempts=3, base_delay_seconds=0.001, max_delay_seconds=0.001)
    judge = JudgeProvider(Flaky(2), retry)
    assert (await judge.complete("grade", "gpt-4o")).text == "ok"
    assert (judge.tokens, judge.cost) == (1100, Decimal("0.003500"))
    with pytest.raises(RetryableProviderError):
        await JudgeProvider(Flaky(3), retry).complete("grade", "gpt-4o")
