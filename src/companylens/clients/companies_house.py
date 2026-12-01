"""Async HTTP client for the Companies House API."""

from __future__ import annotations

import asyncio
import re
from datetime import UTC, datetime
from typing import Any

import httpx

from companylens.clients.filings import describe
from companylens.clients.ratelimit import RateLimiter
from companylens.config import get_settings
from companylens.models import ToolResult
from companylens.privacy import is_legal_suffix

_CH_BASE = "https://api.company-information.service.gov.uk"
_CH_PROFILE_BASE = "https://find-and-update.company-information.service.gov.uk/company"

# 600 req / 5 min ≈ 2 req/sec with burst capacity of 20
_rate_limiter = RateLimiter(rate=2.0, capacity=20.0)


def _now() -> datetime:
    return datetime.now(UTC)


async def _request(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    **kwargs: Any,
) -> httpx.Response:
    """Make an HTTP request with 2 retries on 429/5xx."""
    last_exc: Exception | None = None
    for attempt in range(3):
        try:
            await _rate_limiter.acquire()
            resp = await client.request(method, url, **kwargs)
            if resp.status_code in (429, 500, 502, 503, 504) and attempt < 2:
                await asyncio.sleep(2**attempt)
                continue
            return resp
        except httpx.RequestError as exc:
            last_exc = exc
            if attempt < 2:
                await asyncio.sleep(2**attempt)
    if last_exc is not None:
        raise last_exc
    raise RuntimeError("Unreachable")


_UK = re.compile(
    r"\b(?:england|wales|scotland|northern ireland|united kingdom|uk|u\.k\.?|great britain|"
    r"britain|gb)\b",
    re.I,
)


MAX_CHARGE_DETAIL = 20


# The register's lender field often carries an address, which may be a person's home. Only
# recognisable address starts cut the entry; "(UK)" and numbers inside a company name stay.
_ADDRESS_STARTS = re.compile(
    r";|\s+c/o\b|\s+care\s+of\b|\s+whose\b|\s+with\s+its\b|\s+(?:of|at)\s+(?=\d|flats?\b|"
    r"units?\b|apartment\b|suite\b)|\s+(?:flats?|units?|apartment|suite)\s+\d"
    r"|\s+(?:registered|incorporated|company)\s+(?:office|number|no\b|in\b)",
    re.I,
)
_POSTCODE = re.compile(r"\s+[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}\b", re.I)
_HOUSE_NUMBER = re.compile(r"\s+\d")
_STREET = re.compile(
    r"\b(?:road|rd|street|st|lane|avenue|ave|close|drive|way|place|court|crescent|gardens|"
    r"terrace|square|grove|mews|row|walk|hill|park|rise|view|green|cottage|farm|house)\b",
    re.I,
)
# What may follow a comma inside a name: "Bank of America, N.A.", "Example, Inc."
_COMMA_SUFFIX = re.compile(r"\s*(?:[\w.]+\s*){1,2}$")
# Parenthesised parts kept inside a name: "Santander (UK) PLC", "Example (No. 2) Limited".
_KEPT_PAREN = re.compile(
    r"\((?:u\.?k\.?|gb|great britain|england|scotland|wales|northern ireland|ireland|europe|"
    r"jersey|guernsey|isle of man|international|holdings|nominees|trustees?|no\.?\s*\d+|\d{1,3}|"
    r"[a-z]{1,3}\d{1,3})"
    r"\)",
    re.I,
)
_ROLE_AFTER = re.compile(
    r"\s+(?:as|acting|for\s+itself|for\s+and|on\s+behalf|not\s+in|in\s+its)\b", re.I
)


def _cut_commas_and_brackets(entry: str) -> str:
    """The entry up to the first comma or bracket that is not part of a name."""
    out = ""
    rest = entry
    while rest:
        m = re.search(r"[,(]", rest)
        if not m:
            return out + rest
        head, tail = rest[: m.start()], rest[m.start() :]
        out += head
        if tail[0] == "(":
            kept = _KEPT_PAREN.match(tail)
            if not kept:
                return out
            out += kept.group(0)
            rest = tail[kept.end() :]
            continue
        nxt = tail[1:].split(",", 1)[0]
        if not nxt.strip() or not _COMMA_SUFFIX.fullmatch(nxt):
            return out
        tokens = nxt.split()
        if not all(is_legal_suffix(t) for t in tokens) and nxt.strip().lower() not in (
            "national association",
        ):
            return out
        out += "," + nxt
        rest = tail[1 + len(nxt) :]
    return out


