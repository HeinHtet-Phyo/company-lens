"""News client: the Guardian first, GDELT as the fallback, retries and caching.

Fixtures: ``news_gdelt_429.txt`` is GDELT's real throttle message with the contact address
removed. The two JSON files are hand-written to the documented response shapes (GDELT would
not return a success during development, and the Guardian fixture predates the key).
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
    client, seen = _client(lambda r: answers.pop(0), attempts=2)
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
    assert not res.ok and res.error == "The Guardian: not configured; GDELT: HTTP 429"
    assert len(seen) == 3
    await client.search_news("Example Widgets Ltd")
    assert len(seen) == 6


async def test_time_budget_stops_retrying() -> None:
    client = NewsClient(min_interval_s=5, attempts=3, budget_s=0.05)
    client._client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(429)))
    res = await client.search_news("Example Widgets Ltd")
    assert not res.ok and res.error is not None and "gave up" in res.error


EMPTY_GUARDIAN = {"response": {"results": []}}


def _route(guardian: httpx.Response | Exception, gdelt: httpx.Response | Exception) -> object:
    """Handler answering the Guardian and GDELT with fixed responses (or raising)."""

    def handler(request: httpx.Request) -> httpx.Response:
        answer = guardian if "guardianapis" in request.url.host else gdelt
        if isinstance(answer, Exception):
            raise answer
        return answer

    return handler


def test_defaults_give_gdelt_one_short_attempt() -> None:
    client = NewsClient()
    assert client._attempts == 1 and client._budget <= 10.0


async def test_guardian_is_asked_first_and_gdelt_is_skipped_when_it_finds_news() -> None:
    client, seen = _client(
        _route(httpx.Response(200, json=GUARDIAN), httpx.Response(200, json=GDELT)),
        key="SECRET-KEY-VALUE",
    )
    res = await client.search_news("Example Widgets Ltd")
    assert res.ok and res.data and res.data["source"] == "The Guardian"
    assert len(seen) == 1 and "guardianapis" in seen[0]
    assert res.data["checked"] == ["The Guardian"] and res.data["failed"] == {}
    assert "backup_failed" not in res.data
    assert res.data["scope"] == "headline or standfirst, last 12 months"
    assert res.data["llm_restricted"] is True
    article = res.data["articles"][0]
    assert article["url"].startswith("https://www.theguardian.com/")
    assert article["title"] == "Example Widgets reports annual results"  # unedited
    assert "SECRET-KEY-VALUE" not in res.model_dump_json()
    assert "query-fields=headline%2Cstandfirst%2CtrailText" in seen[0]
    assert "order-by=relevance" in seen[0] and "from-date=" in seen[0]
    await client.search_news("EXAMPLE WIDGETS LIMITED")  # cached
    assert len(seen) == 1


async def test_guardian_headlines_are_shown_but_not_sent_to_a_model() -> None:
    client, _ = _client(_route(httpx.Response(200, json=GUARDIAN), httpx.Response(429)), key="k")
    res = await client.search_news("Example Widgets Ltd")
    evidence = _build_evidence([("search_news", res)])[0]
    assert res.data and "annual results" in res.data["articles"][0]["title"]  # shown unedited
    assert "annual results" not in evidence.excerpt + evidence.for_model + _wrap(res)
    assert '"article_count": 1' in evidence.for_model


async def test_empty_guardian_falls_back_to_gdelt() -> None:
    client, seen = _client(
        _route(httpx.Response(200, json=EMPTY_GUARDIAN), httpx.Response(200, json=GDELT)), key="k"
    )
    res = await client.search_news("Example Widgets Ltd")
    assert res.ok and res.data and res.data["source"] == "GDELT"
    assert res.data["checked"] == ["The Guardian", "GDELT"] and res.data["failed"] == {}
    assert len(seen) == 2 and "guardianapis" in seen[0] and "gdeltproject" in seen[1]


async def test_both_empty_means_no_news() -> None:
    client, seen = _client(
        _route(
            httpx.Response(200, json=EMPTY_GUARDIAN), httpx.Response(200, json={"articles": []})
        ),
        key="k",
    )
    res = await client.search_news("Example Widgets Ltd")
    assert res.ok and res.data and res.data["articles"] == [] and res.data["failed"] == {}
    assert "backup_failed" not in res.data
    await client.search_news("Example Widgets Ltd")  # clean "no news" is cached
    assert len(seen) == 2


async def test_guardian_empty_and_only_the_backup_failed_is_still_clean_no_news() -> None:
    client, seen = _client(
        _route(httpx.Response(200, json=EMPTY_GUARDIAN), httpx.Response(429, text=THROTTLED)),
        key="k",
    )
    res = await client.search_news("Example Widgets Ltd")
    assert res.ok and res.data and res.data["articles"] == []
    assert res.data["failed"] == {} and res.data["backup_failed"] == {"GDELT": "HTTP 429"}
    assert res.data["checked"] == ["The Guardian"] and res.data["source"] == "The Guardian"
    await client.search_news("Example Widgets Ltd")  # cached: the Guardian answered cleanly
    assert len(seen) == 2


async def test_guardian_down_and_gdelt_answers_names_the_guardian() -> None:
    client, seen = _client(
        _route(httpx.Response(500), httpx.Response(200, json=GDELT)), key="SECRET-KEY-VALUE"
    )
    res = await client.search_news("Example Widgets Ltd")
    assert res.ok and res.data and res.data["source"] == "GDELT"
    assert res.data["failed"] == {"The Guardian": "HTTP 500"}
    assert res.data["checked"] == ["GDELT"] and "backup_failed" not in res.data
    await client.search_news("Example Widgets Ltd")  # found articles are cached
    assert len(seen) == 2


async def test_guardian_down_and_gdelt_empty_is_partial_and_not_cached() -> None:
    client, seen = _client(
        _route(httpx.Response(503), httpx.Response(200, json={"articles": []})), key="k"
    )
    res = await client.search_news("Example Widgets Ltd")
    assert res.ok and res.data and res.data["articles"] == []
    assert res.data["failed"] == {"The Guardian": "HTTP 503"}
    await client.search_news("Example Widgets Ltd")
    assert len(seen) == 4


async def test_both_down_names_both_and_the_error_has_no_url_or_key() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        if "guardianapis" in request.url.host:
            raise httpx.ConnectError(f"cannot reach {request.url}")
        return httpx.Response(429)

    client, seen = _client(down, key="SECRET-KEY-VALUE")
    res = await client.search_news("Example Widgets Ltd")
    assert not res.ok and res.error == "The Guardian: ConnectError; GDELT: HTTP 429"
    assert "SECRET-KEY-VALUE" not in res.model_dump_json()
    assert res.retrieved_at <= datetime.now(UTC)
    await client.search_news("Example Widgets Ltd")  # outages are not cached
    assert len(seen) == 4


async def test_without_a_key_gdelt_alone_is_not_a_partial_check() -> None:
    client, seen = _client(_route(httpx.Response(500), httpx.Response(200, json=GDELT)))
    res = await client.search_news("Example Widgets Ltd")
    assert res.ok and res.data and res.data["source"] == "GDELT"
    assert res.data["failed"] == {} and res.data["checked"] == ["GDELT"]
    assert len(seen) == 1 and "gdeltproject" in seen[0]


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
