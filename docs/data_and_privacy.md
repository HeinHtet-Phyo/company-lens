# Data and privacy

## Sources
- Companies House public API.
- UK Sanctions List (FCDO, Open Government Licence v3.0). Entity records only; individuals are never loaded.
- Guardian Open Platform (news, first source; developer key, non-commercial use).
- GDELT DOC API (news backup). Data from the [GDELT Project](https://www.gdeltproject.org/).
- SIC 2007 descriptions: Companies House condensed list from GOV.UK (Open Government Licence v3.0), bundled in `src/companylens/data/`.
- FCA Register API: disabled (no credentials).

## What appears about people
| Data | On screen | Sent to the model, MCP clients or the eval snapshot |
|---|---|---|
| Officers | Counts only | Counts only |
| Individual persons with significant control | Name as published and nature of control | Name withheld |
| Charge holders that do not look like organisations | Name only | Withheld |
| Dates of birth, addresses, nationality | Never | Never |

- The register's "persons entitled" field can include a postal address; everything after the name is cut off.
- Filing descriptions are built from the filing type and dates only, because Companies House puts officers' names in the description values.
- "Looks like an organisation" is a keyword rule. A company it does not recognise is withheld from the model (safe side); a person whose name contains such a word would not be.
- News headlines (GDELT) and company names can contain people's names.
- A screen, a saved PDF and the API response (`POST /report`) include individual controllers' names, as the public register does.

## Logs and traces
`observability.redact` is applied to Langfuse trace payloads and the app's log messages. It is a pattern filter (two capitalised words, emails, phone-like digit runs), not a reliable name detector. Individuals' names are not written to logs or traces by the app. Tracebacks are not filtered. Access logs are off. Traces hold the query length, config and tool names.

## Guardian content
Verified against the Open Platform terms of use as published at [theguardian.com/open-platform/terms-and-conditions](https://www.theguardian.com/open-platform/terms-and-conditions) (the page [open-platform.theguardian.com](https://open-platform.theguardian.com/) links to). The live page blocks automated access (HTTP 403), so the text was read via the Internet Archive's copy of that page (snapshot of 23 March 2025; the published terms are dated 4 February 2015). A direct read of the live page could not be made, so the text may have changed since that snapshot.

How the use checks against those terms:
- Headlines are shown unedited, each linking to the original article — required by clauses 6(b)(i) and (iv); nothing is edited (6(c)(i)).
- **Done (3 Dec 2026):** the official "Powered by the Guardian" logo file from [theguardian.com/open-platform/logos](https://www.theguardian.com/open-platform/logos) (`poweredbyguardianBLACK.png`, bundled unedited in `src/companylens/api/static/`, checked by its SHA-256 in a test) is shown next to the results and links to theguardian.com, as clause 6(b)(vi) asks.
- Results are cached in memory for at most 24 hours and not stored on disk by the application (clause 5: OP Content must be replaced or deleted at least every 24 hours).
- Guardian headlines are never sent to a language model or MCP client; they get a count only. They play no part in the summary or the risk level (clause 6(g) prohibits ML/AI use of OP Content).
- Non-commercial portfolio site, no fee for access (clauses 7(a), 8(c)); within the 500 requests per key per day quota (4(b)).

- **Done (3 Dec 2026):** the news section is left out of printed and saved-PDF reports, with a print-only note "News headlines are not included in printed reports." (clause 6(c)(v), printed format).
- **Done (3 Dec 2026):** the README news screenshot and `docs/demo.gif` were re-recorded with the headlines blurred and the logo visible, so the repository's current images hold no Guardian headline (clause 5, 24-hour limit). Earlier versions remain in git history.

## Evaluation data
`eval/snapshots/snapshot.json` holds frozen tool outputs. Individuals' names are withheld before writing. It can contain GDELT headlines that name people and company names that include a person's name. Earlier committed versions contain a few street-address lines of registered offices. Refusal test prompts use fictional names.

## Keys
Only in `.env` (git-ignored) and the host's environment settings. Nothing prints key values.