def _name_only(entry: str) -> str:
    """The name at the start of a "persons entitled" entry, without any address.

    Cuts at recognisable address starts (postcode, house number, "of 12 ...", "whose
    registered office", ", 45 Some Street", "c/o"). Numbers and "(UK)" inside a name that
    ends in a legal form ("Huk 128 Limited", "Santander (UK) PLC") are kept.
    """
    text = " ".join(entry.split())
    text = _ADDRESS_STARTS.split(text, maxsplit=1)[0]
    text = _cut_commas_and_brackets(text).strip()
    tokens = text.split(" ")
    if not any(ch.isdigit() for ch in text):
        return text.strip(" ,-")
    # A name ending in a legal form keeps everything up to that form, digits included,
    # provided only an address (a number or postcode) or role wording follows it.
    for i in range(len(tokens) - 1, 0, -1):
        if not is_legal_suffix(tokens[i]):
            continue
        name = " ".join(tokens[: i + 1])
        after = " " + " ".join(tokens[i + 1 :]) if i + 1 < len(tokens) else ""
        if not after or _HOUSE_NUMBER.match(after) or _POSTCODE.match(after):
            return name.strip(" ,-")
        if _ROLE_AFTER.match(after) and not _HOUSE_NUMBER.search(after):
            return text.strip(" ,-")
    cuts = [m.start() for m in (_HOUSE_NUMBER.search(text), _POSTCODE.search(text)) if m]
    if _POSTCODE.search(text):
        # No house number: the street name starts one word before "Road", "Street", ...
        for m in _STREET.finditer(text):
            before = text[: m.start()].rstrip().rsplit(" ", 1)[0]
            if len(before.split()) >= 2 and m.start() > 0:
                cuts.append(len(before))
                break
    return text[: min(cuts)].strip(" ,-") if cuts else text.strip(" ,-")


def _psc_kind(kind: str) -> str:
    if kind.startswith("individual"):
        return "individual"
    if kind.startswith("corporate"):
        return "corporate"
    if kind.startswith("legal-person"):
        return "legal person"
    return "protected"


def _is_uk(country: str) -> bool:
    """True if a PSC's country of registration is in the United Kingdom."""
    return bool(_UK.search(country.replace("New South Wales", "")))


