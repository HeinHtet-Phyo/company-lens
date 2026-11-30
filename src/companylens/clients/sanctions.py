"""UK Sanctions List screening client (FCDO single list, XML format).

Downloads the official UK Sanctions List XML, caches it on disk for 24 hours
and screens a company name (and optionally a Companies House number) against
ENTITY designations only. Individuals and ships are skipped while parsing and
never held in memory.

The list is stream-parsed with ``xml.etree.ElementTree.iterparse``; only the
normalised entity names, display names, regime and unique ID are kept, so the
in-memory index is a few MiB at most.
"""

from __future__ import annotations

import asyncio
import os
import re
import tempfile
import time
import unicodedata
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import UTC, datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

import httpx

from companylens.clients.cache import InMemoryCache
from companylens.clients.ratelimit import RateLimiter
from companylens.models import ToolResult

SOURCE_URL = "https://www.gov.uk/government/publications/the-uk-sanctions-list"
DOWNLOAD_URL = "https://sanctionslist.fcdo.gov.uk/docs/UK-Sanctions-List.xml"

TOOL_NAME = "check_sanctions"
MATCH_THRESHOLD = 0.92
MAX_MATCHES = 5
DISTINCTIVE_CORE_LENGTH = 8
SHORT_ALIAS_LENGTH = 4
CACHE_TTL_SECONDS = 24 * 3600
FAILURE_COOLDOWN_SECONDS = 300
MAX_DOWNLOAD_BYTES = 150 * 1024 * 1024
_LIST_FILENAME = "UK-Sanctions-List.xml"

NOTE_MATCH = "Possible match - for human review. Not a finding that this company is sanctioned."
NOTE_NO_MATCH = "No name above the match threshold."

# Multi-word legal forms, removed before single-token suffixes.
_LEGAL_PHRASES: tuple[tuple[str, ...], ...] = tuple(
    tuple(p.split())
    for p in sorted(
        [
            "public joint stock company",
            "private joint stock company",
            "closed joint stock company",
            "open joint stock company",
            "joint stock company",
            "limited liability company",
            "limited liability partnership",
            "limited partnership",
            "public limited company",
            "private limited company",
            "private limited",
            "company limited",
            "societe anonyme",
            "free zone establishment",
            "free zone company",
        ],
        key=lambda s: -len(s.split()),
    )
)

_LEGAL_SUFFIXES = frozenset(
    {
        "ltd",
        "limited",
        "plc",
        "llc",
        "llp",
        "lp",
        "ooo",
        "oao",
        "zao",
        "pao",
        "ao",
        "jsc",
        "ojsc",
        "cjsc",
        "pjsc",
        "pjs",
        "tov",
        "uab",
        "ou",
        "inc",
        "incorporated",
        "corp",
        "corporation",
        "co",
        "company",
        "gmbh",
        "ag",
        "sa",
        "sas",
        "sarl",
        "srl",
        "spa",
        "bv",
        "nv",
        "ab",
        "as",
        "oy",
        "kft",
        "pte",
        "pty",
        "pvt",
        "fze",
        "fzco",
        "fzc",
        "fzllc",
        "dmcc",
        "sdn",
        "bhd",
        "ssk",
        "cic",
    }
)

# Words that are too common to identify a company on their own.
_GENERIC_WORDS = frozenset(
    {
        "the",
        "of",
        "and",
        "for",
        "uk",
        "gb",
        "trading",
        "trade",
        "group",
        "international",
        "intl",
        "holdings",
        "holding",
        "global",
        "services",
        "service",
        "solutions",
        "enterprises",
        "enterprise",
        "industries",
        "industry",
        "industrial",
        "investments",
        "investment",
        "management",
        "partners",
        "ventures",
        "capital",
        "general",
        "commercial",
        "worldwide",
        "systems",
        "technologies",
        "technology",
        "tech",
        "consulting",
        "export",
        "import",
        "logistics",
        "development",
        "resources",
        "energy",
        "finance",
        "financial",
        "properties",
        "property",
        "europe",
        "east",
        "west",
        "north",
        "south",
        "middle",
        "national",
        "new",
        "first",
        "united",
    }
)

