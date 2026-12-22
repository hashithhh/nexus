from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from prometheus_client import REGISTRY

from tests.conftest import ask, backend, chunk, refuse, status, stream, wait_for


def metric(name: str, **labels: str) -> float:
    return REGISTRY.get_sample_value(name, labels) or 0.0


async def test_single_reply_joins_the_stream_and_reports_usage(gateway, fakes):
    fakes.chat["a"] = stream(["Hel", "lo", "!"], delay=0.01)
    async with gateway([backend("a")]) as (client, _):
        response = await client.post("/v1/chat/completions", json=ask())

    assert response.status_code == 200
    body = response.json()
    assert body["choices"][0]["message"]["content"] == "Hello!"
    assert body["choices"][0]["finish_reason"] == "stop"
    assert body["usage"] == {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10}
    assert response.headers["x-gateway-backend"] == "a"
    assert int(response.headers["x-gateway-ttft-ms"]) >= 0
    assert float(response.headers["x-gateway-tokens-per-second"]) > 0
    sent = fakes.bodies["a"][0]
    assert sent["model"] == "a-model" and sent["stream"] is True


async def test_stream_is_passed_through_without_usage_unless_asked(gateway, fakes):
    fakes.chat["a"] = stream(["one", " two"])
    async with gateway([backend("a")]) as (client, _):
        plain = await client.post("/v1/chat/completions", json=ask(stream=True))
        with_usage = await client.post(
            "/v1/chat/completions",
            json=ask(stream=True, stream_options={"include_usage": True}),
        )

    lines = [line for line in plain.text.splitlines() if line.startswith("data:")]
    assert lines[-1] == "data: [DONE]"
    payloads = [json.loads(line[5:]) for line in lines[:-1]]
    assert "".join(p["choices"][0]["delta"].get("content", "") for p in payloads) == "one two"
    assert all(p["choices"] for p in payloads)
    assert '"usage"' in with_usage.text


async def test_falls_back_when_primary_errors_before_any_token(gateway, fakes):
    fakes.chat["a"] = status(500)
    fakes.chat["b"] = stream(["ok"])
    before = metric("gateway_fallbacks_total", from_backend="a", reason="upstream_error")
    async with gateway([backend("a"), backend("b")]) as (client, router):
        response = await client.post("/v1/chat/completions", json=ask())
        failures = router.backends[0].consecutive_failures

    assert response.status_code == 200
    assert response.headers["x-gateway-backend"] == "b"
    assert failures == 1
    after = metric("gateway_fallbacks_total", from_backend="a", reason="upstream_error")
    assert after == before + 1


async def test_falls_back_when_primary_is_unreachable(gateway, fakes):
    fakes.chat["a"] = refuse()
    fakes.chat["b"] = stream(["ok"])
    async with gateway([backend("a"), backend("b")]) as (client, _):
        response = await client.post("/v1/chat/completions", json=ask())
    assert response.headers["x-gateway-backend"] == "b"


async def test_client_errors_are_not_retried_elsewhere(gateway, fakes):
    fakes.chat["a"] = status(400)
    fakes.chat["b"] = stream(["ok"])
    async with gateway([backend("a"), backend("b")]) as (client, router):
        response = await client.post("/v1/chat/completions", json=ask())
        healthy = router.backends[0].healthy

    assert response.status_code == 400
    assert fakes.calls["b"] == 0
    assert healthy, "a bad request is not the backend's fault"


async def test_failing_probes_take_a_backend_out_and_one_success_restores_it(gateway, fakes):
    fakes.chat["a"] = stream(["from a"])
    fakes.chat["b"] = stream(["from b"])
    async with gateway([backend("a"), backend("b")], unhealthy_after=2) as (client, router):
        fakes.up["a"] = False
        await router.check_health()
        assert router.backends[0].healthy, "one failed probe is not enough"
        await router.check_health()
        assert not router.backends[0].healthy

        response = await client.post("/v1/chat/completions", json=ask())
        assert response.headers["x-gateway-backend"] == "b"
        assert fakes.calls["a"] == 0

        fakes.up["a"] = True
        await router.check_health()
        response = await client.post("/v1/chat/completions", json=ask())
        assert response.headers["x-gateway-backend"] == "a"


async def test_readiness_follows_backend_health(gateway, fakes):
    async with gateway([backend("a")], unhealthy_after=1) as (client, router):
        assert (await client.get("/readyz")).status_code == 200
        fakes.up["a"] = False
        await router.check_health()
        assert (await client.get("/readyz")).status_code == 503
        response = await client.post("/v1/chat/completions", json=ask())
        assert response.status_code == 503


