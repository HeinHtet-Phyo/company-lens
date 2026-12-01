"""Lender names: address stripping and the organisation-or-person test (synthetic names only)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from companylens.clients.companies_house import _name_only
from companylens.privacy import WITHHELD_LENDER, is_organisation, model_safe

SNAPSHOT = Path(__file__).resolve().parents[2] / "eval" / "snapshots" / "snapshot.json"


@pytest.mark.parametrize(
    ("entry", "name"),
    [
        # An individual's home address never survives.
        ("Jane Example, 4 Acacia Road, Leeds", "Jane Example"),
        ("Jane Example of 4 Acacia Road", "Jane Example"),
        ("Jane Example 4 Acacia Road", "Jane Example"),
        ("Jane Example, The Old Rectory, Leeds", "Jane Example"),
        ("Jane Example (4 Acacia Road) Leeds", "Jane Example"),
        ("Jane Example of Flat 2 Acacia Court", "Jane Example"),
        ("Jane Example Flat 2 Acacia Court", "Jane Example"),
        ("Jane Example Acacia Road Leeds LS1 1AA", "Jane Example"),
        ("Jane Example LS1 1AA", "Jane Example"),
        ("Jane Example 4 Company Lane Leeds", "Jane Example"),
        ("Jane Example c/o Example Services Limited", "Jane Example"),
        ("Mr Joe Example and Mrs Joan Example, 4 Acacia Road", "Mr Joe Example and Mrs Joan Example"),
        # "(UK)", "(Jersey)", "(No. 2)" and numbers in a company name stay.
        ("Exampleton (UK) PLC", "Exampleton (UK) PLC"),
        ("Exampleton Equipment Finance (UK) Limited", "Exampleton Equipment Finance (UK) Limited"),
        ("Exampleton Equipment Finance (UK) Limited, 21 Some Road, Worthing BN11 2BW",
         "Exampleton Equipment Finance (UK) Limited"),
        ("Exa 128 Limited", "Exa 128 Limited"),
        ("Example Holdings (No. 2) Limited", "Example Holdings (No. 2) Limited"),
        ("Example (Jersey) Limited, 3 Esplanade, St Helier JE1 1AA", "Example (Jersey) Limited"),
        ("Example 2 Limited as Security Trustee", "Example 2 Limited as Security Trustee"),
        ("TSG9 a Example Holdings", "TSG9 a Example Holdings"),
        # Recognisable address starts after an organisation.
        ("Example Trust Corporation Limited, 45 Hill, London", "Example Trust Corporation Limited"),
        ("Example Bank PLC 1 Example Place London E14 5HP", "Example Bank PLC"),
        ("Example Bank PLC whose registered office is at 1 Example Street", "Example Bank PLC"),
        ("Example Bank PLC; Other Example Bank PLC", "Example Bank PLC"),
        ("Example Limited (Company Number 01234567)", "Example Limited"),
        ("Example Lux S.À R.L. with Its Registered Office at 3 Rue Example", "Example Lux S.À R.L."),
        ("Example Bank of Somewhere, N.A., 100 Example Street", "Example Bank of Somewhere, N.A."),
        ("Example Capital LLC, a Delaware company", "Example Capital LLC"),
        ("Example Bank PLC as Security Agent", "Example Bank PLC as Security Agent"),
        ("The Governor and Company of the Bank of England",
         "The Governor and Company of the Bank of England"),
    ],
)  # fmt: skip
def test_name_only_keeps_the_name_and_drops_any_address(entry: str, name: str) -> None:
    assert _name_only(entry) == name


@pytest.mark.parametrize(
    "name",
    [
        "Exampleton (UK) PLC",
        "Exa 128 Limited",
        "Exampleton Equipment Finance (UK) Limited",
        "Example Holdings S.A.",
        "Example Clearing Bank N.V",
        "Example Holdings D.A.C. as Security Trustee",
        "Example Lux S.À R.L.",
        "Example Bank of Somewhere, N.A.",
        "Example Credit Ag",
        "Example Family Co Pty. LTD.",
        "Example Trustee Services Limited",
        "Example Bank PLC as Trustee for the Secured Parties",
        "Example Trustee Company Limited for Itself and Each of the Secured Creditors",
        "The Governor and Company of the Bank of Exampleland",
        "State Bank of Exampleland",
        "The Bank of Example City",
        "Secretary of State for Business and Trade",
        "Exampleton City Council",
        "Exampleton Building Society",
        "Example Savings Fund Society",
        "Example Equipment Finance",
        "The Security Trustee",
        "TSG9 a Example Holdings",
        "Morgan Example & Co International PLC",
        "Hsbc Invoice Finance",
        "Umb Bank",
        "Wilmington Trust",
    ],
)
def test_organisations(name: str) -> None:
    assert is_organisation(name)


@pytest.mark.parametrize(
    "name",
    [
        "Jane Example",
        "John Example and Jane Example as Trustees of the Example Pension Scheme",
        "John Example As Trustee Of The Example Family Trust",
        "John Example (Trustee)",
        "The Trustees of the Example Pension Scheme",
        "Executors of Jane Example",
        "Mr John Group",
        "Mrs Jane Example",
        "Dr Jane Example",
        "Sarah Bank",
        "Jane Capital",
        "Peter De Sa",
        "Min Ab",
        "Jane Example Holdings",
        "Example AS",
        "a lender (name withheld)",
        "",
    ],
)
def test_people_and_unclear_names(name: str) -> None:
    assert not is_organisation(name)


def test_individual_lenders_never_reach_a_model() -> None:
    data = {
        "outstanding_detail": [
            {
                "created_on": "2024-01-01",
                "persons_entitled": [
                    _name_only("Jane Example, 4 Acacia Road, Leeds"),
                    _name_only("John Example and Jane Example as Trustees of the Example Scheme"),
                    _name_only("Exampleton (UK) PLC, 1 Example Place, London"),
                ],
            }
        ]
    }
    safe = model_safe("get_charges", data)
    assert safe is not None
    assert safe["outstanding_detail"][0]["persons_entitled"] == [
        WITHHELD_LENDER,
        WITHHELD_LENDER,
        "Exampleton (UK) PLC",
    ]


@pytest.mark.skipif(not SNAPSHOT.exists(), reason="eval snapshot not present")
def test_snapshot_lenders_stay_organisations() -> None:
    snap = json.loads(SNAPSHOT.read_text())
    names = {
        n
        for key, value in snap.items()
        if key.startswith("get_charges") and value.get("data")
        for charge in value["data"].get("outstanding_detail", [])
        for n in charge.get("persons_entitled", [])
    }
    assert names
    assert {n for n in names if not is_organisation(n)} <= {WITHHELD_LENDER}
    assert all(_name_only(n) == n for n in names if n != WITHHELD_LENDER)
