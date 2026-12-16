# Phase 6 plan: Polish

Source of truth: `srs/Software Requirements Specification.md` (section 15.1).
Phase 6: **Seed data, accessibility, performance, docs, pitch, rehearsal.**
Exit criterion: **the demo runs from a cold start in under 3 minutes of setup.**
Deployment (SRS section 12) is tracked separately and is not part of this plan.

## Parts

| Part | Theme | Done when | Status |
| --- | --- | --- | --- |
| 1 | Seed data: demo agency, three logins, a client with brand profile, a populated board with comments | `seed_demo.py` runs twice with no error and no duplicates; the demo logins work | Built |
| 2 | Seed data, generated artifacts: finished audit, strategy with tasks and calendar, content with variations, a report | The same script leaves a client the demo can open at every step with no model key | Built |
| 3 | One-command cold start and reset (`docker compose up`, migrate, seed) | Timed from a clean checkout: under 3 minutes of setup | Built; the timing still needs a run on a clean machine |
| 4 | Accessibility and performance pass | Axe scans cover every new demo screen; `scripts/load_smoke.py` still meets p95 under 300 ms | Accessibility done; performance target not met on this machine (see below) |
| 5 | Docs: architecture overview, README refresh, 10-minute demo script, pitch outline | Script walks SRS 15.2 steps 1 to 8 using only seeded data and the manual-check list | To do |
| 6 | Rehearsal | `docs/phase-5/manual-checks.md` item 11 ticked | To do |

## Decisions

- **Hand-written fixtures, no model key.** Seed content is checked in, so the seed is offline, repeatable
  and doubles as the "recorded sample data" fallback named in SRS risk R-03.
- **Seed through the public API where one exists** (register, invite, clients, brand profile, board,
  comments), so the seed cannot break the rules the app enforces (RBAC, RLS, validation, audit log).
  Only artifacts the app creates through a model call (parts 2) are inserted directly.
- **Idempotent.** Re-running logs in instead of registering and skips what exists.

## Part 1 as built

`apps/api/seed/seed_demo.py` (SRS section 5 layout). With the API running:

```
cd apps/api
uv run python seed/seed_demo.py --base-url http://localhost:8000/api/v1
```

It creates the agency "Harbor & Pine Studio" with `admin.demo@example.com`,
`manager.demo@example.com` and `member.demo@example.com` (password `DemoPass-2026!`), the client
"Juniper Coffee Roasters" with a brand profile, and eight board cards across all four columns with
assignees, due dates, priorities and two comments (one with an @mention).

## Part 2 as built (partly)

`apps/api/seed/generated.py`, called by `seed_demo.py`. It inserts, as fixed sample data labelled
provider `sample`: one draft strategy for the current month with 6 tasks and a 10-item calendar, an
approved blog post with two variations (A selected) and a draft Instagram post with one variation.
Strategy tasks are not pushed to the board, so the demo can do that live.

Also seeded: a finished website audit (score 71, six findings), three knowledge documents indexed by
the worker, and a December report built by the worker (the real PDF). The seed needs the worker running.

Strategy and content `sources` point at the indexed documents, and four usage rows (strategy, content
and analysis) feed the usage screen. Part 2 is complete.

## Part 3 as built

`scripts/demo.sh` (and `--reset`): see the README quick start. On a machine with images and
dependencies already cached it took 39 s from start to a seeded demo, the first run of `pnpm dev`
included. The exit criterion (under 3 minutes from a cold start) is still to be timed on a clean
machine, where the Docker image pulls and the embedding model download (about 30 s) will add time.

## Part 4 as measured

**Accessibility.** `apps/web/e2e/demo-a11y.e2e.ts` signs in as the seeded demo admin and scans, with axe
(WCAG 2.1 A and AA): all nine app pages and all ten client tabs, then the board and the ten client tabs
again at 360 px, also checking that nothing scrolls sideways. All clean (1.6 minutes). It skips itself when
the demo agency is not seeded, so CI is unaffected.

**Performance.** `scripts/load_smoke.py` on a Windows laptop (one uvicorn process, Postgres in Docker
Desktop), 50 users, 15 s, no errors:

| Run | Requests per second | p50 | p95 | Target |
| --- | --- | --- | --- | --- |
| With 5 indexing jobs | 100, 107 | 201, 162 ms | 561, 634 ms | missed |
| Reads only (`--jobs 0`) | 119 | 141 ms | 376 ms | missed |

One user alone gets 10 to 12 ms per authenticated read (`/health` is 1.4 ms). A bare `SELECT 1` costs
about 2 ms here (Docker Desktop's localhost networking), and each authenticated request makes four or five
round trips (RLS context, user, membership, the query, commit). So one process saturates near 120
requests per second and the queue is what the percentiles show. The 300 ms target is therefore **not
shown to pass or fail for the product**; it needs a run on Linux or in CI, where a round trip is far
cheaper. If it still misses there, the cheapest fix is to fetch the user and the membership in one query
in `get_current_user` (one round trip fewer on every request).