async def test_concurrency_limit_queues_then_refuses_with_429(gateway, fakes):
    gate = asyncio.Event()
    fakes.chat["a"] = stream(["done"], gate=gate)
    async with gateway([backend("a", max_concurrency=1, max_queue=1)]) as (client, router):
        admission = router.backends[0].admission
        first = asyncio.create_task(client.post("/v1/chat/completions", json=ask()))
        await wait_for(lambda: admission.in_flight == 1)
        second = asyncio.create_task(client.post("/v1/chat/completions", json=ask()))
        await wait_for(lambda: admission.waiting == 1)

        status_body = (await client.get("/status")).json()["backends"][0]
        assert (status_body["in_flight"], status_body["queued"]) == (1, 1)
        assert metric("gateway_queue_depth", backend="a") == 1

        third = await client.post("/v1/chat/completions", json=ask())
        assert third.status_code == 429
        assert third.headers["retry-after"] == "1"

        gate.set()
        results = await asyncio.gather(first, second)

    assert [r.status_code for r in results] == [200, 200]
    assert float(results[1].headers["x-gateway-queue-ms"]) > 0
    assert fakes.calls["a"] == 2, "the refused request never reached the backend"


async def test_full_primary_overflows_to_the_next_backend(gateway, fakes):
    gate = asyncio.Event()
    fakes.chat["a"] = stream(["a"], gate=gate)
    fakes.chat["b"] = stream(["b"])
    async with gateway([backend("a", max_queue=0), backend("b")]) as (client, router):
        held = asyncio.create_task(client.post("/v1/chat/completions", json=ask()))
        await wait_for(lambda: router.backends[0].admission.in_flight == 1)
        overflow = await client.post("/v1/chat/completions", json=ask())
        gate.set()
        await held
    assert overflow.headers["x-gateway-backend"] == "b"


async def test_idle_backends_of_equal_speed_share_the_work(gateway, fakes):
    gate = asyncio.Event()
    fakes.chat["a"] = stream(["a"], gate=gate)
    fakes.chat["b"] = stream(["b"], gate=gate)
    async with gateway([backend("a"), backend("b")]) as (client, router):
        first = asyncio.create_task(client.post("/v1/chat/completions", json=ask()))
        await wait_for(lambda: router.backends[0].admission.in_flight == 1)
        second = asyncio.create_task(client.post("/v1/chat/completions", json=ask()))
        await wait_for(lambda: router.backends[1].admission.in_flight == 1)
        gate.set()
        served = {r.headers["x-gateway-backend"] for r in await asyncio.gather(first, second)}
    assert served == {"a", "b"}, "the idle backend takes the second request"


async def test_a_much_slower_backend_is_used_only_when_queueing_costs_more(gateway, fakes):
    gate = asyncio.Event()
    fakes.chat["a"] = stream(["a"], gate=gate)
    fakes.chat["b"] = stream(["b"])
    async with gateway([backend("a", max_queue=8), backend("b")]) as (client, router):
        fast, slow = router.backends
        fast.mean_request_seconds, slow.mean_request_seconds = 1.0, 5.0
        held = [asyncio.create_task(client.post("/v1/chat/completions", json=ask()))]
        await wait_for(lambda: fast.admission.in_flight == 1)
        # Expected wait on a: 2 x 1s, on b: 1 x 5s, so this one queues on a.
        held.append(asyncio.create_task(client.post("/v1/chat/completions", json=ask())))
        await wait_for(lambda: fast.admission.waiting == 1)
        for _ in range(3):  # a: 3s, 4s, 5s ... ties go to a by priority
            held.append(asyncio.create_task(client.post("/v1/chat/completions", json=ask())))
        await wait_for(lambda: fast.admission.waiting == 4)
        overflow = await client.post("/v1/chat/completions", json=ask())
        gate.set()
        await asyncio.gather(*held)
    assert overflow.headers["x-gateway-backend"] == "b", "a: 6s expected, b: 5s"


async def test_priority_routing_keeps_the_preferred_backend_until_it_is_full(gateway, fakes):
    gate = asyncio.Event()
    fakes.chat["a"] = stream(["a"], gate=gate)
    fakes.chat["b"] = stream(["b"])
    async with gateway([backend("a"), backend("b")], routing="priority") as (client, router):
        first = asyncio.create_task(client.post("/v1/chat/completions", json=ask()))
        await wait_for(lambda: router.backends[0].admission.in_flight == 1)
        second = asyncio.create_task(client.post("/v1/chat/completions", json=ask()))
        await wait_for(lambda: router.backends[0].admission.waiting == 1)
        gate.set()
        results = await asyncio.gather(first, second)
    assert [r.headers["x-gateway-backend"] for r in results] == ["a", "a"]
    assert fakes.calls["b"] == 0


