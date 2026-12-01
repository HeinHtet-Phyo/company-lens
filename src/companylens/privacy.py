"""What may leave the screen: individuals' names never go to a model, MCP client or snapshot.

The web report shows individual controllers' names (and any individual lender) as published
on the register. Everything else gets the output of :func:`model_safe`.
"""

from __future__ import annotations

import re
from typing import Any

_ORGANISATION = re.compile(
    r"\b(limited|ltd|plc|llp|lp|inc|incorporated|llc|gmbh|bank|bv|b\.v\.|n\.a\.?|sa|s\.a\.|ag|"
    r"company|co\.|corporation|corp|trust\w*|fund\w*|council|society|group|holdings|partners\w*|"
    r"capital|finance|secretary of state|agent|services|sarl|s\.a\.r\.l\.|pty|nv|as|oyj|ab|"
    r"authority|ministry|board|association|foundation|scheme|nominees)\b",
    re.I,
)
WITHHELD_PERSON = "individual (name withheld)"
WITHHELD_LENDER = "a lender (name withheld)"


def is_organisation(name: str) -> bool:
    """True when a name clearly belongs to an organisation. Unclear names count as people."""
    return bool(_ORGANISATION.search(name))


def model_safe(tool: str, data: dict[str, Any] | None) -> dict[str, Any] | None:
    """A copy of *data* without individuals' names or restricted content.

    Returns *data* itself when there is nothing to remove.
    """
    if not data:
        return data
    if data.get("llm_restricted"):
        return {
            "source": data.get("source"),
            "article_count": len(data.get("articles", [])),
            "scope": data.get("scope"),
            "note": "Headlines are shown to the user only and are not part of this evidence.",
        }
    if tool == "get_psc" and data.get("controllers"):
        controllers = [
            c if c.get("kind") != "individual" else {**c, "name": WITHHELD_PERSON}
            for c in data["controllers"]
        ]
        return {**data, "controllers": controllers}
    if tool == "get_charges" and data.get("outstanding_detail"):
        detail = [
            {
                **d,
                "persons_entitled": [
                    n if is_organisation(n) else WITHHELD_LENDER
                    for n in d.get("persons_entitled", [])
                ],
            }
            for d in data["outstanding_detail"]
        ]
        return {**data, "outstanding_detail": detail}
    return data
