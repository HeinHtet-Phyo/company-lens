"""Company news: the Guardian Open Platform first, GDELT DOC 2.0 as the fallback.

The Guardian is asked first when ``GUARDIAN_API_KEY`` is set: last 12 months, the company name
(legal suffix removed) in the headline or standfirst, business, money and technology first.
Its headlines are shown unedited with a link to the original article and are never sent to a
language model (see :mod:`companylens.privacy`).

GDELT is asked only when the Guardian is not configured, fails, or finds no matching article.
GDELT throttles heavily, so it gets one short attempt inside a total budget of about 10 s.

A successful result means some source answered; ``articles`` may be empty ("no recent news
found"). ``failed`` names a source that did not answer when that leaves the check incomplete.
When the Guardian answered with nothing and only the GDELT backup failed, the check is complete:
the backup failure goes in ``backup_failed`` instead. ok=False means no source answered.
Found results and clean "no news" results are cached for at most 24 hours.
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
GDELT_BUDGET_S = 10.0  # GDELT is only the backup: one short attempt
CACHE_TTL_S = 24 * 3600


def _now() -> datetime:
    return datetime.now(UTC)


def search_name(company_name: str) -> str:
    """The name as news writes it: without the legal suffix ("Monzo Bank Limited" → "Monzo Bank")."""
    return _SUFFIX.sub("", company_name.replace('"', " ")).strip() or company_name.strip()


_TAGS = re.compile(r"<[^>]+>")
_PREFERRED_SECTIONS = ("business", "money", "technology")
GUARDIAN_DAYS = 365
_GUARDIAN_PAGE = 30


def mentions_company(name: str, text: str) -> bool:
    """True if *name* appears as whole words. Single-word names must be capitalised."""
    text = _TAGS.sub(" ", text or "")
    if " " in name:
        return re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text, re.I) is not None
    # "Next" the retailer, not "next" the word.
    forms = "|".join(re.escape(f) for f in {name.upper(), name.capitalize(), name.title()})
    return re.search(rf"(?<!\w)(?:{forms})(?!\w)", text) is not None


class NewsClient:
    """Async news search. On failure the run carries on and reports news as unavailable."""

    def __init__(
        self,
        guardian_api_key: str = "",
        min_interval_s: float = MIN_INTERVAL_S,
        attempts: int = 1,
        timeout_s: float = 10.0,
        budget_s: float = GDELT_BUDGET_S,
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
            return self._result(args, cached[1], data=cached[0])

        failed: dict[str, str] = {}
        checked: list[str] = []
        data: dict[str, Any] | None = None
        url = ""
        if self._guardian_key:
            data, url, g_error = await self._guardian(name, limit)
            if data is None:
                failed["The Guardian"] = g_error
            else:
                checked.append("The Guardian")
        else:
            failed["The Guardian"] = "not configured"

        backup_failed: dict[str, str] = {}
        if not (data and data["articles"]):
            gdelt, gd_url, gd_error = await self._gdelt(name, days, limit)
            if gdelt is None:
                if data is not None:
                    # The Guardian answered: the check is complete, only the backup is missing.
                    backup_failed["GDELT"] = gd_error
                else:
                    failed["GDELT"] = gd_error
            else:
                checked.append("GDELT")
                if gdelt["articles"] or data is None:
                    data, url = gdelt, gd_url

        if data is None:
            return self._result(args, url, error="; ".join(f"{k}: {v}" for k, v in failed.items()))
        # A source that was simply not set up is not an outage.
        down = {k: v for k, v in failed.items() if v != "not configured"}
        data = {**data, "checked": checked, "failed": down}
        if backup_failed:
            data["backup_failed"] = backup_failed
        if data["articles"] or not down:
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
        """(data, source url, error) from GDELT, with spacing and a short total time budget."""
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

    async def _guardian(self, name: str, limit: int) -> tuple[dict[str, Any] | None, str, str]:
        """(data, source url, error) from the Guardian: last 12 months, name in the
        headline or standfirst, business, money and technology first, then by relevance.
        Errors never include the request URL, which carries the key.
        """
        params = {
            "q": f'"{name}"',
            "query-fields": "headline,standfirst,trailText",
            "show-fields": "standfirst,trailText",
            "from-date": (_now() - timedelta(days=GUARDIAN_DAYS)).date().isoformat(),
            "order-by": "relevance",
            "page-size": str(_GUARDIAN_PAGE),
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
        matching = [
            r
            for r in results
            if any(
                mentions_company(name, text)
                for text in (
                    r.get("webTitle", ""),
                    (r.get("fields") or {}).get("standfirst", ""),
                    (r.get("fields") or {}).get("trailText", ""),
                )
            )
        ]
        # Stable sort: relevance order is kept inside each group.
        matching.sort(key=lambda r: r.get("sectionId") not in _PREFERRED_SECTIONS)
        articles = [
            {
                "url": r.get("webUrl"),
                "title": r.get("webTitle"),
                "seendate": r.get("webPublicationDate"),
                "domain": "theguardian.com",
            }
            for r in matching[:limit]
        ]
        data = {
            "source": "The Guardian",
            "scope": "headline or standfirst, last 12 months",
            "articles": articles,
            "llm_restricted": True,
        }
        return data, url, ""