class CompaniesHouseClient:
    """Async client for the Companies House public data API."""

    def __init__(self) -> None:
        settings = get_settings()
        self._auth = (settings.companies_house_api_key, "")
        self._client = httpx.AsyncClient(
            base_url=_CH_BASE,
            auth=self._auth,
            timeout=10.0,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> CompaniesHouseClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    # ------------------------------------------------------------------
    # Public methods
    # ------------------------------------------------------------------

    async def _all_items(
        self,
        url: str,
        page_size: int = 100,
        max_items: int = 1000,
        total_key: str = "total_results",
    ) -> tuple[httpx.Response, list[dict[str, Any]]]:
        """GET every page of a list endpoint. Returns the last response and all items."""
        items: list[dict[str, Any]] = []
        while True:
            resp = await _request(
                self._client,
                "GET",
                url,
                params={"items_per_page": page_size, "start_index": len(items)},
            )
            if resp.status_code != 200:
                return resp, items
            body = resp.json()
            page = body.get("items", [])
            items += page
            total = body.get(total_key, len(items))
            if not page or len(items) >= min(total, max_items):
                return resp, items

    async def search_companies(self, query: str, limit: int = 5) -> ToolResult:
        """Search for companies by name. Returns candidates only."""
        url = "/search/companies"
        source_url = f"https://find-and-update.company-information.service.gov.uk/search?q={query}"
        try:
            resp = await _request(
                self._client, "GET", url, params={"q": query, "items_per_page": limit}
            )
        except httpx.RequestError as exc:
            return ToolResult(
                tool="search_companies",
                args={"query": query, "limit": limit},
                ok=False,
                source_url=source_url,
                retrieved_at=_now(),
                error=str(exc),
            )

        if resp.status_code != 200:
            return ToolResult(
                tool="search_companies",
                args={"query": query, "limit": limit},
                ok=False,
                source_url=source_url,
                retrieved_at=_now(),
                error=f"HTTP {resp.status_code}",
            )

        raw = resp.json()
        candidates = []
        for item in raw.get("items", []):
            addr = item.get("address", {})
            candidates.append(
                {
                    "name": item.get("title"),
                    "number": item.get("company_number"),
                    "status": item.get("company_status"),
                    "date_of_creation": item.get("date_of_creation"),
                    "address_locality": addr.get("locality"),
                }
            )

        return ToolResult(
            tool="search_companies",
            args={"query": query, "limit": limit},
            ok=True,
            data={"candidates": candidates},
            source_url=source_url,
            retrieved_at=_now(),
        )

    async def get_company_profile(self, company_number: str) -> ToolResult:
        """Get company profile. Returns selected fields only — no personal data."""
        url = f"/company/{company_number}"
        source_url = f"{_CH_PROFILE_BASE}/{company_number}"
        try:
            resp = await _request(self._client, "GET", url)
        except httpx.RequestError as exc:
            return ToolResult(
                tool="get_company_profile",
                args={"company_number": company_number},
                ok=False,
                source_url=source_url,
                retrieved_at=_now(),
                error=str(exc),
            )

        if resp.status_code != 200:
            return ToolResult(
                tool="get_company_profile",
                args={"company_number": company_number},
                ok=False,
                source_url=source_url,
                retrieved_at=_now(),
                error=f"HTTP {resp.status_code}",
            )

        raw = resp.json()
        accounts_raw = raw.get("accounts", {})
        cs_raw = raw.get("confirmation_statement", {})
        reg_office = raw.get("registered_office_address", {})

        data = {
            "company_name": raw.get("company_name"),
            "status": raw.get("company_status"),
            "type": raw.get("type"),
            "date_of_creation": raw.get("date_of_creation"),
            "sic_codes": raw.get("sic_codes", []),
            "accounts": {
                "next_due": accounts_raw.get("next_due"),
                "overdue": accounts_raw.get("overdue", False),
            },
            "confirmation_statement": {
                "overdue": cs_raw.get("overdue", False),
            },
            "has_insolvency_history": raw.get("has_insolvency_history", False),
            "has_charges": raw.get("has_charges", False),
            "registered_office_locality": reg_office.get("locality")
            or reg_office.get("address_line_2"),
            "last_accounts_made_up_to": (accounts_raw.get("last_accounts") or {}).get("made_up_to"),
            "last_accounts_type": (accounts_raw.get("last_accounts") or {}).get("type"),
            "confirmation_next_due": cs_raw.get("next_due"),
            "previous_company_names": [
                {k: n.get(k) for k in ("name", "effective_from", "ceased_on")}
                for n in raw.get("previous_company_names", [])
            ],
        }

        return ToolResult(
            tool="get_company_profile",
            args={"company_number": company_number},
            ok=True,
            data=data,
            source_url=source_url,
            retrieved_at=_now(),
        )

    async def get_officers(self, company_number: str) -> ToolResult:
        """Get officer counts only — no names, DOBs, or addresses."""
        url = f"/company/{company_number}/officers"
        source_url = f"{_CH_PROFILE_BASE}/{company_number}/officers"
        try:
            resp, items = await self._all_items(url)
        except httpx.RequestError as exc:
            return ToolResult(
                tool="get_officers",
                args={"company_number": company_number},
                ok=False,
                source_url=source_url,
                retrieved_at=_now(),
                error=str(exc),
            )

        if resp.status_code != 200:
            return ToolResult(
                tool="get_officers",
                args={"company_number": company_number},
                ok=False,
                source_url=source_url,
                retrieved_at=_now(),
                error=f"HTTP {resp.status_code}",
            )

        from datetime import datetime as _dt

        cutoff = _dt.now(UTC)
        one_year_ago = cutoff.replace(year=cutoff.year - 1)

        active_directors = 0
        active_secretaries = 0
        resignations_last_12m = 0

        for officer in items:
            role = officer.get("officer_role", "").lower()
            resigned_on = officer.get("resigned_on")
            is_active = resigned_on is None

            if is_active:
                if "director" in role:
                    active_directors += 1
                elif "secretary" in role:
                    active_secretaries += 1
            elif resigned_on and "director" in role:
                # R7 is about directors; secretaries and other officers do not count.
                try:
                    res_dt = _dt.fromisoformat(resigned_on).replace(tzinfo=UTC)
                    if res_dt >= one_year_ago:
                        resignations_last_12m += 1
                except ValueError:
                    pass

        return ToolResult(
            tool="get_officers",
            args={"company_number": company_number},
            ok=True,
            data={
                "active_directors": active_directors,
                "active_secretaries": active_secretaries,
                "resignations_last_12m": resignations_last_12m,
            },
            source_url=source_url,
            retrieved_at=_now(),
        )

    async def get_filing_history(self, company_number: str, limit: int = 20) -> ToolResult:
        """Get recent filing history."""
        url = f"/company/{company_number}/filing-history"
        source_url = f"{_CH_PROFILE_BASE}/{company_number}/filing-history"
        try:
            resp = await _request(self._client, "GET", url, params={"items_per_page": limit})
        except httpx.RequestError as exc:
            return ToolResult(
                tool="get_filing_history",
                args={"company_number": company_number, "limit": limit},
                ok=False,
                source_url=source_url,
                retrieved_at=_now(),
                error=str(exc),
            )

        if resp.status_code != 200:
            return ToolResult(
                tool="get_filing_history",
                args={"company_number": company_number, "limit": limit},
                ok=False,
                source_url=source_url,
                retrieved_at=_now(),
                error=f"HTTP {resp.status_code}",
            )

        raw = resp.json()
        filings = []
        for item in raw.get("items", []):
            filings.append(
                {
                    "date": item.get("date"),
                    "type": item.get("type"),
                    "description": item.get("description"),
                    "category": item.get("category"),
                    "text": describe(
                        item.get("type") or "",
                        item.get("description") or "",
                        item.get("description_values"),
                    ),
                }
            )

        return ToolResult(
            tool="get_filing_history",
            args={"company_number": company_number, "limit": limit},
            ok=True,
            data={"filings": filings, "total_count": raw.get("total_count", len(filings))},
            source_url=source_url,
            retrieved_at=_now(),
        )

    async def get_psc(self, company_number: str) -> ToolResult:
        """Persons with significant control: counts, and current controllers by name and nature.

        No date of birth, address or nationality is read. Individuals' names are for the screen
        only (see :mod:`companylens.privacy`).
        """
        url = f"/company/{company_number}/persons-with-significant-control"
        source_url = f"{_CH_PROFILE_BASE}/{company_number}/persons-with-significant-control"
        try:
            resp, items = await self._all_items(url)
        except httpx.RequestError as exc:
            return ToolResult(
                tool="get_psc",
                args={"company_number": company_number},
                ok=False,
                source_url=source_url,
                retrieved_at=_now(),
                error=str(exc),
            )

        if resp.status_code != 200:
            return ToolResult(
                tool="get_psc",
                args={"company_number": company_number},
                ok=False,
                source_url=source_url,
                retrieved_at=_now(),
                error=f"HTTP {resp.status_code}",
            )

        raw = resp.json()

        kinds: dict[str, int] = {}
        corporate_pscs: list[str] = []
        ceased_count = 0
        overseas: list[dict[str, Any]] = []

        for item in items:
            kind = item.get("kind", "unknown")
            kinds[kind] = kinds.get(kind, 0) + 1

            if item.get("ceased_on"):
                ceased_count += 1

            # Only expose names for corporate/legal entities, not individuals
            if "corporate" in kind or "legal-person" in kind:
                name = item.get("name")
                if name:
                    corporate_pscs.append(name)
                country = (item.get("identification") or {}).get("country_registered")
                if not item.get("ceased_on") and country and not _is_uk(country):
                    overseas.append({"is_overseas_corporate": True, "country_registered": country})

        return ToolResult(
            tool="get_psc",
            args={"company_number": company_number},
            ok=True,
            data={
                "total_count": raw.get("total_results", len(items)),
                "kinds": kinds,
                "corporate_pscs": corporate_pscs,
                "ceased_count": ceased_count,
                "items": overseas,
                "controllers": [
                    {
                        "name": i.get("name"),
                        "kind": _psc_kind(i.get("kind", "")),
                        "natures": i.get("natures_of_control", []),
                    }
                    for i in items
                    if not i.get("ceased_on") and not i.get("ceased")
                ],
            },
            source_url=source_url,
            retrieved_at=_now(),
        )

    async def get_charges(self, company_number: str) -> ToolResult:
        """Get company charges summary."""
        url = f"/company/{company_number}/charges"
        source_url = f"{_CH_PROFILE_BASE}/{company_number}/charges"
        try:
            resp, all_charges = await self._all_items(url, total_key="total_count")
        except httpx.RequestError as exc:
            return ToolResult(
                tool="get_charges",
                args={"company_number": company_number},
                ok=False,
                source_url=source_url,
                retrieved_at=_now(),
                error=str(exc),
            )

        if resp.status_code != 200:
            return ToolResult(
                tool="get_charges",
                args={"company_number": company_number},
                ok=False,
                source_url=source_url,
                retrieved_at=_now(),
                error=f"HTTP {resp.status_code}",
            )

        raw = resp.json()
        items = all_charges

        # The register's counts cover every charge; the item list is only the first page.
        # Part-satisfied charges are still outstanding.
        total = raw.get("total_count", len(items))
        if "satisfied_count" in raw:
            satisfied = int(raw["satisfied_count"])
        else:
            satisfied = sum(1 for c in items if c.get("status") in ("satisfied", "fully-satisfied"))
        part = int(raw.get("part_satisfied_count", 0))
        outstanding = max(0, total - satisfied)

        # Find the latest created_on date
        latest_created_on: str | None = None
        for charge in items:
            created = charge.get("created_on")
            if created:
                if latest_created_on is None or created > latest_created_on:
                    latest_created_on = created

        return ToolResult(
            tool="get_charges",
            args={"company_number": company_number},
            ok=True,
            data={
                "total": total,
                "outstanding": outstanding,
                "satisfied": satisfied,
                "part_satisfied": part,
                "latest_created_on": latest_created_on,
                "outstanding_detail": sorted(
                    (
                        {
                            "created_on": i.get("created_on"),
                            "persons_entitled": [
                                _name_only(p.get("name", "")) for p in i.get("persons_entitled", [])
                            ],
                        }
                        for i in items
                        if i.get("status") not in ("satisfied", "fully-satisfied")
                    ),
                    key=lambda d: d["created_on"] or "",
                    reverse=True,
                )[:MAX_CHARGE_DETAIL],
            },
            source_url=source_url,
            retrieved_at=_now(),
        )

    async def get_insolvency(self, company_number: str) -> ToolResult:
        """Get insolvency history. 404 means no insolvency history."""
        url = f"/company/{company_number}/insolvency"
        source_url = f"{_CH_PROFILE_BASE}/{company_number}/insolvency"
        try:
            resp = await _request(self._client, "GET", url)
        except httpx.RequestError as exc:
            return ToolResult(
                tool="get_insolvency",
                args={"company_number": company_number},
                ok=False,
                source_url=source_url,
                retrieved_at=_now(),
                error=str(exc),
            )

        if resp.status_code == 404:
            return ToolResult(
                tool="get_insolvency",
                args={"company_number": company_number},
                ok=True,
                data={"cases": []},
                source_url=source_url,
                retrieved_at=_now(),
            )

        if resp.status_code != 200:
            return ToolResult(
                tool="get_insolvency",
                args={"company_number": company_number},
                ok=False,
                source_url=source_url,
                retrieved_at=_now(),
                error=f"HTTP {resp.status_code}",
            )

        raw = resp.json()
        cases = []
        for case in raw.get("cases", []):
            cases.append(
                {
                    "type": case.get("type"),
                    "dates": case.get("dates", []),
                    "practitioners": len(case.get("practitioners", [])),
                }
            )

        return ToolResult(
            tool="get_insolvency",
            args={"company_number": company_number},
            ok=True,
            data={"cases": cases},
            source_url=source_url,
            retrieved_at=_now(),
        )