# Companies House numbers: 8 digits, or 2 letters + 6 digits (SC, NI, OC, OE...).
_CH_NUMBER_RE = re.compile(r"\b(?:[A-Z]{2}\d{6}|\d{8})\b")
_PAREN_RE = re.compile(r"\(([^)]*)\)")
_UK_HINT_RE = re.compile(
    r"\b(uk|u\.k\.|united kingdom|england|wales|scotland|northern ireland|companies house)\b"
)
_BARE_NUMBER_RE = re.compile(
    r"^(?:company\s+(?:number|no\.?|registration\s+number)\s*[:.\-\u2013]?\s*)?"
    r"([A-Z]{2}\d{6}|\d{8})$",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class _Name:
    display: str
    is_alias: bool
    full: str
    core: str


@dataclass(slots=True)
class _Entry:
    unique_id: str
    regime: str
    primary: str
    names: list[_Name] = field(default_factory=list)
    numbers: frozenset[str] = frozenset()


@dataclass(slots=True)
class _Index:
    entries: list[_Entry]
    list_published: str | None
    loaded_at: float
    stale: bool = False


def _now() -> datetime:
    return datetime.now(UTC)


def _strip_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _tokens(name: str) -> list[str]:
    """Lower-case, de-accent and tokenise a name, dropping legal forms.

    Collapses runs of single letters ("J.S.C." -> "jsc"), maps '&' to 'and'
    and removes legal suffixes and 'and' anywhere in the name.
    """
    text = _strip_accents(name).lower().replace("&", " and ")
    text = re.sub("['\u2019`]", "", text)
    raw = re.sub(r"[^a-z0-9]+", " ", text).split()

    merged: list[str] = []
    run: list[str] = []
    for tok in raw:
        if len(tok) == 1 and tok.isalpha():
            run.append(tok)
            continue
        if run:
            merged.append("".join(run))
            run = []
        merged.append(tok)
    if run:
        merged.append("".join(run))

    out: list[str] = []
    i = 0
    while i < len(merged):
        for phrase in _LEGAL_PHRASES:
            if tuple(merged[i : i + len(phrase)]) == phrase:
                i += len(phrase)
                break
        else:
            tok = merged[i]
            if tok not in _LEGAL_SUFFIXES and tok != "and":
                out.append(tok)
            i += 1
    return out


def normalise_name(name: str) -> tuple[str, str]:
    """Return ``(full, core)`` normalised forms of a company name.

    ``full`` is all remaining tokens sorted (word-order independent); ``core``
    is the same without generic words such as "trading" or "group". An empty
    ``core`` means the name has nothing distinctive to match on.

    Args:
        name: Raw company or entity name.

    Returns:
        Tuple of the full and core normalised strings.
    """
    toks = _tokens(name)
    full = " ".join(sorted(toks))
    core = " ".join(sorted(t for t in toks if t not in _GENERIC_WORDS))
    return full, core


def name_score(query: tuple[str, str], candidate: tuple[str, str]) -> float:
    """Score two normalised names between 0 and 1.

    The score is the mean of the core and full similarity ratios. If either
    core is empty the score is 0, so generic words alone never match. A core
    similarity below the threshold also caps the score below the threshold.

    Args:
        query: ``(full, core)`` of the searched name.
        candidate: ``(full, core)`` of a listed name.

    Returns:
        Similarity score in [0, 1], rounded to 3 decimals.
    """
    q_full, q_core = query
    c_full, c_core = candidate
    if not q_core or not c_core:
        return 0.0
    core = 1.0 if q_core == c_core else SequenceMatcher(None, q_core, c_core).ratio()
    full = 1.0 if q_full == c_full else SequenceMatcher(None, q_full, c_full).ratio()
    score = (core + full) / 2
    if core < MATCH_THRESHOLD:
        score = min(score, core)
    # An identical distinctive core is worth a human look even with extra generic words
    # ("X Trading Ltd" against listed "X"). Short cores are too common for this.
    if q_core == c_core and len(q_core) >= DISTINCTIVE_CORE_LENGTH:
        score = max(score, MATCH_THRESHOLD + 0.01)
    return round(score, 3)


def _normalise_number(number: str) -> str:
    cleaned = re.sub(r"\s+", "", number).upper()
    if cleaned.isdigit() and len(cleaned) < 8:
        cleaned = cleaned.zfill(8)
    return cleaned


def extract_uk_company_numbers(text: str) -> set[str]:
    """Extract likely Companies House numbers from a free-text registration field.

    The list's "Business registration number" field is free text mixing many
    countries and identifier types (OKPO, tax IDs, foreign BRNs). To stay
    conservative a number is only taken from a segment that either mentions
    the UK / Companies House (with no non-UK bracketed qualifier), or consists
    of nothing but the number, optionally prefixed "Company number".

    Args:
        text: Raw business registration number text.

    Returns:
        Set of 8-character upper-case candidate company numbers.
    """
    found: set[str] = set()
    for segment in re.split(r"[,;\n]|\s{2,}", text):
        seg = segment.strip()
        if not seg:
            continue
        bare = _BARE_NUMBER_RE.match(seg)
        if bare:
            found.add(bare.group(1).upper())
            continue
        if not _UK_HINT_RE.search(seg.lower()):
            continue
        parens = [p.strip().lower() for p in _PAREN_RE.findall(seg)]
        if any(p and not _UK_HINT_RE.search(p) for p in parens):
            continue
        found.update(_CH_NUMBER_RE.findall(seg.upper()))
    return found


def _parse_date(raw: str | None) -> str | None:
    if not raw:
        return None
    try:
        return datetime.strptime(raw.strip(), "%d/%m/%Y").strftime("%Y-%m-%d")
    except ValueError:
        return None


def _join_name(name_el: ET.Element) -> str:
    parts = [(name_el.findtext(f"Name{i}") or "").strip() for i in range(1, 7)]
    return " ".join(p for p in parts if p)


def parse_sanctions_xml(path: Path) -> tuple[list[_Entry], str | None]:
    """Stream-parse the UK Sanctions List XML, keeping ENTITY records only.

    Each ``Designation`` element is cleared once read, and the root is cleared
    too, so peak memory stays near the size of the kept index.

    Args:
        path: Path to the downloaded XML file.

    Returns:
        Tuple of entity entries and the publication date (YYYY-MM-DD or None).
    """
    entries: list[_Entry] = []
    published: str | None = None
    root: ET.Element | None = None
    for event, el in ET.iterparse(path, events=("start", "end")):
        if event == "start":
            if root is None:
                root = el
            continue
        if el.tag == "DateGenerated":
            published = _parse_date(el.text)
        elif el.tag == "Designation":
            if (el.findtext("IndividualEntityShip") or "").strip().lower() == "entity":
                entry = _entry_from_element(el)
                if entry is not None:
                    entries.append(entry)
            el.clear()
            if root is not None:
                root.clear()
    return entries, published


def _entry_from_element(el: ET.Element) -> _Entry | None:
    names: list[_Name] = []
    primary = ""
    seen: set[str] = set()
    for name_el in el.iter("Name"):
        display = _join_name(name_el)
        if not display or display in seen:
            continue
        seen.add(display)
        name_type = (name_el.findtext("NameType") or "").strip().lower()
        is_alias = name_type == "alias"
        if name_type == "primary name" and not primary:
            primary = display
        full, core = normalise_name(display)
        if full:
            names.append(_Name(display=display, is_alias=is_alias, full=full, core=core))
    if not names:
        return None
    numbers: set[str] = set()
    for brn in el.iter("BusinessRegistrationNumber"):
        numbers.update(extract_uk_company_numbers(brn.text or ""))
    return _Entry(
        unique_id=(el.findtext("UniqueID") or "").strip(),
        regime=(el.findtext("RegimeName") or "").strip(),
        primary=primary or names[0].display,
        names=names,
        numbers=frozenset(numbers),
    )


class SanctionsClient:
    """Screen company names against the official UK Sanctions List (entities only).

    The XML list is downloaded at most once per 24 hours and cached on disk.
    If a refresh fails, the stale copy is used and ``stale`` is set in the
    result data. Results are for human review only: a possible match is not a
    finding that a company is sanctioned.

    Args:
        transport: Optional httpx transport (for tests).
        cache_dir: Directory for the cached list. Defaults to a folder in the
            system temp directory.
    """

    def __init__(
        self,
        transport: httpx.AsyncBaseTransport | None = None,
        cache_dir: Path | None = None,
    ) -> None:
        self._client = httpx.AsyncClient(
            transport=transport,
            timeout=httpx.Timeout(60.0, connect=10.0),
            headers={"User-Agent": "CompanyLens/1.0"},
            follow_redirects=True,
        )
        self._cache_dir = cache_dir or Path(tempfile.gettempdir()) / "companylens-sanctions"
        self._index: _Index | None = None
        self._lock = asyncio.Lock()
        self._last_failure: float | None = None
        self._last_exc: Exception | None = None
        # One download per minute at most, burst of 2 (the list is fetched daily).
        self._limiter = RateLimiter(rate=1 / 60, capacity=2)
        self._results = InMemoryCache(ttl_seconds=3600)

    async def aclose(self) -> None:
        """Close the underlying HTTP client."""
        await self._client.aclose()

    async def __aenter__(self) -> SanctionsClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    @property
    def _list_path(self) -> Path:
        return self._cache_dir / _LIST_FILENAME

    def _disk_age(self) -> float | None:
        try:
            return time.time() - self._list_path.stat().st_mtime
        except OSError:
            return None

    async def _download(self) -> None:
        """Stream the XML list to a temp file, then atomically replace the cache."""
        await self._limiter.acquire()
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=self._cache_dir, suffix=".part")
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as fh:
                async with self._client.stream("GET", DOWNLOAD_URL) as resp:
                    if resp.status_code != 200:
                        raise RuntimeError(f"HTTP {resp.status_code} downloading sanctions list")
                    total = 0
                    async for chunk in resp.aiter_bytes():
                        total += len(chunk)
                        if total > MAX_DOWNLOAD_BYTES:
                            raise RuntimeError("Sanctions list download exceeded size limit")
                        fh.write(chunk)
            with tmp.open("rb") as fh:
                head = fh.read(512).lstrip(b"\xef\xbb\xbf \r\n\t")
            if not head.startswith(b"<"):
                raise RuntimeError("Sanctions list download is not XML")
            tmp.replace(self._list_path)
        finally:
            tmp.unlink(missing_ok=True)

    async def _load_from_disk(self, stale: bool) -> _Index:
        entries, published = await asyncio.to_thread(parse_sanctions_xml, self._list_path)
        if not entries:
            raise RuntimeError("Sanctions list parsed with no entity records")
        return _Index(entries=entries, list_published=published, loaded_at=time.time(), stale=stale)

    async def _get_index(self) -> _Index:
        """Return a fresh index, refreshing daily and falling back to stale data."""
        async with self._lock:
            now = time.time()
            if (
                self._index is not None
                and not self._index.stale
                and now - self._index.loaded_at < CACHE_TTL_SECONDS
            ):
                return self._index

            age = self._disk_age()
            if age is not None and age < CACHE_TTL_SECONDS:
                if self._index is None or self._index.stale:
                    self._index = await self._load_from_disk(stale=False)
                    self._index.loaded_at = now - age
                return self._index

            in_cooldown = (
                self._last_failure is not None
                and now - self._last_failure < FAILURE_COOLDOWN_SECONDS
            )
            if not in_cooldown:
                try:
                    await self._download()
                    self._index = await self._load_from_disk(stale=False)
                    self._last_failure = None
                    self._last_exc = None
                    return self._index
                except Exception as exc:
                    self._last_failure = now
                    self._last_exc = exc

            if self._index is not None:
                self._index.stale = True
                return self._index
            if self._disk_age() is not None:
                self._index = await self._load_from_disk(stale=True)
                return self._index
            raise self._last_exc or RuntimeError("Sanctions list unavailable")

    async def check(self, name: str, company_number: str | None = None) -> ToolResult:
        """Screen a company name (and optional company number) against the list.

        Only ENTITY designations (primary names, variations and aliases) are
        screened; individuals and ships are ignored.

        Args:
            name: Company name to screen. Must be an entity, not a person.
            company_number: Optional Companies House number for an exact
                number match against listed registration numbers.

        Returns:
            ToolResult with tool="check_sanctions". On failure ok=False with
            an error message; never raises.
        """
        args: dict[str, Any] = {"name": name, "company_number": company_number}
        try:
            index = await self._get_index()
            key = (
                TOOL_NAME,
                f"{index.loaded_at}|{index.stale}|{name}|{company_number or ''}",
            )
            cached = await self._results.get(key)
            if cached is not None:
                data: dict[str, Any] = dict(cached)
            else:
                data = await asyncio.to_thread(self._screen, index, name, company_number)
                await self._results.set(key, data)
            if not data["possible_match"] and not normalise_name(name)[0]:
                raise ValueError("name cannot be screened: nothing left after removing legal forms")
            return ToolResult(
                tool=TOOL_NAME,
                args=args,
                ok=True,
                data=data,
                source_url=SOURCE_URL,
                retrieved_at=_now(),
            )
        except Exception as exc:
            return ToolResult(
                tool=TOOL_NAME,
                args=args,
                ok=False,
                source_url=SOURCE_URL,
                retrieved_at=_now(),
                error=f"{type(exc).__name__}: {exc}",
            )

    @staticmethod
    def _screen(index: _Index, name: str, company_number: str | None) -> dict[str, Any]:
        query = normalise_name(name)
        number = _normalise_number(company_number) if company_number else None
        matches: list[dict[str, Any]] = []
        for entry in index.entries:
            if number and number in entry.numbers:
                matches.append(
                    {
                        "listed_name": entry.primary,
                        "matched_alias": None,
                        "score": 1.0,
                        "regime": entry.regime,
                        "unique_id": entry.unique_id,
                        "match_type": "number",
                    }
                )
                continue
            best: tuple[float, _Name] | None = None
            for cand in entry.names:
                # Short acronym aliases ("SIG", "NICO") collide with unrelated company names.
                if (
                    cand.display != entry.primary
                    and len(cand.core.replace(" ", "")) <= SHORT_ALIAS_LENGTH
                ):
                    continue
                if query[1] and cand.core:
                    quick = SequenceMatcher(None, query[1], cand.core).real_quick_ratio()
                    if quick < MATCH_THRESHOLD:
                        continue
                score = name_score(query, (cand.full, cand.core))
                if score >= MATCH_THRESHOLD and (best is None or score > best[0]):
                    best = (score, cand)
            if best is not None:
                score, cand = best
                matches.append(
                    {
                        "listed_name": entry.primary,
                        "matched_alias": cand.display if cand.display != entry.primary else None,
                        "score": score,
                        "regime": entry.regime,
                        "unique_id": entry.unique_id,
                        "match_type": "alias" if cand.is_alias else "name",
                    }
                )
        matches.sort(key=lambda m: (m["match_type"] != "number", -m["score"]))
        possible = bool(matches)
        return {
            "possible_match": possible,
            "matches": matches[:MAX_MATCHES],
            "threshold": MATCH_THRESHOLD,
            "list_published": index.list_published,
            "entries_screened": len(index.entries),
            "stale": index.stale,
            "note": NOTE_MATCH if possible else NOTE_NO_MATCH,
        }
