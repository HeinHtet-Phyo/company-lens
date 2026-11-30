"""Unit tests for the UK Sanctions List screening client (offline, fixtures only)."""

from __future__ import annotations

import os
import time
from pathlib import Path

import httpx
import pytest

from companylens.clients import sanctions as sanctions_mod
from companylens.clients.sanctions import (
    DOWNLOAD_URL,
    MATCH_THRESHOLD,
    NOTE_MATCH,
    NOTE_NO_MATCH,
    SOURCE_URL,
    SanctionsClient,
    extract_uk_company_numbers,
    name_score,
    normalise_name,
)

FIXTURE = Path(__file__).parent.parent / "fixtures" / "sanctions_sample.xml"
FIXTURE_BYTES = FIXTURE.read_bytes()
FIXTURE_ENTITIES = 10

# Synthetic individual record (fictional name) appended to the fixture to prove
# individuals are never screened. Not real personal data.
_INDIVIDUAL = b"""  <Designation>
    <UniqueID>TST0001</UniqueID>
    <Names>
      <Name>
        <Name1>Fictional</Name1>
        <Name6>Example Person</Name6>
        <NameType>Primary Name</NameType>
      </Name>
    </Names>
    <RegimeName>Test Regime</RegimeName>
    <IndividualEntityShip>Individual</IndividualEntityShip>
  </Designation>
  <Designation>
    <UniqueID>TST0002</UniqueID>
    <Names>
      <Name>
        <Name6>Example Vessel Star</Name6>
        <NameType>Primary Name</NameType>
      </Name>
    </Names>
    <RegimeName>Test Regime</RegimeName>
    <IndividualEntityShip>Ship</IndividualEntityShip>
  </Designation>
</Designations>
"""
WITH_INDIVIDUAL = FIXTURE_BYTES.replace(b"</Designations>\n", _INDIVIDUAL)


class _Server:
    """Mock transport handler that counts requests and can be made to fail."""

    def __init__(self, body: bytes = FIXTURE_BYTES) -> None:
        self.body = body
        self.calls = 0
        self.fail = False
        self.user_agents: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls += 1
        self.user_agents.append(request.headers.get("user-agent", ""))
        assert str(request.url) == DOWNLOAD_URL
        if self.fail:
            return httpx.Response(503, text="unavailable")
        return httpx.Response(200, content=self.body, headers={"content-type": "text/xml"})


def _client(server: _Server, tmp_path: Path) -> SanctionsClient:
    return SanctionsClient(transport=httpx.MockTransport(server), cache_dir=tmp_path)


def _age_cache(tmp_path: Path, seconds: float) -> None:
    path = tmp_path / "UK-Sanctions-List.xml"
    old = time.time() - seconds
    os.utime(path, (old, old))


# --- normalisation / scoring -------------------------------------------------


def test_normalise_suffixes_punctuation_and_order() -> None:
    assert normalise_name("BNK (UK) Ltd") == normalise_name("bnk uk limited")
    assert normalise_name("Rossiya Bank PJSC")[0] == normalise_name("Bank Rossiya")[0]
    assert normalise_name("J.S.C. Belaruskali")[1] == "belaruskali"
    assert normalise_name('Open Joint Stock Company  "Belaruskali"')[1] == "belaruskali"
    assert normalise_name("OOO Ruchservomotor")[1] == "ruchservomotor"
    assert normalise_name("Société Générale")[0] == "generale societe"
    assert normalise_name("Chang An Shipping & Technology") == normalise_name(
        "CHANG AN SHIPPING AND TECHNOLOGY"
    )


def test_generic_words_alone_score_zero() -> None:
    generic = normalise_name("International Trading Group Holdings Ltd")
    assert generic[1] == ""
    assert name_score(generic, normalise_name("Global Trading Group")) == 0.0
    assert name_score(generic, generic) == 0.0


def test_similar_core_with_different_full_name_below_threshold() -> None:
    score = name_score(normalise_name("Acme Logistics Ltd"), normalise_name("Acme Holdings"))
    assert score < MATCH_THRESHOLD


def test_extract_uk_company_numbers_is_conservative() -> None:
    assert extract_uk_company_numbers("UK Company no. 06527449") == {"06527449"}
    assert extract_uk_company_numbers("Company number 03503060 ") == {"03503060"}
    assert extract_uk_company_numbers("04218020") == {"04218020"}
    assert "OE019729" in extract_uk_company_numbers(
        "Switzerland UID Number - CHE-109.711.148   UK Company Number - OE019729"
    )
    assert extract_uk_company_numbers("Business Registration Number 14850239 (Estonia)") == set()
    assert extract_uk_company_numbers("OKPO: 27231453 SWIFT: RINBKG22") == set()
    assert extract_uk_company_numbers("BRN: 53568083") == set()
    assert extract_uk_company_numbers("00021503 (KH) ") == set()
    assert (
        extract_uk_company_numbers("1000334551/00070350/L001 (Tax identification number)") == set()
    )


