"""News client: retries, caching and the Guardian fallback.

Fixtures: ``news_gdelt_429.txt`` is GDELT's real throttle message with the contact address
removed. The two JSON files are hand-written to the documented response shapes (GDELT would
not return a success during development, and there is no Guardian key).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx

from companylens.agent.baseline import _build_evidence
from companylens.agent.graph import _wrap
from companylens.clients.news import NewsClient, search_name

FIX = Path(__file__).parents[1] / "fixtures"
GDELT = json.loads((FIX / "news_gdelt.json").read_text())
GUARDIAN = json.loads((FIX / "news_guardian.json").read_text())
THROTTLED = (FIX / "news_gdelt_429.txt").read_text()


def _client(handler: object, key: str = "", **kw: object) -> tuple[NewsClient, list[str]]:
    seen: list[str] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return handler(request)  # type: ignore[no-any-return, operator]

    client = NewsClient(guardian_api_key=key, min_interval_s=0, **kw)  # type: ignore[arg-type]
    client._client = httpx.AsyncClient(transport=httpx.MockTransport(record))
    return client, seen


def test_search_name_drops_the_legal_suffix() -> None:
    assert search_name("MONZO BANK LIMITED") == "MONZO BANK"
    assert search_name("Greggs plc") == "Greggs"
    assert search_name("Limited Brands (UK) Ltd.") == "Limited Brands (UK)"


async def test_retries_after_429_then_succeeds() -> None:
    answers = [httpx.Response(429, text=THROTTLED), httpx.Response(200, json=GDELT)]
    client, seen = _client(lambda r: answers.pop(0))
    res = await client.search_news("EXAMPLE WIDGETS LIMITED")
    assert res.ok and res.data and res.data["source"] == "GDELT"
    assert len(seen) == 2 and "EXAMPLE+WIDGETS%22" in seen[0]


async def test_success_is_cached_per_company() -> None:
    client, seen = _client(lambda r: httpx.Response(200, json=GDELT))
    await client.search_news("Example Widgets Ltd")
    res = await client.search_news("EXAMPLE WIDGETS LIMITED", days=30)
    assert res.ok and len(seen) == 1


async def test_failures_are_not_cached_and_stay_unavailable_without_a_key() -> None:
    client, seen = _client(lambda r: httpx.Response(429, text=THROTTLED), attempts=3)
    res = await client.search_news("Example Widgets Ltd")
    assert not res.ok and res.error == "GDELT: HTTP 429; The Guardian: not configured"
    assert len(seen) == 3
    await client.search_news("Example Widgets Ltd")
    assert len(seen) == 6


async def test_time_budget_stops_retrying() -> None:
    client = NewsClient(min_interval_s=5, attempts=3, budget_s=0.05)
    client._client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(429)))
    res = await client.search_news("Example Widgets Ltd")
    assert not res.ok and res.error is not None and "gave up" in res.error


def _fallback(request: httpx.Request) -> httpx.Response:
    if "guardianapis" in request.url.host:
        return httpx.Response(200, json=GUARDIAN)
    return httpx.Response(429, text=THROTTLED)


async def test_guardian_fallback_and_key_never_leaves_in_the_result() -> None:
    client, _ = _client(_fallback, key="SECRET-KEY-VALUE", attempts=1)
    res = await client.search_news("Example Widgets Ltd")
    assert res.ok and res.data and res.data["source"] == "The Guardian"
    assert "SECRET-KEY-VALUE" not in res.model_dump_json()
    assert res.data["scope"] == "headline or standfirst, last 12 months"


async def test_guardian_headlines_are_shown_but_not_sent_to_a_model() -> None:
    client, _ = _client(_fallback, key="k", attempts=1)
    res = await client.search_news("Example Widgets Ltd")
    evidence = _build_evidence([("search_news", res)])[0]
    assert res.data and "annual results" in res.data["articles"][0]["title"]  # shown unedited
    assert "annual results" not in evidence.excerpt + evidence.for_model + _wrap(res)
    assert '"article_count": 1' in evidence.for_model


async def test_guardian_error_message_has_no_url_or_key() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        if "guardianapis" in request.url.host:
            raise httpx.ConnectError(f"cannot reach {request.url}")
        return httpx.Response(429)

    client, _ = _client(down, key="SECRET-KEY-VALUE", attempts=1)
    res = await client.search_news("Example Widgets Ltd")
    assert res.error == "GDELT: HTTP 429; The Guardian: ConnectError"
    assert res.retrieved_at <= datetime.now(UTC)


async def test_empty_gdelt_asks_the_guardian_too() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "guardianapis" in request.url.host:
            return httpx.Response(200, json=GUARDIAN)
        return httpx.Response(200, json={"articles": []})

    client, seen = _client(handler, key="k")
    res = await client.search_news("Example Widgets Ltd")
    assert res.ok and res.data and res.data["source"] == "The Guardian"
    assert res.data["checked"] == ["GDELT", "The Guardian"] and len(seen) == 2
    assert "query-fields=headline%2Cstandfirst%2CtrailText" in seen[1]
    assert "order-by=relevance" in seen[1]


async def test_both_empty_means_no_news_and_one_down_is_named() -> None:
    empty = {"response": {"results": []}}

    def both_empty(request: httpx.Request) -> httpx.Response:
        if "guardianapis" in request.url.host:
            return httpx.Response(200, json=empty)
        return httpx.Response(200, json={"articles": []})

    client, _ = _client(both_empty, key="k")
    res = await client.search_news("Example Widgets Ltd")
    assert res.ok and res.data and res.data["articles"] == [] and res.data["failed"] == {}

    def gdelt_down(request: httpx.Request) -> httpx.Response:
        if "guardianapis" in request.url.host:
            return httpx.Response(200, json=empty)
        return httpx.Response(429)

    client, seen = _client(gdelt_down, key="k", attempts=1)
    res = await client.search_news("Example Widgets Ltd")
    assert res.ok and res.data and res.data["failed"] == {"GDELT": "HTTP 429"}
    await client.search_news("Example Widgets Ltd")  # partial emptiness is not cached
    assert len(seen) == 4


def test_guardian_results_must_name_the_company_and_prefer_business() -> None:
    from companylens.clients.news import mentions_company

    assert mentions_company("Virgin Atlantic", "Why virgin atlantic is hiring")
    assert mentions_company("Greggs", "<p>Profits at Greggs rise</p>")
    assert mentions_company("NEXT", "Next raises its forecast")
    assert not mentions_company("NEXT", "What happens next for rail")
    assert not mentions_company("Greggs", "The Gregg family")


async def test_guardian_filters_and_orders_results() -> None:
    def item(title: str, section: str, stand: str = "") -> dict[str, object]:
        return {"webTitle": title, "webUrl": f"https://t/{title}", "sectionId": section,
                "webPublicationDate": "2026-11-01", "fields": {"standfirst": stand}}  # fmt: skip

    found = {
        "response": {
            "results": [
                item("Greggs at the festival", "culture"),
                item("Unrelated bakery story", "business"),
                item("Sales update", "business", "Greggs reports rising sales"),
                item("Greggs and the economy", "money"),
            ]
        }
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if "guardianapis" in request.url.host:
            return httpx.Response(200, json=found)
        return httpx.Response(200, json={"articles": []})

    client, _ = _client(handler, key="k")
    res = await client.search_news("GREGGS PLC")
    assert res.data is not None
    assert [a["title"] for a in res.data["articles"]] == [
        "Sales update",
        "Greggs and the economy",
        "Greggs at the festival",
    ]
