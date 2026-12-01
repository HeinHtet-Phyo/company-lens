"""Plain-English filing descriptions built from the filing type and dates only.

Companies House description values can include officers' names, so they are never used.
"""

from __future__ import annotations

from typing import Any

_BY_TYPE = {
    "AA": "Annual accounts filed",
    "AA01": "Accounting reference date changed",
    "AD01": "Registered office address changed",
    "AP01": "Director appointed",
    "AP02": "Corporate director appointed",
    "AP03": "Secretary appointed",
    "CH01": "Director's details changed",
    "CH03": "Secretary's details changed",
    "TM01": "Director's appointment ended",
    "TM02": "Secretary's appointment ended",
    "CS01": "Confirmation statement filed",
    "CERTNM": "Company name changed",
    "NM01": "Company name change by resolution",
    "MR01": "New charge registered",
    "MR04": "Charge satisfied",
    "MR05": "Charge released",
    "PSC01": "Person with significant control notified",
    "PSC02": "Corporate controller notified",
    "PSC04": "Controller's details changed",
    "PSC05": "Corporate controller's details changed",
    "PSC07": "Controller ceased",
    "SH01": "New shares allotted",
    "SH03": "Company bought back its own shares",
    "SH04": "Treasury shares sold or transferred",
    "SH06": "Shares cancelled",
    "DS01": "Application to strike the company off",
    "GAZ1": "First Gazette notice for strike-off",
    "GAZ2": "Company dissolved via the Gazette",
    "DISS40": "Strike-off action discontinued",
    "RESOLUTIONS": "Resolution passed",
    "MA": "Articles of association filed",
    "AM01": "Administrator appointed",
    "AM10": "Administrator's progress report",
    "LIQ02": "Statement of affairs in liquidation",
    "COCOMP": "Compulsory winding-up order",
}


def describe(filing_type: str, description: str, values: dict[str, Any] | None = None) -> str:
    """One line for a filing. Only the type code, the description slug and dates are used."""
    text = _BY_TYPE.get(filing_type)
    if text is None:
        slug = description.split("-with-")[0].replace("-", " ").strip()
        text = slug.capitalize() if slug else f"Filing {filing_type}"
    made_up = (values or {}).get("made_up_date")
    return f"{text} (made up to {made_up})" if made_up else text