async def test_queue_timeout_gives_up_with_503(gateway, fakes):
    gate = asyncio.Event()
    fakes.chat["a"] = stream(["a"], gate=gate)
    async with gateway([backend("a")], queue_timeout_seconds=0.05) as (client, router):
        held = asyncio.create_task(client.post("/v1/chat/completions", json=ask()))
        await wait_for(lambda: router.backends[0].admission.in_flight == 1)
        late = await client.post("/v1/chat/completions", json=ask())
        gate.set()
        await held
    assert late.status_code == 503


async def test_no_first_token_in_time_falls_back(gateway, fakes):
    fakes.chat["a"] = stream(["slow"], gate=asyncio.Event())  # never released
    fakes.chat["b"] = stream(["fast"])
    async with gateway([backend("a"), backend("b")], first_token_timeout_seconds=0.05) as (
        client,
        _,
    ):
        response = await client.post("/v1/chat/completions", json=ask())
    assert response.headers["x-gateway-backend"] == "b"
    assert response.json()["choices"][0]["message"]["content"] == "fast"


def sse(*events):
    async def respond(request):
        body = "".join(
            f"data: {json.dumps(event) if event != '[DONE]' else event}\n\n" for event in events
        )
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body)

    return respond


@pytest.mark.parametrize("events", [(), (chunk(""),)], ids=["empty", "before-content"])
async def test_unfinished_stream_before_first_token_falls_back(gateway, fakes, events):
    fakes.chat["a"] = sse(*events)
    fakes.chat["b"] = stream(["ok"])
    async with gateway([backend("a"), backend("b")]) as (client, _):
        response = await client.post("/v1/chat/completions", json=ask())

    assert response.status_code == 200
    assert response.headers["x-gateway-backend"] == "b"
    assert fakes.calls["a"] == 1


@pytest.mark.parametrize("ending, reason", [(chunk(finish="length"), "length"), ("[DONE]", None)])
async def test_either_completion_marker_is_enough(gateway, fakes, ending, reason):
    fakes.chat["a"] = sse(chunk("ok"), ending)
    async with gateway([backend("a")]) as (client, _):
        response = await client.post("/v1/chat/completions", json=ask())

    assert response.status_code == 200
    assert response.json()["choices"][0]["finish_reason"] == reason


@pytest.mark.parametrize(
    "primary",
    [stream(["partial", " more"], fail_after=1), sse(chunk("partial"))],
    ids=["reset", "truncated"],
)
async def test_failure_after_first_token_ends_the_stream_without_restarting(
    gateway, fakes, primary
):
    failed = metric("gateway_requests_total", backend="a", outcome="failed_mid_stream")
    succeeded = metric("gateway_requests_total", backend="a", outcome="success")
    fakes.chat["a"] = primary
    fakes.chat["b"] = stream(["other"])
    async with gateway([backend("a"), backend("b")]) as (client, _):
        streamed = await client.post("/v1/chat/completions", json=ask(stream=True))
        single = await client.post("/v1/chat/completions", json=ask())

    assert "partial" in streamed.text
    assert '"upstream_failed"' in streamed.text
    assert "[DONE]" not in streamed.text
    assert single.status_code == 502
    assert single.json()["error"]["type"] == "upstream_failed"
    assert metric("gateway_requests_total", backend="a", outcome="failed_mid_stream") == failed + 2
    assert metric("gateway_requests_total", backend="a", outcome="success") == succeeded
    assert fakes.calls["b"] == 0, "a committed request never moves backends"


async def test_unknown_model_and_bad_requests(gateway, fakes):
    async with gateway([backend("a")]) as (client, _):
        missing = await client.post("/v1/chat/completions", json=ask("nope"))
        no_messages = await client.post("/v1/chat/completions", json={"model": "default"})
        models = (await client.get("/v1/models")).json()
    assert missing.status_code == 404
    assert no_messages.status_code == 400
    assert [m["id"] for m in models["data"]] == ["a-model", "default"]


async def test_bearer_token_is_enforced_when_configured(gateway, fakes):
    fakes.chat["a"] = stream(["ok"])
    async with gateway([backend("a")], api_key="s3cret") as (client, _):
        denied = await client.post("/v1/chat/completions", json=ask())
        allowed = await client.post(
            "/v1/chat/completions", json=ask(), headers={"Authorization": "Bearer s3cret"}
        )
        health = await client.get("/healthz")
    assert denied.status_code == 401
    assert allowed.status_code == 200
    assert health.status_code == 200


@pytest.mark.parametrize("name", ["time_to_first_token_seconds", "queue_wait_seconds"])
async def test_latency_histograms_are_exported(gateway, fakes, name):
    fakes.chat["a"] = stream(["x", "y"], delay=0.01)
    async with gateway([backend("a")]) as (client, _):
        await client.post("/v1/chat/completions", json=ask())
        text = (await client.get("/metrics")).text
    assert f'gateway_{name}_count{{backend="a"}}' in text
    assert "gateway_tokens_per_second_bucket" in text
