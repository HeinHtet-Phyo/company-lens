"""Company news: GDELT DOC 2.0 first, the Guardian Open Platform as an optional fallback.

GDELT asks for at most one request every 5 seconds and throttles heavily, so requests are
spaced, retried with backoff inside a time budget, and successful results are cached for
24 hours. The Guardian fallback is used only when ``GUARDIAN_API_KEY`` is set. Its headlines
are shown to the user but never sent to a language model (see :func:`excerpt_for_model`),
because its terms have not been checked for that use.
"""

from __future__ import annotations

import asyncio
import json
import re
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import httpx

from companylens.clients.cache import InMemoryCache
from companylens.clients.ratelimit import RateLimiter
from companylens.models import ToolResult

_GDELT_URL = "https://api.gdeltproject.org/api/v2/doc/doc"
_GUARDIAN_URL = "https://content.guardianapis.com/search"
_HEADERS = {"User-Agent": "CompanyLens/1.0"}
_SUFFIX = re.compile(r"[\s,]+(?:public limited company|limited|ltd\.?|plc|llp)\s*$", re.I)

MIN_INTERVAL_S = 6.0  # GDELT: one request per 5 seconds, with a margin
CACHE_TTL_S = 24 * 3600


def _now() -> datetime:
    return datetime.now(UTC)


def search_name(company_name: str) -> str:
    """The name as news writes it: without the legal suffix ("Monzo Bank Limited" → "Monzo Bank")."""
    return _SUFFIX.sub("", company_name.replace('"', " ")).strip() or company_name.strip()


def excerpt_for_model(data: dict[str, Any] | None) -> dict[str, Any] | None:
    """Replace restricted article content with a count, or return None if nothing is restricted."""
    if not data or not data.get("llm_restricted"):
        return None
    return {
        "source": data.get("source"),
        "article_count": len(data.get("articles", [])),
        "scope": data.get("scope"),
        "note": "Headlines are shown to the user only and are not part of this evidence.",
    }


class NewsClient:
    """Async news search. On failure the run carries on and reports news as unavailable."""

    def __init__(
        self,
        guardian_api_key: str = "",
        min_interval_s: float = MIN_INTERVAL_S,
        attempts: int = 3,
        timeout_s: float = 20.0,
        budget_s: float = 40.0,
    ) -> None:
        self._guardian_key = guardian_api_key
        self._interval = min_interval_s
        self._attempts = attempts
        self._budget = budget_s
        self._client = httpx.AsyncClient(timeout=timeout_s, headers=_HEADERS)
        self._limiter = RateLimiter(1.0 / min_interval_s, 1.0) if min_interval_s > 0 else None
        self._cache = InMemoryCache(CACHE_TTL_S)

    async def aclose(self) -> None:
        """Close the HTTP client."""
        await self._client.aclose()

    async def __aenter__(self) -> NewsClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def search_news(self, company_name: str, days: int = 180, limit: int = 5) -> ToolResult:
        """Search recent news about a company.

        Args:
            company_name: Company name to search. Must be an entity name, not a person's name.
            days: Look-back window in days.
            limit: Maximum number of articles to return.

        Returns:
            ToolResult with ``articles`` and ``source`` on success (possibly an empty list,
            meaning the search ran and found nothing), or ok=False if no source answered.
        """
        args = {"company_name": company_name, "days": days, "limit": limit}
        name = search_name(company_name)
        key = ("search_news", name.lower())
        if (cached := await self._cache.get(key)) is not None:
            data, url = cached
            return self._result(args, url, data=data)

        gdelt_error = guardian_error = ""
        data, url, gdelt_error = await self._gdelt(name, days, limit)
        if data is None:
            if self._guardian_key:
                data, url, guardian_error = await self._guardian(name, days, limit)
            else:
                guardian_error = "not configured"
        if data is None:
            return self._result(
                args, url, error=f"GDELT: {gdelt_error}; Guardian: {guardian_error}"
            )
        await self._cache.set(key, (data, url))
        return self._result(args, url, data=data)

    @staticmethod
    def _result(
        args: dict[str, Any],
        url: str,
        data: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> ToolResult:
        return ToolResult(
            tool="search_news",
            args=args,
            ok=data is not None,
            data=data,
            source_url=url,
            retrieved_at=_now(),
            error=error,
        )

    async def _gdelt(
        self, name: str, days: int, limit: int
    ) -> tuple[dict[str, Any] | None, str, str]:
        """(data, source url, error) from GDELT, with spacing, retries and a time budget."""
        params = {
            "mode": "artlist",
            "format": "json",
            "query": f'"{name}"',
            "maxrecords": str(limit),
            "timespan": f"{days}d",
            "sort": "datedesc",
        }
        url = f"{_GDELT_URL}?{urlencode(params)}"
        error = "no attempt completed"
        try:
            async with asyncio.timeout(self._budget):
                for attempt in range(self._attempts):
                    if attempt:
                        await asyncio.sleep(self._interval * attempt)  # backoff: 6 s, 12 s
                    if self._limiter:
                        await self._limiter.acquire()
                    try:
                        resp = await self._client.get(_GDELT_URL, params=params)
                    except httpx.RequestError as exc:
                        error = type(exc).__name__
                        continue
                    if resp.status_code == 429 or resp.status_code >= 500:
                        error = f"HTTP {resp.status_code}"
                        continue
                    if resp.status_code != 200:
                        return None, url, f"HTTP {resp.status_code}"
                    try:
                        raw = resp.json()
                    except json.JSONDecodeError:
                        # GDELT explains rejected queries in plain text with status 200.
                        return None, url, "unreadable response"
                    articles = [
                        {k: a.get(k) for k in ("url", "title", "seendate", "domain")}
                        for a in raw.get("articles", [])
                    ]
                    return {"source": "GDELT", "articles": articles}, url, ""
        except TimeoutError:
            error = f"{error} (gave up after {self._budget:.0f} s)"
        return None, url, error

    async def _guardian(
        self, name: str, days: int, limit: int
    ) -> tuple[dict[str, Any] | None, str, str]:
        """(data, source url, error) from the Guardian. Errors never include the request URL."""
        params = {
            "q": f'"{name}"',
            "from-date": (_now() - timedelta(days=days)).date().isoformat(),
            "order-by": "newest",
            # Headlines only: full-text search returns columns that merely mention a company.
            "query-fields": "headline",
            "page-size": str(limit),
        }
        url = f"https://www.theguardian.com/search?{urlencode({'q': name})}"  # no key in it
        try:
            resp = await self._client.get(
                _GUARDIAN_URL, params={**params, "api-key": self._guardian_key}
            )
            if resp.status_code != 200:
                return None, url, f"HTTP {resp.status_code}"
            results = resp.json()["response"]["results"]
        except (httpx.RequestError, json.JSONDecodeError, KeyError) as exc:
            return None, url, type(exc).__name__
        articles = [
            {
                "url": r.get("webUrl"),
                "title": r.get("webTitle"),
                "seendate": r.get("webPublicationDate"),
                "domain": "theguardian.com",
            }
            for r in results
        ]
        data = {
            "source": "The Guardian",
            "scope": "headlines only",
            "articles": articles,
            "llm_restricted": True,
        }
        return data, url, ""
