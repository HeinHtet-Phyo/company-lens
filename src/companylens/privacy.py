"""What may leave the screen: individuals' names never go to a model, MCP client or snapshot.

The web report shows individual controllers' names (and any individual lender) as published
on the register. Everything else gets the output of :func:`model_safe`.
"""

from __future__ import annotations

import re
from typing import Any

# A name counts as an organisation only on positive evidence: a legal-form suffix, a clearly
# institutional pattern or a known lender. Anything else (including "Sarah Bank" or
# "John Smith as Trustee of ...") is treated as a person.

# Legal forms that are never part of a personal name. Tokens are compared without dots.
LEGAL_SUFFIXES = frozenset(
    {
        "limited", "ltd", "plc", "llp", "llc", "lllp", "inc", "incorporated", "corporation",
        "corp", "company", "gmbh", "mbh", "bv", "nv", "na", "sarl", "sàrl", "pty", "dac", "cic",
        "ulc", "uc", "spa", "srl", "sas", "kgaa", "asa", "aps", "oyj", "lp", "sca",
        "bhd", "pte", "kk", "sl", "sau", "ltda", "cv", "scs",
    }
)  # fmt: skip
# Legal forms that are also common name parts ("Peter De Sa"): written with dots ("S.A.")
# they count on their own, otherwise only next to an institutional word ("Credit Suisse Ag").
_AMBIGUOUS_SUFFIXES = frozenset({"sa", "ag", "ab", "as", "se", "oy", "co", "kg", "nl"})
_INSTITUTIONAL_WORDS = frozenset(
    {
        "bank", "banking", "bancorp", "banque", "banca", "banco", "capital", "finance",
        "financial", "credit", "trust", "trustee", "trustees", "assurance", "insurance",
        "securities", "investments", "investment", "holdings", "holding", "group", "fund",
        "funding", "leasing", "mortgage", "mortgages", "partners", "services", "nominees",
        "corporate", "commercial", "equipment", "invoice", "factoring", "asset", "assets",
        "management", "savings", "clearing", "society", "lending", "loans", "ventures",
        "properties", "property", "international", "global", "europe", "industries",
        "enterprises", "solutions", "agency", "association", "estates", "developments",
    }
)  # fmt: skip
# Lenders and trustees whose names carry no legal suffix on the register.
_KNOWN_LENDERS = frozenset(
    {
        "hsbc", "umb", "wilmington", "barclays", "lloyds", "natwest", "santander", "rbs", "tsb",
        "nationwide", "aldermore", "shawbrook", "investec", "coutts", "handelsbanken", "abn",
        "rabobank", "bnp", "citibank", "citicorp", "jpmorgan", "glas", "intertrust", "bny",
        "ubs", "mufg", "mizuho", "smbc", "aib", "danske", "nordea", "clydesdale", "oaknorth",
        "allica", "cynergy", "triodos", "bibby", "lombard", "unicredit", "natixis",
        "kroll", "computershare", "citi", "nedbank", "standard chartered", "wells fargo",
        "close brothers", "deutsche bank", "credit suisse", "goldman sachs", "morgan stanley",
        "state street", "bank of america", "royal bank", "law debenture", "metro bank",
    }
)  # fmt: skip
_INSTITUTIONAL = re.compile(
    r"^(?:the\s+)?governor\s+and\s+company\b|\bbank\s+of\s+\w|^(?:the\s+)?secretary\s+of\s+state\b"
    r"|^(?:the\s+)?(?:lords?\s+)?commissioners\b|\b(?:council|university|college|ministry|"
    r"department|government|borough|authority|commission|nhs|hmrc|diocese|charity|"
    r"foundation|institute|building\s+society|friendly\s+society)\b|&\s*co\b|\bco-operative\b",
    re.I,
)
# Titles and estates mark a person even when an institutional word follows ("Mr John Group").
_PERSONAL_START = re.compile(
    r"^(?:the\s+)?(?:(?:mr|mrs|ms|miss|mx|dr|prof|professor|sir|dame|lady|lord|rev|revd|"
    r"reverend|hon|honourable|rt\.?\s+hon|right\s+hon\w*|late)\b|(?:executors?|"
    r"personal\s+representatives?|trustees?|estate|administrators?)\s+of\b)",
    re.I,
)
# Role wording after a name: "X as Trustee of ...", "X for itself and ...". Only X is judged.
_ROLE = re.compile(
    r"\s+(?:as|acting\s+as|for\s+itself|for\s+and\s+on\s+behalf|on\s+behalf|"
    r"not\s+in\s+its\s+individual|in\s+its\s+capacity)\s+\S.*$",
    re.I,
)
_TOKEN = re.compile(r"[\w.'&/-]+")
# Multi-word legal forms, folded to one token before the name is judged.
_LUX_SARL = re.compile(r"\bs\.?\s?[aà]\.?\s*r\.?\s?l\b\.?", re.I)
WITHHELD_PERSON = "individual (name withheld)"
WITHHELD_LENDER = "a lender (name withheld)"


def is_legal_suffix(token: str) -> bool:
    """True when *token* is a legal form ("Limited", "PLC", "N.V.") on its own.

    Short forms that are also name parts ("Sa", "Ag") only count when written with dots.
    """
    bare = token.strip(".,;:()").lower()
    plain = bare.replace(".", "")
    if plain in LEGAL_SUFFIXES:
        return True
    return "." in bare and plain in _AMBIGUOUS_SUFFIXES


def is_organisation(name: str) -> bool:
    """True when a name clearly belongs to an organisation. Unclear names count as people.

    Evidence is a legal-form suffix, an institutional pattern ("Bank of X", "Governor and
    Company", "X Council") or a known lender. Titled names, "X and Y as trustees" and short
    personal-looking names ("Sarah Bank", "Peter De Sa") are people.
    """
    head = _LUX_SARL.sub("sarl", _ROLE.sub("", " ".join(name.split())))
    head = head.replace("(", " ").replace(")", " ").strip(" ,;:.-")
    if not head or _PERSONAL_START.match(head):
        return False
    lower = head.lower()
    tokens = _TOKEN.findall(lower)
    if not tokens:
        return False
    if _INSTITUTIONAL.search(lower) or any(is_legal_suffix(t) for t in tokens[1:]):
        return True
    words = [t.strip(".,'") for t in tokens]
    institutional = sum(w in _INSTITUTIONAL_WORDS for w in words)
    known = any(w in _KNOWN_LENDERS for w in words) or any(
        " " in k and re.search(rf"\b{k}\b", lower) for k in _KNOWN_LENDERS
    )
    if known or institutional >= 2:
        return True
    if words[-1].replace(".", "") in _AMBIGUOUS_SUFFIXES and len(words) > 1:
        return institutional >= 1
    # "The Security Trustee", "TSG7 Holdings": no personal name starts with "the" or has a
    # letters-and-digits token.
    alnum = any(re.search(r"[a-z]", w) and re.search(r"\d", w) for w in words)
    return institutional >= 1 and (words[0] == "the" or alnum)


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
