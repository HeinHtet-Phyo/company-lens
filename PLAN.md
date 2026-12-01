# CompanyLens — Plan and status

**Last updated:** 2026-12-01 · **Branch:** main · **Live:** https://companylens-j7zl.onrender.com
**Spend:** about £3.82 estimated (`eval/results/spend.json`); Nebius budget $15.

Read this and CLAUDE.md first after any compaction. Never print key values.

## Phase 0 — Scaffold
- [x] CLAUDE.md, PLAN.md, structure, pyproject, Makefile, .env.example, .gitignore
- [x] Pydantic models, ADR log, CI workflow
- [x] GitHub repo, CI green on main

## Phase 1 — Clients, tools, MCP
- [x] Rate limiter, cache, Companies House, FCA (disabled), news clients
- [x] Tool registry, fixtures, MCP server, docs/mcp.md, offline tests

## Phase 2 — Agent
- [x] LangGraph graph, state, guards, risk rules, prompts, LLM client, named configs, tracer
- [x] Docker image and memory measurement

## Phase 3 — Claim check, baseline, safety
- [x] Claim check, baseline, prompt-injection defences, fake-LLM tests
- [x] Human approval (interrupt, resume by run id)

## Phase 4 — API, UI, Langfuse
- [x] FastAPI, rate limit, budget, static UI, SSE
- [x] Playwright checks (desktop and phone), Langfuse OTLP

## Phase 5-6 — Evaluation
- [x] Company sets, snapshot, metrics, judge, bootstrap CIs
- [x] E1-E5, summary and charts, failure analysis
- [x] Hand check (20 sentences) and judge agreement
- [x] Resolver v2 on dev + fresh set

## Upgrade part 1
- [x] UK Sanctions List screening, rule R10
- [x] Mandatory core checks, "Incomplete" level
- [x] Sentence gate, Mistral Small live default (ADR-006)
- [x] kyc check set, independent code review fixes
- Not built: Gazette notices / R11 (deferred on terms of use, ADR-005)

## Upgrade part 2
- [x] Every shown red flag is mentioned in the summary
- [x] README, screenshots, demo GIF from the live site
- [x] Live checks (8 live reports used, limit reached)
- [x] Repo description, website, topics
- [x] private/interview_notes.md
- [x] Final independent review and fixes (data bugs: charges, R7, R9; sanctions rules; redaction; claims)
- [ ] Final commit, CI green, Render deploy

## Open items (current)
- Render logs not checked for "Out of memory" (needs the dashboard).
- Guardian terms not verified from the official site.
- FCA key, if the developer portal returns. No Gazette (deferred, ADR-005).
- Test split describes the old code; a new held-out set would be needed to measure the current code.
- Number searches fetch the profile twice; news recall is low.

## News fix (2026-12-01, commit 0b24ba0)
- [x] GDELT retry/backoff/24 h cache; Guardian headline fallback (ADR-007); live check 1 of 3 with news (`eval/results/live_news_check.json`)
- [x] Monzo 09446231: 8 director resignations in 12 months matches the register; no change

## News and report upgrade (2026-12-01)
- [x] GDELT 20 s, Guardian on failure or empty, strict matching, none vs unavailable, attribution
- [x] Checklist, next steps, key dates, SIC, accounts, previous names, owners, charge holders, filings, news, PDF; rules R11, R12; individuals' names kept from models
- [x] dev + fresh + kyc `_v10`; memory 161 MiB with 4 full reports; 5 live reports

## Final round (2026-12-01)
- [x] Guardian first, GDELT 10 s backup (ADR-009); `/health` news flag true on Render
- [x] At-a-glance card, labelled facts, plain flags, tooltips, collapsed log, plain errors
- [x] Summary fallback bug fixed (unreadable checker reply dropped every sentence)
- [x] dev/fresh/kyc `_v11`; memory 161 MiB; new GIF and screenshots from the live site
- [x] Independent review and fixes (news matching, lender names, privacy, lookup pinning, checklist wording, PDF, traces); `_v12`; memory 165 MiB

## README polish (2026-12-01)
- [x] Badges, gallery, key decisions, contents, collapsible detail, tech stack, footer, MIT licence, social preview image
- Open: upload docs/social_preview.png in GitHub settings.

## Rules that still apply
- Test and fresh run files are write-once. Never re-run the test split.
- Decisions: `docs/decisions.md`. Results: `eval/results/`.
