# Architecture overview

A one-page map of MarketPilot as it stands after Phase 5, for a reader who has not seen the code.
SRS section 3 is the design; this page shows what was built. The README has the detail:
[architecture at a glance](../../README.md#2-architecture-at-a-glance),
[backend layers](../../README.md#6-backend-architecture) and
[tenant isolation](../../README.md#7-multi-tenancy-authentication-and-security).

## The system

```mermaid
flowchart LR
    user(["Browser"])

    subgraph web["Next.js 16 (apps/web, :3000)"]
        ui["React UI<br/>App Router"]
        proxy["Same-origin proxy<br/>/api/* to FastAPI<br/>refresh cookie handlers"]
    end

    subgraph api["FastAPI (apps/api, :8000)"]
        rest["REST routers /api/v1<br/>auth, RBAC, RLS context"]
        ws["WebSocket /ws/tasks<br/>board events, presence"]
        gateway["AI gateway<br/>BYOM, routing, budget"]
        domain["Domain modules<br/>rag, strategy, content, audit,<br/>reports, tasks, integrations"]
    end

    worker["Celery worker<br/>indexing, audits, strategy,<br/>content, reports, pushes"]
    pg[("PostgreSQL 16<br/>pgvector, RLS")]
    redis[("Redis<br/>queue, rate limits,<br/>live events")]
    embed["fastembed<br/>runs locally"]
    models["Tenant's own models<br/>OpenAI, Anthropic, Ollama,<br/>OpenAI-compatible"]
    ext["Google, PageSpeed,<br/>WordPress, Trello, Asana"]

    user --> ui --> proxy --> rest
    user -.->|ticketed socket| ws
    rest --> domain --> gateway --> models
    rest --> pg
    domain --> pg
    domain --> embed
    rest -->|enqueue| redis --> worker
    worker --> domain
    worker --> ext
    rest --> redis
    redis -->|pub/sub| ws
    domain --> ext
```

## What each part owns

| Part | Owns | Where |
| --- | --- | --- |
| Web | Screens, the refresh-token cookie, the same-origin proxy | `apps/web` |
| REST API | Validation, role checks, the audit log, one transaction per request | `apps/api/app/api/v1` |
| AI gateway | Provider adapters, per-task routing and fallback, schema-checked output, usage rows, budget | `app/ai` |
| Knowledge (RAG) | Extract, chunk, embed, hybrid search (vector plus full text, fused with RRF) | `app/rag` |
| Generators | Strategy with tasks and calendar, content with variations, voice and SEO scores | `app/strategy`, `app/content` |
| Audit engine | Crawler, on-page checks, scoring, PageSpeed, social import, competitors, Google | `app/audit`, `app/social`, `app/competitors`, `app/google` |
| Collaboration | Kanban cards, comments, notifications, team analytics | `app/tasks`, `app/notifications`, `app/analytics` |
| Reports | Monthly snapshot, charts, white-label PDF, share links | `app/reports` |
| Integrations | WordPress, Trello, Asana (credentials encrypted per tenant) | `app/integrations` |
| Real time | One Redis subscription per API process, fan-out to that tenant's sockets | `app/realtime` |
| Worker | Everything slow: eight Celery tasks, with job progress in the `jobs` table | `app/jobs` |

## The four decisions that shape it

1. **Isolation is in the database.** Every tenant table has `FORCE ROW LEVEL SECURITY`, and the API
   connects as a role that owns nothing, so a missing `WHERE tenant_id` cannot leak data. The
   isolation tests in `apps/api/tests/isolation/` check every tenant table.
2. **The agency brings its own model.** Keys are encrypted per tenant and calls are made by the API
   with the tenant's connection, so the platform pays for no AI. Every call is recorded with tokens
   and estimated cost, and the budget is summed from those rows.
3. **Slow work is a job.** Uploads, audits, strategies, content and reports return at once and run in
   the worker. Progress streams to the browser as Server-Sent Events, opened with a 60-second
   single-use ticket.
4. **Writes go through REST, never the socket.** The board socket carries events and presence only.
   A change commits, then publishes to Redis, so a missed event costs a refresh and never data. If
   the socket is blocked the board polls every 30 seconds.

## Two flows worth following

**From audit to content** (the demo's main line): website audit, social and competitor facts and
Google numbers go into the client's RAG index, so a strategy is written from them with its sources
shown. The strategy yields tasks and a 30-day calendar. A calendar item becomes a content piece in
the client's brand voice. Approved tasks are pushed to the board, and from there to Trello or Asana;
approved blog posts are published to WordPress.

**A request**: the browser calls `/api/*` on the Next.js origin, which rewrites it to FastAPI. The
dependency decodes the token, sets the tenant for the transaction, and re-reads the user's role from
the database, so a role change or a deactivation takes effect at once. The change and its audit row
commit together.

## What is not built

Deployment (SRS section 12: Vercel, Render, Neon, a hosted Redis, the CI deploy pipeline). The stack
runs locally with Docker Compose and `scripts/demo.sh`.