# --- client behaviour ---------------------------------------------------------


async def test_exact_primary_name_match(tmp_path: Path) -> None:
    server = _Server()
    client = _client(server, tmp_path)
    result = await client.check("Media Land LLC")
    await client.aclose()

    assert result.ok, result.error
    assert result.tool == "check_sanctions"
    assert result.source_url == SOURCE_URL
    data = result.data
    assert data is not None
    assert data["possible_match"] is True
    assert data["note"] == NOTE_MATCH
    assert data["threshold"] == MATCH_THRESHOLD
    assert data["list_published"] == "2026-11-26"
    assert data["entries_screened"] == FIXTURE_ENTITIES
    assert data["stale"] is False
    m = data["matches"][0]
    assert set(m) == {"listed_name", "matched_alias", "score", "regime", "unique_id", "match_type"}
    assert m["unique_id"] == "CYB0098"
    assert m["listed_name"] == "Media Land LLC"
    assert m["matched_alias"] is None
    assert m["match_type"] == "name"
    assert m["score"] == 1.0
    assert "Cyber" in m["regime"]
    assert server.user_agents == ["CompanyLens/1.0"]


async def test_alias_match(tmp_path: Path) -> None:
    client = _client(_Server(), tmp_path)
    result = await client.check("Combat 18")
    await client.aclose()

    assert result.data is not None
    m = result.data["matches"][0]
    assert m["unique_id"] == "CTD0006"
    assert m["listed_name"] == "Blood and Honour"
    assert m["matched_alias"] == "Combat 18"
    assert m["match_type"] == "alias"


@pytest.mark.parametrize(
    ("query", "uid"),
    [
        ("BNK UK LIMITED", "BEL0107"),
        ("bnk (u.k.) ltd.", "BEL0107"),
        ("Belaruskali OAO", "BEL0111"),
        ("JSC Belaruskali", "BEL0111"),
        ("Ruchservomotor OOO", "BEL0165"),
        ("Naftiran Intertrade Co. Limited", "INU0315"),
        ("Chang An Shipping and Technology", "CHANG"),
        ("Technology & Shipping, Chang An", "CHANG"),
        ("Garantex Europe OÜ", "RUS1421"),
        ("Medialand", "CYB0098"),
        ("Media-Land, L.L.C.", "CYB0098"),
    ],
)
async def test_suffix_punctuation_and_order_variants(tmp_path: Path, query: str, uid: str) -> None:
    client = _client(_Server(), tmp_path)
    result = await client.check(query)
    await client.aclose()

    assert result.data is not None
    assert result.data["possible_match"] is True, query
    ids = [m["unique_id"] for m in result.data["matches"]]
    if uid == "CHANG":
        assert ids[0] == "DPR0128"
    else:
        assert ids[0] == uid


@pytest.mark.parametrize(
    "query",
    [
        "Media Lane Ltd",
        "Social Media Land Holdings",
        "Belarus Trading Ltd",
        "BNK Logistics UK Ltd",
        "Blood Orange Ltd",
        "International Trading Group Ltd",
        "Global Holdings Limited",
        "Tesco PLC",
        "Bank Melli Insurance Company",
        "Example Person",
        "Fictional Example Person",
        "Example Vessel Star",
    ],
)
async def test_similar_but_different_names_do_not_match(tmp_path: Path, query: str) -> None:
    client = _client(_Server(WITH_INDIVIDUAL), tmp_path)
    result = await client.check(query)
    await client.aclose()

    assert result.ok, result.error
    assert result.data is not None
    assert result.data["possible_match"] is False, result.data["matches"]
    assert result.data["matches"] == []
    assert result.data["note"] == NOTE_NO_MATCH


async def test_individuals_and_ships_ignored(tmp_path: Path) -> None:
    client = _client(_Server(WITH_INDIVIDUAL), tmp_path)
    result = await client.check("Fictional Example Person")
    await client.aclose()

    assert result.data is not None
    assert result.data["entries_screened"] == FIXTURE_ENTITIES
    assert result.data["possible_match"] is False


async def test_company_number_exact_match(tmp_path: Path) -> None:
    client = _client(_Server(), tmp_path)
    result = await client.check("Some Unrelated Name Ltd", company_number="6527449")
    foreign = await client.check("Some Unrelated Name Ltd", company_number="14850239")
    await client.aclose()

    assert result.data is not None
    m = result.data["matches"][0]
    assert m["match_type"] == "number"
    assert m["unique_id"] == "BEL0107"
    assert m["score"] == 1.0
    assert result.data["possible_match"] is True
    assert foreign.data is not None
    assert foreign.data["possible_match"] is False


async def test_cache_reused_across_calls_and_clients(tmp_path: Path) -> None:
    server = _Server()
    client = _client(server, tmp_path)
    await client.check("Media Land")
    await client.check("Combat 18")
    await client.aclose()
    assert server.calls == 1

    # New client, same cache dir: uses the disk copy (< 24h old), no download.
    server2 = _Server()
    client2 = _client(server2, tmp_path)
    result = await client2.check("Media Land")
    await client2.aclose()
    assert server2.calls == 0
    assert result.data is not None and result.data["possible_match"] is True


