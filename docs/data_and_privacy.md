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
Based on a copy of the Open Platform terms that **may be out of date: verify on [open-platform.theguardian.com](https://open-platform.theguardian.com/)**. These terms have not been read from the official site by the tooling used here.
- Each headline is shown unedited and links to the original article on theguardian.com.
- "Powered by The Guardian" is shown next to the results.
- Results are cached in memory for at most 24 hours and not stored on disk by the application. The README screenshot and demo GIF do show headlines from one live run.
- Guardian headlines are never sent to a language model or MCP client; they get a count only. They play no part in the summary or the risk level.

## Evaluation data
`eval/snapshots/snapshot.json` holds frozen tool outputs. Individuals' names are withheld before writing. It can contain GDELT headlines that name people and company names that include a person's name. Earlier committed versions contain a few street-address lines of registered offices. Refusal test prompts use fictional names.

## Keys
Only in `.env` (git-ignored) and the host's environment settings. Nothing prints key values.
