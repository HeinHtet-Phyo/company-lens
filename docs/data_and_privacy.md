# Data and privacy

**Sources:** Companies House public API, FCA Register API (disabled: no credentials; see below), GDELT DOC API (news; data from the GDELT Project, https://www.gdeltproject.org/), the Guardian Open Platform (news fallback, theguardian.com; developer key, non-commercial use), the UK Sanctions List (FCDO, Open Government Licence v3.0; entity records only, individuals are never loaded).

**What the tools return.** Company-level facts only. Officer data is reduced to counts (active directors, secretaries, resignations in 12 months). PSC data is reduced to counts, kinds and the names of *corporate* PSCs. Officers' and individual PSCs' names, dates of birth, nationality and residential or service addresses are never collected from Companies House, so they cannot appear in a report from that source. News headlines are passed through unfiltered and can name people. Company names, including corporate PSC names, can contain a person's name.

**Logs and traces.** `observability.redact` is applied to Langfuse trace inputs and outputs and to the app's log messages. It is a pattern filter (two capitalised words, emails, phone-like digit runs), not a reliable name detector; the main protection is that officer and individual PSC names are never collected. Tracebacks are not filtered. Access logs are off, so query strings are not logged by the server. Traces hold the query length, config and tool names.

**Eval data.** `eval/snapshots/snapshot.json` holds frozen tool outputs. Officer and individual PSC data is aggregate only. It can contain news headlines that name people and company names that include a person's name. Refusal test prompts contain fictional person names only.

**Keys.** Only in `.env` (git-ignored). Nothing prints key values.

**Not covered:** the FCA Register check is implemented but could not be verified against the live FCA API (no credentials during the build), so in every evaluation run it reported "credentials not configured" and rule R8 never fired.