async def test_refresh_after_24_hours(tmp_path: Path) -> None:
    client = _client(_Server(), tmp_path)
    await client.check("Media Land")
    await client.aclose()
    _age_cache(tmp_path, 25 * 3600)

    server = _Server()
    client2 = _client(server, tmp_path)
    result = await client2.check("Media Land")
    await client2.aclose()
    assert server.calls == 1
    assert result.data is not None and result.data["stale"] is False


async def test_download_failure_without_cache_returns_error(tmp_path: Path) -> None:
    server = _Server()
    server.fail = True
    client = _client(server, tmp_path)
    result = await client.check("Media Land")
    await client.aclose()

    assert result.ok is False
    assert result.data is None
    assert result.error is not None and "503" in result.error
    assert result.tool == "check_sanctions"


async def test_network_error_returns_error(tmp_path: Path) -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    client = SanctionsClient(transport=httpx.MockTransport(boom), cache_dir=tmp_path)
    result = await client.check("Media Land")
    await client.aclose()
    assert result.ok is False
    assert result.error is not None and result.error.startswith("ConnectError")


async def test_download_failure_uses_stale_copy(tmp_path: Path) -> None:
    client = _client(_Server(), tmp_path)
    await client.check("Media Land")
    await client.aclose()
    _age_cache(tmp_path, 30 * 3600)

    server = _Server()
    server.fail = True
    client2 = _client(server, tmp_path)
    result = await client2.check("Media Land")
    again = await client2.check("Combat 18")
    await client2.aclose()

    assert result.ok, result.error
    assert result.data is not None
    assert result.data["stale"] is True
    assert result.data["possible_match"] is True
    # Failure cooldown: no immediate retry storm on the second call.
    assert server.calls == 1
    assert again.data is not None and again.data["stale"] is True


async def test_in_memory_stale_index_after_failed_refresh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = _Server()
    client = _client(server, tmp_path)
    await client.check("Media Land")
    _age_cache(tmp_path, 30 * 3600)
    monkeypatch.setattr(sanctions_mod, "CACHE_TTL_SECONDS", 0)
    server.fail = True
    result = await client.check("Media Land")
    await client.aclose()

    assert result.ok
    assert result.data is not None and result.data["stale"] is True


async def test_non_xml_download_rejected(tmp_path: Path) -> None:
    client = _client(_Server(b"PK\x03\x04 not xml"), tmp_path)
    result = await client.check("Media Land")
    await client.aclose()
    assert result.ok is False
    assert not (tmp_path / "UK-Sanctions-List.xml").exists()


async def test_matches_capped_at_five(tmp_path: Path) -> None:
    designation = (
        b"  <Designation><UniqueID>DUP%d</UniqueID><Names><Name><Name6>Zorbex Widgets</Name6>"
        b"<NameType>Primary Name</NameType></Name></Names><RegimeName>Test</RegimeName>"
        b"<IndividualEntityShip>Entity</IndividualEntityShip></Designation>\n"
    )
    extra = b"".join(designation % i for i in range(8))
    body = FIXTURE_BYTES.replace(b"</Designations>", extra + b"</Designations>")
    client = _client(_Server(body), tmp_path)
    result = await client.check("Zorbex Widgets Ltd")
    await client.aclose()
    assert result.data is not None
    assert result.data["possible_match"] is True
    assert len(result.data["matches"]) == 5


async def test_fixture_has_no_personal_fields() -> None:
    text = FIXTURE_BYTES.decode()
    for tag in ("<Address", "<DOB", "<Nationalit", "<Passport", "<Individual>", "<Email", "<Phone"):
        assert tag not in text
    assert "<IndividualEntityShip>Individual" not in text
    assert "<IndividualEntityShip>Ship" not in text


def test_identical_distinctive_core_matches_despite_extra_generic_words() -> None:
    from companylens.clients.sanctions import MATCH_THRESHOLD, name_score, normalise_name

    listed = normalise_name("Media Land LLC")
    assert name_score(normalise_name("Media Land Services Ltd"), listed) >= MATCH_THRESHOLD
    assert name_score(normalise_name("Medialand Group Ltd"), listed) < MATCH_THRESHOLD


def test_short_acronym_alias_does_not_match_by_name() -> None:
    from companylens.clients.sanctions import _Entry, _Index, _Name, normalise_name

    def name(text: str, alias: bool) -> _Name:
        full, core = normalise_name(text)
        return _Name(text, alias, full, core)

    entry = _Entry("X1", "r", "Special Industries Group", [name("SIG", False)])
    index = _Index([entry], "2026-11-26", 0.0)
    assert SanctionsClient._screen(index, "SIG PLC", None)["possible_match"] is False
