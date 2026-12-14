# MarketPilot

A multi-tenant marketing workspace for agencies. Each agency gets an isolated workspace to manage
**clients**, store their **brand profile**, build a per-client **knowledge base** that is searched
with hybrid retrieval (RAG), and generate **AI marketing strategies** that cite their sources, on
**the agency's own model** (bring your own key: OpenAI, Anthropic, Ollama or any OpenAI-compatible
endpoint) with per-call cost tracking and a monthly budget.

- Requirements: [`srs/Software Requirements Specification.md`](srs/Software%20Requirements%20Specification.md)
  (the project is delivered in six phases; see [Status and roadmap](#15-status-and-roadmap))
- Stack: FastAPI, PostgreSQL 16 with pgvector, Redis, Celery, Next.js 16, React 19

## Contents

1. [What is built](#1-what-is-built)
2. [Architecture at a glance](#2-architecture-at-a-glance)
3. [Repository layout](#3-repository-layout)
4. [Quick start](#4-quick-start)
5. [Configuration](#5-configuration)
6. [Backend architecture](#6-backend-architecture)
7. [Multi-tenancy, authentication and security](#7-multi-tenancy-authentication-and-security)
8. [Data model](#8-data-model)
9. [Core workflows](#9-core-workflows)
10. [Frontend architecture](#10-frontend-architecture)
11. [API reference](#11-api-reference)
12. [Testing and CI](#12-testing-and-ci)
13. [Retrieval quality (golden questions)](#13-retrieval-quality-golden-questions)
14. [Bring your own model](#14-bring-your-own-model)
15. [Status and roadmap](#15-status-and-roadmap)
16. [Troubleshooting](#16-troubleshooting)

---

## 1. What is built

| Area | What works today |
| --- | --- |
| **Accounts and tenants** | Register an agency, sign in, switch between agencies you belong to, invite teammates by link, three roles (admin, manager, member), member deactivation, a Team screen for members and invites, agency name and white-label branding (logo, color, report footer), immutable audit log |
| **Clients** | Create, edit, archive and restore clients; brand profile (voice, tone, audience, keywords, do and don't rules, sample text) |
| **Knowledge base (RAG)** | Upload PDF, DOCX, TXT or Markdown (up to 10 MB) or paste text; background chunking and embedding tracked as a job with progress, cancellation and retries; `Idempotency-Key` on upload and re-index; duplicate skipping; re-index and delete; hybrid search (vector plus full-text, fused with RRF); the brand profile is indexed automatically |
| **Background jobs** | A `jobs` table with tenant isolation; job status, list and cancel endpoints; live progress over Server-Sent Events, opened with a 60-second single-use stream ticket |
| **AI gateway (BYOM)** | Encrypted connections to OpenAI, Anthropic, Ollama or OpenAI-compatible endpoints; Test button with model listing; per-task routing with fallback (a connection that a route uses cannot be deleted until the routing changes; analysis defaults to temperature 0.3, other tasks to 0.7); native structured output with schema validation and repair; token streaming and embeddings in the provider adapters; retries and a deadline |
| **Usage, cost and budget** | Every call recorded (tokens, latency, estimated cost); usage dashboard grouped by day, client, task or model; monthly budget with an 80% warning and an optional hard stop; pre-flight cost estimate |
| **Strategy generation** | Monthly strategy per client (summary, objectives with KPIs, channels, risks, plus its tasks and 30-day calendar) built from the client's audit, Google, social and competitor facts and retrieved knowledge, versioned, with the source chunks, the cost and a pre-flight estimate shown; it runs as a background job with live progress and can be cancelled; figures the model quotes that were not in its input are flagged as warnings. A manager approves one version per client and month, which supersedes the earlier one and puts it in the knowledge index; tasks (priority, hours, role, due date, dependencies) and calendar items can be edited |
| **Content** | Blog posts (outline, then an 800 to 2000 word draft) and posts for LinkedIn, Facebook, Instagram and X within each platform's limits, written from a calendar item in one click or from a free-form brief, in the client's brand voice, with sources, cost and grounding warnings. A voice score (banned and required terms checked in code, plus a model judge), an SEO score (weighted checks on keyword use, headings, meta description, title length, readability, length and internal links), title and meta description proposals, and internal link suggestions from the client's own crawl; every score is shown with its reasons and is recomputed when the text changes. Up to five variations side by side with a winner and results typed in by hand. Draft, review, approved, published workflow (managers approve and publish); approved text goes into the knowledge index; export as Markdown or sanitised HTML |
| **Audits** | Website audit: a polite same-site crawler (robots.txt, 1 request per second, 100 pages) behind an SSRF guard, on-page, link and redirect checks, a weighted 0 to 100 score with a fix for every finding, PageSpeed Insights (Core Web Vitals) and Lighthouse mobile-friendliness, history and a comparison with the previous audit. Social: per-platform CSV/JSON import (Facebook, Instagram, LinkedIn) with a preview and deterministic metrics. Competitors: up to 5 per client with on-page signals, sitemap cadence, TF-IDF keywords and topics, and a gap analysis. AI insights written on top of those numbers through the `analysis` route, and a per-client audit summary kept in the RAG index |
| **Google** | Read-only OAuth for Analytics (GA4) and Search Console: tokens stored encrypted, a property and site chosen per client, 28 days of traffic and search numbers, the last good numbers kept when Google is unreachable, and a reconnect prompt when Google rejects the refresh token |
| **Protection** | Per-user and per-tenant rate limits on strategy generation, uploads, re-index and search; structured JSON logs with request, tenant and job IDs and secret redaction |
| **Onboarding** | A getting-started checklist on the dashboard (add a client, connect a model, generate a strategy) and a working New client button |
| **Quality** | 1445 API tests (96.5% coverage, 80% enforced in CI), 869 web unit tests, 20 Playwright end-to-end tests including WCAG 2.1 A and AA axe scans, database-level isolation tests, a retrieval hit-rate evaluation, a load smoke script, CI on every push |

Not built yet (see the [roadmap](#15-status-and-roadmap)): deployment, and the Phase 6 polish (seed
data, the pitch and the demo rehearsal).

---

## 2. Architecture at a glance

```mermaid
flowchart LR
    user(["Browser"])

    subgraph web["Next.js 16 app (apps/web, port 3000)"]
        ui["React UI<br/>App Router pages"]
        handlers["Route handlers<br/>/api/auth/*<br/>own the refresh cookie"]
        rewrite["Rewrite<br/>/api/* to FastAPI"]
    end

    subgraph api["FastAPI service (apps/api, port 8000)"]
        routers["Routers /api/v1"]
        deps["Auth, RBAC and<br/>tenant context"]
        gateway["AI gateway"]
        rag["RAG: chunk, embed,<br/>retrieve"]
        strategy["Strategy generator"]
    end

    worker["Celery worker<br/>indexing, audits, strategies"]
    pg[("PostgreSQL 16<br/>pgvector, RLS")]
    redis[("Redis<br/>queue and rate limits")]
    fastembed["fastembed<br/>BAAI/bge-small-en-v1.5<br/>runs locally"]
    providers["Model providers<br/>OpenAI, Anthropic,<br/>Ollama, OpenAI-compatible"]

    user -->|HTTPS| ui
    ui --> handlers
    ui --> rewrite
    handlers -->|token calls| routers
    rewrite --> routers
    routers --> deps
    deps --> pg
    routers --> strategy
    strategy --> rag
    strategy --> gateway
    rag --> pg
    rag --> fastembed
    gateway -->|tenant's own key| providers
    gateway --> pg
    routers -->|enqueue ingest| redis
    redis --> worker
    worker --> fastembed
    worker --> pg
    deps -.->|login rate limit| redis
```

**Design decisions that shape everything else**

| Decision | Why |
| --- | --- |
| **Row-level security in Postgres** with a non-owner database role | Tenant isolation is enforced by the database, not only by application filters. A forgotten `WHERE tenant_id` cannot leak data. |
| **Same-origin proxy** (`/api/*` rewritten to FastAPI) | The browser only talks to the Next.js origin, so the refresh token can live in an `HttpOnly` first-party cookie and CORS is not needed for the UI. |
| **Bring your own model** | The platform carries no AI cost. Keys are encrypted per tenant and calls are made by the API server using the tenant's own connection. |
| **Local embeddings** (fastembed, 384 dimensions) | Indexing and search need no external API or key, so retrieval works the same for every tenant. |
| **Background indexing** (Celery + Redis) | Uploads return immediately; chunking and embedding happen in a worker and are tracked as a job whose progress can be streamed. |
| **Usage rows computed from real calls** | Spend is always summed from `usage_logs`, so the budget can never drift from the data. |

### Technology stack

| Layer | Technology |
| --- | --- |
| API | Python 3.12, FastAPI, SQLAlchemy 2 (async), asyncpg, Alembic, Pydantic v2, PyJWT, argon2-cffi, cryptography (Fernet), httpx |
| Background jobs | Celery 5.5 with Redis as broker and result backend |
| Data | PostgreSQL 16 with the pgvector extension (HNSW cosine index) and a generated `tsvector` column (GIN index) |
| Retrieval | fastembed (`BAAI/bge-small-en-v1.5`), pypdf, python-docx |
| Web | Next.js 16, React 19, TypeScript, Tailwind CSS 4, shadcn/ui on Base UI, TanStack Query, Zustand, react-hook-form with zod |
| Tests | pytest + pytest-asyncio, Vitest + Testing Library, Playwright (Chromium) |
| Tooling | uv, pnpm, ruff, mypy, ESLint, Docker Compose, GitHub Actions |

---

## 3. Repository layout

```text
marketpilot/
├── README.md                  this file
├── docker-compose.yml         postgres (pgvector), redis, celery worker
├── .env.example               every setting the API reads
├── .github/workflows/ci.yml   api, web and e2e jobs
├── srs/                       Software Requirements Specification
├── apps/
│   ├── api/                   FastAPI service
│   │   ├── app/
│   │   │   ├── main.py            app factory, middleware, router registration
│   │   │   ├── config.py          settings from environment / .env
│   │   │   ├── api/v1/            routers: auth, me, members, tenant, clients, knowledge,
│   │   │   │                      strategies, jobs, ai_connections, ai_routes, ai_usage,
│   │   │   │                      ai_budget, audit, health, ready
│   │   │   ├── auth/              JWT, password hashing, RBAC dependencies, login rate
│   │   │   │                      limit, single-use stream tickets
│   │   │   ├── core/              errors (RFC 7807), JSON logging with redaction, request
│   │   │   │                      id middleware, rate limits, audit, crypto, pagination,
│   │   │   │                      redis client
│   │   │   ├── db/                engine, session, RLS context helper, model registry
│   │   │   ├── models/            SQLAlchemy models (one file per table)
│   │   │   ├── ai/                gateway, provider adapters, budget
│   │   │   ├── rag/               chunking, extraction, embeddings, ingestion,
│   │   │   │                      retrieval, auto-managed documents
│   │   │   ├── strategy/          prompt building, generator, output schema, grounding check
│   │   │   └── jobs/              Celery app and tasks, job state and progress publishing
│   │   ├── alembic/versions/      database migrations
│   │   ├── rag_eval/              golden question set and hit-rate script
│   │   ├── scripts/               load_smoke.py (50 users plus 5 concurrent jobs)
│   │   ├── tests/                 API tests; tests/isolation = database-level RLS tests
│   │   └── Dockerfile.worker      worker image
│   └── web/                   Next.js application
│       ├── app/
│       │   ├── (auth)/            login, register, accept-invite
│       │   ├── (app)/             dashboard, clients, clients/[id], settings/ai,
│       │   │                      settings/agency, usage, team
│       │   └── api/auth/*         route handlers that own the refresh cookie
│       ├── components/            feature folders: auth, shell, clients, knowledge,
│       │                          strategy, ai, budget, usage, dashboard, settings, team,
│       │                          ui (shadcn)
│       ├── lib/                   api client, session store, query hooks, schemas, nav
│       └── e2e/                   Playwright tests and a stub LLM server
```

---

## 4. Quick start

Prerequisites: Docker, [uv](https://docs.astral.sh/uv/) (Python 3.12), Node 22 and pnpm 10.

```bash
cp .env.example .env            # then set JWT_SECRET and FERNET_KEYS (command is in the file)
docker compose up -d postgres redis

cd apps/api
uv sync --all-groups
uv run alembic upgrade head
uv run uvicorn app.main:app --port 8000                          # API
uv run celery -A app.jobs.celery_app worker --pool=solo -l info  # background worker: indexing, audits, strategies

cd ../web
pnpm install
pnpm dev                                                         # http://localhost:3000
```

**Demo in one command:** `scripts/demo.sh` does all of the above (creates `.env` with new secrets, starts
Postgres, Redis and the worker, migrates, starts the API and web app, and seeds the demo agency "Harbor &
Pine Studio" with a client, board, strategy, content, audit and report). Sign in as
`admin.demo@example.com` / `DemoPass-2026!`. `scripts/demo.sh --reset` rebuilds the demo data from scratch.
Logs are in `.demo/`.

Otherwise, open <http://localhost:3000/register>, create an agency, add a model connection under
**AI models**, create a client, add knowledge documents, and generate a strategy from the client's
**Strategy** tab. Interactive API docs are at <http://localhost:8000/docs>.

The first search or upload downloads the embedding model (about 30 seconds, once).

---

## 5. Configuration

The API reads `.env` from the repository root (or `apps/api`); real environment variables win.

| Variable | Required | Purpose |
| --- | --- | --- |
| `DATABASE_URL` | yes | Runtime connection, as the non-owner `app_user` role (RLS enforced). `postgresql+asyncpg://…` |
| `DATABASE_URL_DIRECT` | yes | Migrations, as the owner role (DDL, grants). `postgresql+psycopg://…` |
| `APP_USER_DB_PASSWORD` | no | Password the migration sets for `app_user`. Change it outside local development. |
| `REDIS_URL` | yes | Celery broker and result backend, rate limits, job progress events, stream tickets and strategy idempotency keys |
| `JWT_SECRET` | yes | Signs access tokens (HS256). Use a long random value. |
| `FERNET_KEYS` | yes | Comma-separated Fernet keys. The first encrypts, all decrypt (key rotation). Generate: `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` |
| `ALLOWED_ORIGINS` | no | CORS origins, default `http://localhost:3000` |
| `ALLOW_PRIVATE_BASE_URLS` | no | `false` by default. Set `true` to let model connections point at loopback or private-network addresses (local Ollama). Link-local and metadata addresses are always refused. |
| `TRUST_FORWARDED_FOR` | no | `false` by default. Set `true` when the API is only reached through the web app's proxy: the last `X-Forwarded-For` entry is then the caller's address for the login lockout and the audit log. Leave it off if the API is exposed directly. |
| `PAGESPEED_API_KEY` | no | Google PageSpeed Insights key for the audit's page speed step (mobile and desktop scores and Core Web Vitals for the home page and the top five pages). Without it that step is skipped and the audit still completes. |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | no | OAuth client from Google Cloud (Web application) for connecting Google Analytics (GA4) and Search Console, read-only. Without them the Connect Google button says Google is not set up. Enable the Analytics Admin API, Analytics Data API and Search Console API, and add the scopes `analytics.readonly` and `webmasters.readonly` on the consent screen. In Testing mode Google expires the refresh token after about 7 days, so the Analytics tab then asks to reconnect. |
| `GOOGLE_REDIRECT_URI` | no | Must match the client's authorised redirect URI exactly: the web app's `/api/integrations/google/callback`, for example `http://localhost:3000/api/integrations/google/callback`. The browser is sent back to this address's origin after connecting. |
| `RATE_LIMIT_SCALE` | no | Multiplies every per-user and per-tenant rate limit. Default `1`; leave it alone in production. The test suite raises it. |
| `API_URL` (web) | no | Where Next.js proxies `/api/*`, default `http://localhost:8000/api/v1` |
| `NEXT_PUBLIC_WS_URL` (web) | no | Where the board opens its live-updates WebSocket. A proxy cannot carry a WebSocket, so the page connects straight to the API: default `ws://<this host>:8000/api/v1/ws/tasks`. Set it to the API's public `wss://…/api/v1/ws/tasks` address when the API is on another host, and keep that site's address in `ALLOWED_ORIGINS`. If the socket is blocked the board says "Live updates are off" and re-reads itself every 30 seconds. |
| `E2E_BASE_URL`, `E2E_DATABASE_URL` | tests | Playwright target and a `psql` URL for seeding (otherwise it uses `docker exec`) |

---

## 6. Backend architecture

### 6.1 Layers

```mermaid
flowchart TB
    subgraph http["HTTP layer (app/api/v1)"]
        r["Routers<br/>validation with Pydantic,<br/>role checks with require_role"]
    end
    subgraph cross["Cross-cutting (app/core, app/auth)"]
        mw["Request ID middleware, CORS"]
        err["RFC 7807 problem+json errors"]
        aud["log_audit: staged audit rows"]
        auth["JWT decode, membership check,<br/>RLS context, RBAC"]
    end
    subgraph domain["Domain services"]
        ai["app/ai<br/>gateway, providers, budget"]
        rg["app/rag<br/>extract, chunk, embed,<br/>ingest, retrieve"]
        st["app/strategy<br/>prompt, generate"]
    end
    subgraph data["Data (app/db, app/models)"]
        orm["SQLAlchemy async models"]
        rls["set_rls_context"]
    end
    jobs["app/jobs<br/>Celery tasks"]

    r --> mw
    r --> auth
    r --> st
    r --> ai
    r --> rg
    r --> aud
    st --> rg
    st --> ai
    ai --> orm
    rg --> orm
    auth --> rls
    rls --> orm
    jobs --> rg
    err -.-> r
```

### 6.2 Request lifecycle

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant M as Middleware
    participant D as get_current_user
    participant H as Route handler
    participant DB as PostgreSQL

    C->>M: HTTP request with Bearer access token
    M->>M: attach X-Request-ID to logs
    M->>D: resolve dependencies
    D->>D: decode JWT (sub, tenant_id)
    D->>DB: set_config app.tenant_id and app.user_id (transaction-local)
    D->>DB: load user, load membership row
    D-->>H: CurrentUser (role re-read from the row, not the token)
    H->>H: require_role check, validate body
    H->>DB: tenant-scoped queries (RLS also filters)
    H->>DB: stage audit row (log_audit) in the same transaction
    H->>DB: commit (change and audit row together)
    H-->>C: JSON response + X-Request-ID
    Note over H,C: any ProblemException becomes<br/>application/problem+json (RFC 7807)
```

Key behaviours:

- **Role and membership are re-read on every request**, so a role change or deactivation takes
  effect immediately and does not wait for the 15-minute token to expire.
- **Audit rows are staged, not committed separately.** `log_audit` adds the row to the same
  transaction as the change it describes, so the two can never disagree.
- **Errors** are `application/problem+json` with `status`, `title` and `detail`; unhandled
  exceptions return a generic 500 and are logged with the request id.
- **Logging** is structured JSON, with the request id on every line. Secrets are never logged.
- **Pagination** on lists uses opaque keyset cursors (`created_at`, `id`).

---

## 7. Multi-tenancy, authentication and security

### 7.1 Tenant isolation with Postgres RLS

```mermaid
flowchart LR
    req["Authenticated request<br/>token carries tenant_id"] --> ctx["set_rls_context:<br/>set_config app.tenant_id<br/>(transaction-local)"]
    ctx --> q["Any query on a tenant table"]
    q --> pol{"RLS policy:<br/>tenant_id = app.tenant_id"}
    pol -->|match| ok["Rows returned or written"]
    pol -->|no match or no context| deny["No rows, or insert refused"]
```

- Every tenant-scoped table has `ENABLE` **and** `FORCE ROW LEVEL SECURITY` and a policy on
  `tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid`.
- The API connects as **`app_user`**, which owns nothing, so it cannot bypass RLS. Migrations
  connect as the owner role.
- The `NULLIF(…, '')` form is deliberate: a pooled connection that has set the variable once
  reports an empty string later, and a bare `::uuid` cast would then error (covered by
  `tests/isolation/test_pooled_connection.py`).
- **Special policies:** `memberships` also allows a row through on `user_id` (so a user can find
  their own memberships before a tenant is chosen); `invites` also allows the exact invite token
  hash (so an invitee who is not a user yet can accept); `audit_log` has only INSERT and SELECT
  policies, so the application role cannot update or delete audit rows.
- Tables without RLS: `users`, `tenants`, `refresh_tokens` (global identity) and `model_pricing`
  (a shared price list).
- Isolation is tested at the database level for every tenant table (`tests/isolation/`): see
  [Testing and CI](#12-testing-and-ci).

### 7.2 Sign-in, token rotation and tenant switching

```mermaid
sequenceDiagram
    autonumber
    participant B as Browser
    participant N as Next.js route handlers
    participant A as FastAPI /auth
    participant R as Redis

    B->>N: POST /api/auth/login (email, password)
    N->>A: POST /auth/login
    A->>R: check lockout (5 failures per minute per IP+email)
    A->>A: verify Argon2 hash
    A-->>N: access token (15 min) + refresh token
    N->>N: Set-Cookie mp_refresh (HttpOnly, SameSite=Lax, Secure in production, 7 days)
    N-->>B: access token only (JSON body)
    Note over B: access token kept in memory only (Zustand), never in storage
    B->>A: GET /api/... with Bearer access token
    A-->>B: 401 when expired
    B->>N: POST /api/auth/refresh (cookie sent automatically)
    N->>A: POST /auth/refresh with refresh token
    A->>A: revoke the old refresh token, issue a new pair
    A-->>N: new access + refresh token
    N-->>B: new access token, cookie rotated
    B->>A: retry the original request
```

- Refresh tokens are random, stored only as **SHA-256 hashes**, rotated on every use, scoped to
  one tenant, and can be revoked (logout).
- **The last active admin** of an agency cannot be demoted, deactivated or removed, so an agency
  can never be left without an admin.
- **Switch agency** (`POST /auth/switch-tenant`) checks the user's membership in the target
  tenant and issues a fresh token pair scoped to it.
- The web session store holds the access token and `me` in memory; a page reload restores the
  session from the cookie (`SessionGate`).

### 7.3 Invitations

```mermaid
sequenceDiagram
    autonumber
    participant Ad as Admin
    participant A as FastAPI
    participant I as Invitee
    Ad->>A: POST /members/invite (email, role)
    A->>A: create token (7 days), store only its SHA-256 hash
    A-->>Ad: the raw token, shown once (the UI builds a copyable link, no email provider needed)
    Ad-->>I: shares the link
    I->>A: POST /auth/accept-invite (token, password)
    A->>A: RLS invite branch matches the token hash
    A->>A: create user (or verify the existing password), create membership with the invited role
    A-->>I: token pair, signed in to the agency
```

### 7.4 Roles and permissions

Registering creates an agency and makes you its **admin**. Roles are enforced on the server with
`require_role`; the web sidebar mirrors the same rules.

| Capability | admin | manager | member |
| --- | :---: | :---: | :---: |
| View dashboard, clients, brand profiles, documents, strategies, search | yes | yes | yes |
| Create, edit, archive clients; edit brand profile | yes | yes | no |
| Add, re-index, delete knowledge documents | yes | yes | no |
| Generate strategies; approve a strategy; edit its tasks and calendar | yes | yes | no |
| Generate content and variations; run the SEO check; read everything | yes | yes | yes |
| Edit own drafts and submit them (members); edit any unpublished piece | yes | yes | own drafts |
| Approve, send back and publish content | yes | yes | no |
| Manage AI connections and per-task routing | yes | yes | no |
| View usage and budget; pre-flight estimate | yes | yes | no |
| Set the monthly budget and hard stop | yes | no | no |
| Manage members and invites; view the audit log | yes | no | no |

### 7.5 Security controls

| Threat | Control |
| --- | --- |
| Cross-tenant access | JWT tenant claim, server RBAC, forced RLS, non-owner role, database-level isolation tests |
| Stolen access token | 15-minute lifetime, kept in memory only |
| Stolen refresh token | `HttpOnly` `SameSite=Lax` cookie set by the Next.js server, hashed at rest, rotated on use, revocable |
| Password storage and brute force | Argon2; login limited to 5 failures per minute per IP and email, then a one-minute lockout (Redis) |
| Provider keys at rest | Fernet encryption (rotatable keys), write-only in the API and UI (only the last 4 characters are shown), never logged |
| SSRF through model base URLs | Only http and https; the host is resolved and checked before every request; link-local and metadata addresses always refused; loopback and private networks refused unless `ALLOW_PRIVATE_BASE_URLS=true`; redirects are not followed |
| Prompt injection through documents | Knowledge text is delimited in `<source>` blocks, labelled as untrusted data, stripped of control characters, and cannot close its own block; the system prompt tells the model not to follow instructions found in sources |
| Abuse of expensive endpoints | Per-user and per-tenant rate limits (Redis, fixed window) on strategy generation, upload, re-index and search return 429 with `Retry-After`; if Redis is down the limiter allows requests rather than blocking them |
| Streams that cannot send an Authorization header | `POST /auth/stream-ticket` issues a 60-second, single-use ticket (stored hashed) that opens an SSE stream or the board's WebSocket for the caller's own tenant only. The WebSocket also checks the `Origin` header against `ALLOWED_ORIGINS` before accepting, re-checks the membership every 5 minutes, and is closed at once when the member is removed |
| Secrets in logs | Every log line is JSON with request, tenant and job IDs; API keys, bearer tokens, JWTs and password-style values are redacted, including in tracebacks |
| Runaway AI spend | Monthly budget with a hard stop enforced in the gateway (server-side); unpriced models are refused while a hard stop is on |
| Tampering with history | Audit log is append-only for the application role |
| Invalid model output | JSON schema validation with up to two repair retries; nothing is stored if the output never validates |
| Invented figures in a strategy | A post-check flags any figure in the plan's claims that is not in the facts or sources the model was given, and the strategy shows a warning |

---

## 8. Data model

```mermaid
erDiagram
    TENANTS ||--o{ MEMBERSHIPS : has
    USERS ||--o{ MEMBERSHIPS : joins
    TENANTS ||--o{ INVITES : issues
    USERS ||--o{ REFRESH_TOKENS : owns
    TENANTS ||--o{ AUDIT_LOG : records
    TENANTS ||--o{ CLIENTS : owns
    CLIENTS ||--o| BRAND_PROFILES : has
    CLIENTS ||--o{ DOCUMENTS : has
    DOCUMENTS ||--o{ DOCUMENT_CHUNKS : "split into"
    CLIENTS ||--o{ STRATEGIES : has
    TENANTS ||--o{ JOBS : runs
    TENANTS ||--o{ AI_CONNECTIONS : configures
    TENANTS ||--o{ TASK_MODEL_ROUTES : routes
    AI_CONNECTIONS ||--o{ TASK_MODEL_ROUTES : "primary and fallback"
    TENANTS ||--o{ USAGE_LOGS : accrues
    AI_CONNECTIONS ||--o{ USAGE_LOGS : "billed to"
    CLIENTS ||--o{ USAGE_LOGS : "attributed to"

    TENANTS {
        uuid id PK
        string name
        string slug UK
        string plan
        numeric monthly_budget_usd
        boolean hard_stop
        string logo_url
        string primary_color
        string report_footer
    }
    USERS {
        uuid id PK
        string email UK
        string hashed_password
        boolean is_active
    }
    MEMBERSHIPS {
        uuid id PK
        uuid user_id FK
        uuid tenant_id FK
        string role
        string status
    }
    INVITES {
        uuid id PK
        uuid tenant_id FK
        string email
        string role
        string token_hash
        timestamp expires_at
    }
    REFRESH_TOKENS {
        uuid id PK
        uuid user_id FK
        uuid tenant_id FK
        string token_hash
        boolean revoked
    }
    AUDIT_LOG {
        uuid id PK
        uuid tenant_id FK
        uuid actor_id
        string action
        string entity
        jsonb meta
    }
    CLIENTS {
        uuid id PK
        uuid tenant_id FK
        string name
        string industry
        jsonb goals
        string status
    }
    BRAND_PROFILES {
        uuid id PK
        uuid client_id FK
        string voice
        string tone
        jsonb keywords
    }
    DOCUMENTS {
        uuid id PK
        uuid tenant_id FK
        uuid client_id FK
        string source_type
        string title
        string content_hash
        string status
    }
    DOCUMENT_CHUNKS {
        uuid id PK
        uuid document_id FK
        int chunk_index
        text text
        vector embedding
        tsvector tsv
    }
    STRATEGIES {
        uuid id PK
        uuid client_id FK
        string month
        int version
        jsonb plan
        jsonb sources
        jsonb warnings
        numeric cost_usd
    }
    JOBS {
        uuid id PK
        uuid tenant_id FK
        string type
        string status
        int progress
        jsonb payload
        jsonb result_ref
        string idempotency_key
    }
    AI_CONNECTIONS {
        uuid id PK
        uuid tenant_id FK
        string provider
        string label
        string base_url
        string api_key_enc
        boolean is_active
    }
    TASK_MODEL_ROUTES {
        uuid id PK
        uuid tenant_id FK
        string task_type
        uuid connection_id FK
        string model
        float temperature
        int max_tokens
    }
    USAGE_LOGS {
        uuid id PK
        uuid tenant_id FK
        string task_type
        string model
        int tokens_in
        int tokens_out
        numeric cost_usd
    }
    MODEL_PRICING {
        string provider
        string model
        numeric input_per_mtok
        numeric output_per_mtok
    }
```

Notes on specific tables:

- **`documents`** are unique per `(client_id, content_hash)`; `status` moves through
  `pending → processing → ready` (or `failed`). `source_type` is `upload`, `brand_doc`,
  `past_content`, or the auto-managed `brand_profile`.
- **`document_chunks`** carry a 384-dimension `vector` (HNSW cosine index) and a generated
  `tsvector` column (GIN index), so one row serves both halves of hybrid search.
- **`strategies`** store a **snapshot** of their sources (chunk id, document title, excerpt), so a
  strategy still shows its sources after a document is deleted. `(client_id, month, version)` is
  unique.
- **`jobs`** track background work (`queued → running → succeeded`, `failed` or `cancelled`). The
  row is the source of truth; every change is also published to a Redis channel scoped to the
  tenant and job, which the SSE endpoint relays. `(tenant_id, idempotency_key)` is unique, so a
  retried POST returns the original job.
- **`strategies.warnings`** lists figures the model quoted that were not in its input.
- **`strategy_tasks`** and **`calendar_items`** belong to one strategy version, so each version
  keeps its own plan.
- **`content_pieces`** hold one blog or social post (type, platform, title, keyword, status,
  the two scores, a snapshot of the sources, tokens and cost, warnings); the text lives in
  **`content_variations`**, labelled A to E, one per label, one of them selected. A variation's
  `meta` carries what goes with the text (meta description, hashtags, hook) and the saved
  `voice` and `seo` reports that explain its scores; `result_notes` is typed by hand.
- **`tenants`** also carry the white-label branding (logo URL, primary color, report footer).
- **`usage_logs.cost_usd`** is `NULL` when no price is known for the model ("unpriced"). Spend is
  always summed from this table.
- **`model_pricing`** is global (USD per million tokens). It is seeded with OpenAI `gpt-4o` and
  `gpt-4o-mini` and 13 Claude models by migrations; Ollama is priced at zero in code.
- 32 Alembic migrations in `apps/api/alembic/versions/` define the schema, the `app_user` role,
  the RLS policies and the seed prices.

---

## 9. Core workflows

### 9.1 Clients and brand profile

Admins and managers create clients (name, website, industry, goals) and fill in a brand profile.
Clients are archived, not deleted (restore any time; generation and adding documents are blocked while archived). Saving
a brand profile also **creates, updates or removes an auto-managed knowledge document** so the
brand voice is searchable; that document cannot be deleted by hand.

### 9.2 Knowledge base and RAG

**Ingestion (background)**

```mermaid
flowchart TD
    up["Upload file or paste text"] --> val{"Valid type<br/>PDF, DOCX, TXT, MD<br/>and 10 MB or less?"}
    val -->|no| rej["422 with a clear message"]
    val -->|yes| ext["Extract text and clean it"]
    ext --> hash{"Same content hash<br/>already for this client?"}
    hash -->|yes| dup["Return the existing document,<br/>marked duplicate"]
    hash -->|no| row["Create document, status pending"]
    row --> jb["Create a job row, status queued"]
    jb --> q["Enqueue ingest task in Redis"]
    q --> w["Celery worker: job running, status processing"]
    w --> ch["Chunk: about 500 tokens,<br/>80 overlap, paragraph aware"]
    ch --> em["Embed in batches of 32<br/>fastembed, 384 dimensions"]
    em --> st["Replace the document's chunks"]
    st --> ok(["status ready, job succeeded"])
    w -.->|error, retries left| retry["Back to the queue after 2, 4 then 8 seconds"]
    w -.->|error, out of retries| fail(["status failed, 'Try re-indexing'"])
    w -.->|job cancelled| can(["status failed, 'cancelled'"])
```

- Every upload and re-index returns a `job_id`. Follow it with `GET /jobs/{id}`, or stream it:
  `POST /auth/stream-ticket`, then open `GET /jobs/{id}/events?ticket=…` (Server-Sent Events:
  the current state first, then each change until the job finishes). `DELETE /jobs/{id}` cancels
  a queued or running job.
- Send an `Idempotency-Key` header (8 to 100 characters) on upload or re-index and a retried
  request returns the original document and job instead of creating another. Reusing a key for
  a different request is a 422.
- If the queue is unavailable the upload is still saved; the job is marked failed and Re-index
  retries it.

- **Re-index** re-runs the same idempotent job; **delete** removes the document and (by cascade)
  its chunks.
- Chunking is boundary-aware: paragraphs are packed whole when possible and oversized ones are
  split on sentence or word boundaries. Tokens are approximated as four characters.

**Retrieval (hybrid search)**

```mermaid
flowchart TD
    qin["Query text"] --> flt["Filter: tenant, client,<br/>document status ready,<br/>optional source type"]
    flt --> emb["Embed the query"]
    emb --> vec["Vector search: top 20<br/>by cosine distance"]
    flt --> fts["Full-text search: top 20<br/>websearch_to_tsquery, ts_rank_cd"]
    vec --> rrf["Reciprocal rank fusion<br/>score = sum of 1 / (60 + rank)"]
    fts --> rrf
    rrf --> topk["Take the top k (default 8)"]
    topk --> bud["Trim to a token budget (3000)"]
    bud --> res(["Chunks with document title,<br/>source type and score"])
```

Hybrid search matters because vector search finds paraphrases ("my parcel arrived broken" matches a
shipping-damage policy) while full-text search finds exact terms (product names, figures). The
[golden question evaluation](#13-retrieval-quality-golden-questions) measures how well this works.

### 9.3 The AI gateway

Every model call goes through one function, `ai.gateway.complete`, so routing, budgets, retries,
validation and usage recording behave the same for every feature.

```mermaid
flowchart TD
    start["complete(task, messages, schema)"] --> hs{"Hard stop on and<br/>spend at or over budget?"}
    hs -->|yes| be["402 Monthly AI budget reached"]
    hs -->|no| rt["Load the tenant's route for the task<br/>(primary and optional fallback)"]
    rt --> nr{"Route and active<br/>connection found?"}
    nr -->|no| e409["409 Set up a model in AI models"]
    nr -->|yes| act{"Hard stop active?"}
    act -->|yes| pr{"Target has a known price?"}
    pr -->|no, none left| unp["409 No known price,<br/>hard stop cannot be enforced"]
    pr -->|yes| call
    act -->|no| call["Call the provider adapter<br/>(key decrypted in memory only)"]
    call --> tr{"Transient error<br/>timeout, 429, 5xx?"}
    tr -->|yes, up to 3 attempts| call
    tr -->|exhausted| nxt
    call --> val{"Structured output<br/>valid against the schema?"}
    val -->|no, up to 2 repair retries<br/>with feedback| call
    val -->|still invalid| waste["Record the wasted tokens"]
    waste --> nxt
    nxt{"Fallback target<br/>left?"} -->|yes| call
    nxt -->|no| e502["502 with a safe message"]
    val -->|yes| rec["Record usage: tokens, latency, cost<br/>(sum of every attempt)"]
    rec --> done(["Return result"])
    dl["300 second deadline<br/>covers the whole call"] -.-> call
```

**Provider adapters** (`ai/providers.py`)

| Provider | Endpoint | Structured output | Notes |
| --- | --- | --- | --- |
| `openai`, `openai_compatible` | `{base}/chat/completions` | `response_format: json_object` plus the schema in a system message | `openai` defaults to `https://api.openai.com/v1`; compatible endpoints need a base URL |
| `anthropic` | `{base}/v1/messages` | a `respond` tool whose input is the JSON (`tool_choice: auto` plus an instruction, because current models reject a forced tool choice) | `temperature` is omitted for models that reject it and capped at 1.0 for the rest |
| `ollama` | `{base}/api/chat` | native `format` schema | needs a reachable base URL; no key; priced at $0 |

**Pricing and cost.** `cost = (tokens_in × input_price + tokens_out × output_price) / 1,000,000`,
using `model_pricing`. A model with no price gets `cost = NULL` ("unpriced").

**Budget** (`ai/budget.py`, FR-BYOM-05): spend is the sum of this calendar month's (UTC) priced
`usage_logs`; unpriced calls are counted separately and never added.

```mermaid
stateDiagram-v2
    [*] --> NoBudget
    NoBudget --> UnderBudget: admin sets a budget
    UnderBudget --> Warning: spend reaches 80 percent
    Warning --> Reached: spend reaches 100 percent
    UnderBudget --> NoBudget: admin clears the budget
    Reached --> Blocked: hard stop is on
    Reached --> WarningOnly: hard stop is off
    Blocked --> UnderBudget: budget raised or a new month starts
    WarningOnly --> UnderBudget: budget raised or a new month starts
    note right of Blocked
        Gateway refuses the call (402),
        no model request is made,
        nothing is recorded.
    end note
```

The check happens before the call and the call's own cost is only known afterwards, so the call
that crosses the limit (and any requests already in flight) can overshoot slightly; the next call
is refused. The UI also shows a **pre-flight estimate** (`GET /ai/usage/estimate`): it builds the
real prompt without calling the model and reports estimated input tokens and the maximum cost.

### 9.4 Strategy generation

```mermaid
sequenceDiagram
    autonumber
    participant UI as Strategy tab
    participant S as POST /clients/:id/strategies
    participant R as Retrieval
    participant G as AI gateway
    participant P as Provider
    participant DB as PostgreSQL

    UI->>S: month (YYYY-MM)
    S->>S: role check, client exists and is active
    S->>R: search (goals + industry + "monthly marketing strategy"), top 8, brand profile excluded
    R-->>S: chunks
    S->>S: build prompt: rules, brand profile, facts, sources in delimited blocks, JSON schema
    S->>G: complete(task strategy, schema StrategyPlan), then TaskPlan, then CalendarPlan
    G->>P: call (retry, repair, fallback)
    P-->>G: JSON plan
    G->>DB: usage row (tokens, latency, cost) per call
    G-->>S: validated plans + total cost
    S->>DB: lock the client row, next version number, insert strategy, tasks and calendar
    S->>DB: audit row, commit
    S-->>UI: strategy (plan, sources, tokens, cost)
```

- **Prompt order:** system rules, brand profile, client facts (name, industry, goals, month),
  retrieved chunks as `<source id="…" title="…">` blocks, then the JSON schema.
- **Three stages**, each its own model call on the `strategy` route with its own repair retries:
  the plan, then the tasks that carry it out, then the 30-day calendar. Stages two and three read
  the earlier output as delimited data, and a failure in any stage stores nothing.
- **Plan output** (`StrategyPlan`): `summary`, `objectives[]` (title and KPIs), `channels[]` (name
  and rationale), `risks[]` (risk and mitigation).
- **Tasks and calendar** (saved with the version in the `strategy_tasks` and `calendar_items`
  tables): up to 25 tasks with priority, hours, suggested role, due date and dependencies on
  earlier tasks, and up to 40 calendar items with date, channel, format, topic, keyword, call to
  action and funnel stage. The model answers with relative days; the server turns them into dates
  inside the strategy month. Calendar channels must be among the plan's channels.
- **Versioning:** regenerating creates a new version for that client and month, assigned under a
  row lock so concurrent requests queue instead of colliding.
- **Background job:** `POST /clients/{id}/strategies` answers `202` with a `job_id` and a Celery
  worker writes the strategy. Follow it with `GET /jobs/{id}` or its SSE stream (progress 5 percent
  after facts and sources, 40 after the plan, 70 after the tasks, 95 after the calendar, 100 when
  saved); `result_ref.strategy_id` is the new
  version. `DELETE /jobs/{id}` cancels it at the next checkpoint: no strategy is stored, and the
  model calls already made stay in the usage log.
- **Safe retries:** send an `Idempotency-Key` header and a retried request returns the same job
  (and its strategy once finished) without calling the model again; the same key with another
  client or month gets a 422. The web app sends a key until the job is created.
- **Failure behaviour:** a failed or invalid generation stores nothing; the job ends `failed` with
  the message (budget reached, no route, unpriced model under a hard stop, or a provider or schema
  failure), and the UI shows it with a link to **AI models** where relevant.

### 9.5 Content

```mermaid
flowchart LR
    CI["Calendar item<br/>or free-form brief"] --> J["Content job<br/>(202, SSE progress)"]
    J --> D["Outline then draft (blog)<br/>or one post (social)"]
    D --> V["Voice score<br/>rules + judge"]
    V --> P["Piece with variation A<br/>status: draft"]
    P --> S["SEO analysis<br/>score, proposals, links"]
    P --> X["Variations B to E<br/>winner, results"]
    P --> W["submit, approve, publish<br/>export"]
    W --> K["Knowledge index<br/>(approved text)"]
```

- **Generation** is a background job like a strategy (`POST /clients/{id}/content`, `202`, a
  `job_id`, progress over SSE, `Idempotency-Key`). A blog post is two `content` calls, an outline and
  then the draft from it, and a draft outside 800 to 2000 words is asked again once with its word
  count. A social post is one call that is given the platform's rules; one over the limit or with too
  many hashtags is asked again, then cut on a word boundary with a warning. A link counts as 23
  characters on X. Brand profile and sample text, banned and required terms, and the retrieved
  sources are in every prompt as delimited data.
- **Voice score** (`content/voice.py`, `content/judge.py`): banned and required terms are matched as
  whole words in code, and the `analysis` model judges the free-text rules and the sample. They share
  the score 60 to 40. With no judge model the score is the rules alone and says so; with no brand
  profile there is no score. Scoring never fails a piece.
- **SEO score** (`content/seo.py`): nine weighted checks for a blog post, three for a social post,
  weights adding up to 100, each with a plain-words reason. The weights and thresholds are constants at
  the top of the file. `POST /content/{id}/seo-analysis` also asks the model for titles and meta
  descriptions and suggests internal links from the pages of the client's latest website audit (status
  200, no redirect, not already linked), and saves the report with the piece.
- **Scores follow the text.** Editing the text, title, keyword or meta description scores again: the
  SEO score in code, and the voice score when the text changed. The edit is saved first, so the judge's
  model call holds no lock, and its result is kept only if the text is still the one it judged.
- **Variations** (`content/generator.py`, `api/v1/content_variations.py`): `POST /content/{id}/variations`
  writes up to four more versions, each differing in its hook, tone or call to action, and keeps those
  made if the model stops part way. Choosing a winner unmarks the old one in the same step under the
  piece's lock, so two people choosing at once leave exactly one. The winner is the piece's text, so an
  approved piece goes back to review, and the new text is scored. Results notes are typed by hand, by the
  author or a manager, also after publishing.
- **Workflow**: draft, review, approved, published. Members submit their own drafts; managers and
  admins approve, send back and publish (the address of the published post can be recorded by hand).
  Approved text is added to the client's knowledge index, and leaves it when the piece is edited or sent
  back.
- **Export**: Markdown with a front matter block, or an HTML page built by an allow-listed renderer and
  shown in a sandboxed frame; generated text is never turned into HTML in the browser.

---

## 10. Frontend architecture

```mermaid
flowchart TB
    subgraph routes["Routes (app/)"]
        auth["(auth): login, register, accept-invite"]
        appr["(app): dashboard, clients, clients/[id],<br/>settings/ai, settings/agency, usage, team"]
        ah["api/auth/*: route handlers"]
    end
    subgraph shell["App shell"]
        gate["SessionGate:<br/>restore session from cookie,<br/>redirect when signed out"]
        nav["Sidebar built from a<br/>role-aware nav table"]
        sw["Agency switcher, user menu, breadcrumb"]
    end
    subgraph feat["Feature components"]
        f1["clients, knowledge, strategy"]
        f2["ai (connections, routing), budget, usage"]
        f3["dashboard (stats, getting started),<br/>settings (agency), team"]
    end
    subgraph data["Data layer (lib/)"]
        q["TanStack Query hooks<br/>lib/queries/*"]
        api["apiFetch: Bearer token,<br/>silent refresh on 401, problem+json errors"]
        ss["Zustand session store<br/>access token + me, memory only"]
    end

    appr --> gate --> shell
    shell --> feat
    feat --> q --> api
    api --> ss
    api -->|"/api/*"| be["FastAPI (via Next.js rewrite)"]
    auth --> ah
    ah -->|"token calls, cookie"| be
```

| Concern | Approach |
| --- | --- |
| **Auth flow** | `(auth)` pages post to `/api/auth/*` route handlers, which call FastAPI and store the refresh token in an `HttpOnly` cookie; the browser only ever receives the short-lived access token |
| **Session** | A Zustand store holds the access token and `/me` in memory. `SessionGate` restores it on load and redirects signed-out users to `/login?next=…` (the `next` value is validated by `safe-next`) |
| **API client** | `apiFetch` adds the Bearer token, retries once after a silent refresh on 401 (concurrent refreshes share one request), and turns `problem+json` into typed `ApiError`s |
| **Server state** | TanStack Query hooks per resource (`lib/queries`): clients, brand profile, documents, strategies, AI connections and routes, usage, budget, tenants, members and invites, agency settings |
| **Navigation** | One declarative table in `lib/nav.ts` says which role sees which item; it mirrors the API's role checks |
| **Forms** | react-hook-form with zod schemas; server errors are shown inline |
| **UI** | shadcn/ui on Base UI, Tailwind 4, dark monochrome theme; every clickable shows a pointer cursor |
| **Pages** | Dashboard (getting-started checklist for admins and managers, New client button, role-aware stat strip, recent clients), Clients list, Client page (Overview, Brand profile, Knowledge, Strategy, Content, Audits, Social, Competitors, Analytics tabs; strategies and content show grounding warnings; a piece shows its scores with their reasons, SEO suggestions it applies in a click, and its variations side by side), AI models (connections, per-task routing, budget), Usage (summary, daily cost chart, breakdowns), Team (admins: members, roles, invites), Agency (admins: name and white-label branding) |
| **Accessibility** | The Playwright suite scans the sign-in, register and app pages and the New client dialog with axe against WCAG 2.1 A and AA; in-text links are underlined and text meets the contrast ratio |

The Knowledge tab follows indexing over those streams (`lib/api/job-stream.ts`), through the same
`/api` proxy, and shows a progress bar. It follows at most three jobs at once, because browsers
limit connections per origin. Polling stays as the fallback: every 2 seconds while any document
being indexed has no stream delivering (including the automatic brand profile document, which has
no job), and every 15 seconds when all of them are streaming.

---

## 11. API reference

Base path `/api/v1`. Interactive docs: `/docs` (Swagger UI) and `/openapi.json`. "Any" means any
signed-in member of the agency; roles are listed in [section 7.4](#74-roles-and-permissions).

| Area | Method and path | Who | Purpose |
| --- | --- | --- | --- |
| Health | `GET /health`, `GET /ready` | public | Liveness; readiness checks Postgres and Redis |
| Auth | `POST /auth/register` | public | Create an agency and its first admin |
| | `POST /auth/login` | public | Sign in (rate limited) |
| | `POST /auth/refresh` | refresh token | Rotate the token pair |
| | `POST /auth/logout` | refresh token | Revoke the refresh token |
| | `POST /auth/switch-tenant` | any | Move to another agency you belong to |
| | `POST /auth/accept-invite` | invite token | Join an agency |
| | `POST /auth/stream-ticket` | any | 60-second single-use ticket for opening an SSE stream or the board's WebSocket |
| Live board | `WebSocket /ws/tasks?ticket=` | any (ticket) | Board events (`task.created`, `task.updated`, `task.deleted`, `comment.created`) and who is on the board. Read only: changes still go through the REST routes. Closes `4401` (bad origin, ticket or used ticket), `4403` (no longer a member) or `4408` (frame over 4 KB or more than 20 a second) |
| Me | `GET /me`, `GET /me/tenants` | any | Current identity; agencies you belong to |
| Members | `GET /members`, `PATCH`/`DELETE /members/{id}` | admin | List, change role or status, remove |
| | `POST /members/invite`, `GET /members/invites`, `DELETE /members/invites/{id}` | admin | Create, list, revoke invites |
| Agency | `GET /tenant` | any | Agency name, plan and branding |
| | `PATCH /tenant`, `PUT /tenant/branding` | admin | Rename; set logo URL, primary color, report footer |
| Audit | `GET /audit-log` | admin | Immutable activity log |
| Clients | `GET /clients`, `GET /clients/{id}` | any | List (paginated), read |
| | `POST /clients`, `PATCH /clients/{id}`, `DELETE /clients/{id}` | admin, manager | Create, edit, archive |
| | `GET`/`PUT /clients/{id}/brand-profile` | read: any, write: admin, manager | Brand profile |
| Knowledge | `GET /clients/{id}/documents` | any | List documents |
| | `POST /clients/{id}/documents` | admin, manager | Upload a file (multipart) or paste text (JSON); returns a `job_id`; accepts `Idempotency-Key` |
| | `POST /documents/{id}/reindex`, `DELETE /documents/{id}` | admin, manager | Re-index (returns a `job_id`, accepts `Idempotency-Key`), delete |
| | `POST /clients/{id}/search` | any | Hybrid search |
| Strategies | `POST /clients/{id}/strategies` | admin, manager | Queue a new version (`202`, `job_id`); accepts `Idempotency-Key` |
| | `GET /clients/{id}/strategies`, `GET /strategies/{id}` | any | List, read |
| | `POST /strategies/{id}/approve` | admin, manager | Approve a version; the earlier approved one is superseded |
| | `GET /strategies/{id}/tasks`, `GET /strategies/{id}/calendar` | any | The version's tasks and 30-day calendar |
| | `PATCH /strategy-tasks/{id}`, `PATCH /calendar-items/{id}` | admin, manager | Edit a task, or edit or move a calendar item |
| Content | `POST /clients/{id}/content` | any | Queue a piece, from a calendar item or a brief (`202`, `job_id`); accepts `Idempotency-Key` |
| | `GET /clients/{id}/content`, `GET /content/{id}` | any | List (filters, cursor paging), read with its variations |
| | `PATCH /content/{id}` | author of a draft, admin, manager | Edit title, keyword, meta description or text; scores are recomputed |
| | `POST /content/{id}/submit` | author, admin, manager | Send a draft for review |
| | `POST /content/{id}/request-changes`, `/approve`, `/publish` | admin, manager | Review steps; publish accepts an optional address |
| | `GET /content/{id}/export?format=md\|html` | any | Download the selected text |
| | `POST /content/{id}/seo-analysis` | any | SEO score with reasons, title and meta proposals, internal links |
| | `POST /content/{id}/variations` | author of a draft, admin, manager | Write 1 to 4 more variations |
| | `POST /content/{id}/variations/{label}/select` | author of a draft, admin, manager | Mark the winner |
| | `PATCH /content/{id}/variations/{label}` | author, admin, manager | Type in the results |
| Jobs | `GET /jobs`, `GET /jobs/{id}` | any | List (paginated, filter by `status` and `type`), read |
| | `DELETE /jobs/{id}` | admin, manager | Cancel a queued or running job |
| | `GET /jobs/{id}/events?ticket=…` | ticket or bearer | Server-Sent Events: current state, then each change until done |
| AI connections | `GET`/`POST /ai/connections`, `POST /ai/connections/{id}/test`, `DELETE /ai/connections/{id}` | admin, manager | Manage connections; Test lists models |
| AI routing | `GET`/`PUT /ai/routes` | admin, manager | Per-task model routing with fallback |
| Usage | `GET /ai/usage?group_by=day\|client\|task\|model&days=30` | admin, manager | Usage and cost analytics |
| Budget | `GET /ai/budget` | admin, manager | Spend and status |
| | `PUT /ai/budget` | admin | Set monthly budget and hard stop |
| | `GET /ai/usage/estimate` | admin, manager | Pre-flight cost estimate |

Errors are RFC 7807 `application/problem+json`: `{ "status", "title", "detail" }`. A 429 from a rate limit also carries a `Retry-After` header.

---

## 12. Testing and CI

| Layer | Tooling | What it covers | Count |
| --- | --- | --- | --- |
| API unit and integration | pytest, real Postgres and Redis, real embeddings | auth, RBAC, tenants and branding, invites, clients, knowledge and retrieval, jobs and SSE, rate limits, AI connections and gateway, provider contracts (streaming and embeddings against recorded responses), budget, strategies and grounding, tasks and calendar, content (generation, platform limits, voice and SEO scores, variations, workflow, export), the Kanban board, comments and notifications, team analytics, reports (data, charts, insights, PDF, share links), WordPress, Trello and Asana, the live-updates socket (tickets, origin, fan-out between processes, presence, limits), audit log, logging and redaction, prompt safety, SSRF guard, worker model registration | 1445 tests (incl. isolation and eval), 96.5% coverage |
| Database isolation | pytest as the non-owner role | forced RLS on every tenant table: own rows visible, other tenants' invisible, no-context default deny, cross-tenant insert/update/delete refused, pooled-connection safety | in `tests/isolation/` |
| Static checks | ruff, mypy, ESLint, `tsc` | lint, types | CI gates |
| Web unit | Vitest + Testing Library | components, hooks, schemas, nav rules, job streaming | 869 tests |
| End to end | Playwright (Chromium) against the full stack and a stub LLM | AI models and usage; budget warning, hard stop and recovery; client section with knowledge; strategy with sources and cost; calendar item to content and the content workflow; dashboard checklist and agency settings; live indexing progress; WCAG 2.1 A and AA axe scans; scores with reasons, SEO suggestions and variations, with an axe scan and a 360 px check; the Kanban board (drag, filters, send to); team analytics; reports, the PDF and share links; WordPress and the integration cards; a card changed in one browser window appearing in a second one | 20 tests |
| Load smoke | `apps/api/scripts/load_smoke.py` | 50 concurrent users on read endpoints plus 5 concurrent indexing jobs; p95 target 300 ms | run by hand |
| Retrieval quality | `rag_eval` | hit rate at k on a golden question set | runs inside pytest |

```bash
# API (CI also enforces 80% coverage: add --cov=app)
cd apps/api && uv run ruff check . && uv run mypy app && uv run pytest -q

# Load smoke test against a running API (use a development database). It spreads the users
# over several client processes. Run the API with several workers (uvicorn --workers 4): a
# single process serves about 100 req/s here. Indexing jobs share the CPU on one machine, so
# use --jobs 0 to measure read latency alone.
cd apps/api && uv run python scripts/load_smoke.py --base-url http://localhost:8000/api/v1

# Web
cd apps/web && pnpm lint && pnpm exec tsc --noEmit
cd apps/web && pnpm test            # on a small machine: pnpm exec vitest run --maxWorkers=2

# End to end (needs Postgres, Redis, the API, a worker and a built web app running; see below)
cd apps/web && pnpm build && pnpm start      # in one terminal
cd apps/web && pnpm e2e                       # in another
```

The e2e tests seed usage through SQL (`docker exec` locally, or `psql` when `E2E_DATABASE_URL` is
set) and run the API with `ALLOW_PRIVATE_BASE_URLS=true` because the stub LLM listens on
`127.0.0.1`.

Strategies are generated by the worker, so the worker needs the same setting and must be able to
reach that address. The Compose worker runs in a container, where `127.0.0.1` is not your machine,
so for the strategy and budget tests stop it (`docker compose stop worker`) and run a worker on the
host instead:

```bash
cd apps/api
ALLOW_PRIVATE_BASE_URLS=true uv run celery -A app.jobs.celery_app worker --pool=solo -l info
```

Without this the strategy and budget tests fail, because the worker cannot call the stub model.
Start the Compose worker again afterwards (`docker compose start worker`).

**Continuous integration** (`.github/workflows/ci.yml`) runs on every push to `main` and every
pull request:

```mermaid
flowchart LR
    push(["push or pull request"]) --> api["api job<br/>ruff, mypy, migrations,<br/>drift check, pytest with coverage,<br/>pip-audit"]
    push --> web["web job<br/>pnpm audit, eslint, typegen,<br/>tsc, vitest, build"]
    api --> e2e["e2e job<br/>needs api and web:<br/>build, warm embedding model,<br/>start API, worker and web,<br/>Playwright"]
    web --> e2e
    e2e -.->|on failure| art["upload traces and logs"]
```

---

## 13. Retrieval quality (golden questions)

`apps/api/rag_eval/` holds a small fixed corpus (8 documents for a fictional coffee roaster) and 18
golden questions, many of them paraphrased so keyword overlap alone does not answer them. The
script indexes the corpus for a throwaway tenant, runs each question through the real hybrid
retrieval (pgvector + full-text, reciprocal rank fusion) and reports **hit rate at k**: the share
of questions whose expected document is among the top k chunks. The tenant is deleted afterwards.

```bash
cd apps/api
uv run python -m rag_eval.run                      # hit@1, hit@3, hit@5 plus every miss
uv run python -m rag_eval.run --k 3 8 --min 0.85   # exit code 1 if hit@8 < 85%
```

It needs Postgres and `.env` like the API, but no worker or LLM key. To extend it, add a `.md`
file to `rag_eval/corpus/` and questions to `rag_eval/golden_questions.json` (`expected` is the
file name). Baseline with `BAAI/bge-small-en-v1.5` embeddings: hit@1 83%, hit@3 100%, hit@5 100%.
`tests/test_rag_eval.py` fails if hit@3 drops below 90%, so a retrieval regression shows up in CI.
The corpus is small and clean, so this guards against regressions; it does not prove quality on
messy real documents.

---

## 14. Bring your own model

Open **AI models**, add a connection (OpenAI, Anthropic, Ollama or any
OpenAI-compatible base URL), press **Test** to list its models, then choose a connection and model
per task (`strategy`, `content`, `analysis`). API keys are encrypted at rest and write-only in the
UI. The monthly budget is on the same page, and per-call cost and tokens are on **Usage**.

Anthropic prices for the current Claude models are seeded; any model without a price is recorded
as "unpriced", and a hard-stopped budget refuses it because its spend cannot be counted.

### Local models (Ollama)

Model calls are made by the **API server**, not by your browser. So the URL you give an Ollama
connection must be reachable *from the machine the API runs on*. `http://localhost:11434` on your
laptop is not reachable from a cloud-hosted API.

Pick one of two setups:

**A. Run the API locally (simplest).** Start Ollama (`ollama serve`, default
`http://localhost:11434`), pull a model (`ollama pull llama3.1`), run the API as in the quick start
and add an Ollama connection with Base URL `http://localhost:11434`. If the API itself runs in a
container, use `http://host.docker.internal:11434` instead. The API refuses loopback and
private-network base URLs by default (so a tenant cannot point it at internal services), so set
`ALLOW_PRIVATE_BASE_URLS=true` in `.env` for this setup. Link-local and cloud-metadata addresses
(`169.254.x.x`) are refused even then.

**B. Use a cloud-hosted API with a tunnel.** Expose Ollama through a tunnel and use the public URL
as the Base URL:

```bash
# Cloudflare Tunnel
cloudflared tunnel --url http://localhost:11434
# or ngrok (Ollama checks the Host header)
ngrok http 11434 --host-header="localhost:11434"
```

Paste the printed `https://…` address into **Base URL**. Ollama has no authentication of its own, so
anyone who has the tunnel URL can use your model. Treat the URL as a secret, put the tunnel behind
access control where your provider supports it, and stop it when you are done. Quick tunnel URLs
change on every restart, so update the connection when that happens.

Notes:

- No API key is needed for Ollama; the key field is hidden for that provider.
- **Test** calls `GET {base}/api/tags`; if it fails, the error is shown on the connection.
- Structured output (strategy JSON) uses Ollama's native `format` schema, so pick a model that
  follows JSON instructions reliably. Small models may fail schema validation more often.
- Local models cost nothing: Ollama calls are recorded at $0.00, so they appear in the usage
  dashboard (tokens and latency) but add nothing to the monthly budget.

---

## 15. Status and roadmap

The SRS delivers the product in six phases. Phases 1 to 5 are complete: the foundation, the AI core, the audit engine, the generators, and collaboration and reports.

```mermaid
flowchart LR
    p1["Phase 1<br/>Foundation<br/>DONE"] --> p2["Phase 2<br/>AI core<br/>DONE"]
    p2 --> p3["Phase 3<br/>Audit engine<br/>crawler, SEO, PageSpeed,<br/>social, competitors, Google"]
    p3 --> p4["Phase 4<br/>Generators<br/>tasks, 30-day calendar,<br/>content, SEO scoring"]
    p4 --> p5["Phase 5<br/>Collaboration and reports<br/>Kanban, real time, PDF,<br/>WordPress, Trello, Asana"]
    p5 --> p6["Phase 6<br/>Polish<br/>seed data, accessibility,<br/>performance, docs, demo"]
    classDef done fill:#1f6f43,stroke:#14502f,color:#ffffff
    class p1,p2,p3,p4,p5 done
```

| Phase | Focus | State |
| --- | --- | --- |
| 1. Foundation | Monorepo, Compose stack, auth, tenants, RBAC, RLS, isolation tests, CI | Done (deployment not done) |
| 2. AI core | AI gateway and BYOM UI, RAG ingestion and retrieval, usage tracking | Done: a strategy runs on the user's own key with sources and cost recorded |
| 3. Audit engine | Crawler, SEO checks, PageSpeed, social import, competitors, Google OAuth | Done: website, social and competitor audits with AI insights, Google Analytics and Search Console, and audit results in the client's RAG index |
| 4. Generators | Tasks, 30-day calendar, content, variations, SEO scoring, SSE progress | Done: audit to strategy to calendar to content works end to end, with sources and cost shown at each step; WordPress publishing and pushing tasks to the board came in Phase 5 |
| 5. Collaboration and reports | Kanban, real-time, analytics, PDF reports, WordPress, Trello, Asana | Done: the board with live updates and presence in two windows, comments and notifications, team analytics, white-label PDF reports with month-over-month charts and share links, WordPress, Trello and Asana. Sending to a real Trello or Asana account and a real hosted WordPress site are still to check by hand |
| 6. Polish | Seed data, accessibility, performance, docs, pitch | Not started (axe accessibility checks and a load smoke test already exist) |

**Known gaps in what exists**

- Not yet checked by hand: demo steps 5 and 6 with a real model key, AI report insights with a real key, and the end-to-end demo run. The end-to-end tests use a stub model.
- Not yet checked against real accounts: sending to Trello and Asana (sign-in was checked against the real servers), and publishing to a real hosted WordPress site (checked on a local WordPress with Yoast and Rank Math). The PDF's visual look and presence with two different people are also still to check by eye. See `docs/phase-5/manual-checks.md`.
- Variation results are typed in, not imported or charted.
- A new variation is scored when it is chosen as the winner, not when it is written, so the others show no score; the judge costs one model call each time a text edit changes the text.
- Variations are written inside the request (one model call each), so four blog variations can take a minute; they are not a background job.
- Internal link suggestions cover the pages of the client's latest website audit, which a crawl caps at 100. A link is added at the end of the text, not at the best place in it.
- Past content and approved strategies are searchable but retrieval does not rank them above other sources (the plan left this to a decision).
- While the Google Cloud app is in Testing mode, Google expires refresh tokens after about 7
  days; the Analytics tab then asks an admin to reconnect and keeps showing the last numbers.
- Automatic brand profile indexing does not create a job, so that document is polled.
- Rate limits allow requests when Redis is unreachable, by design.
- Knowledge auto-indexes the brand profile, audit summaries and approved strategies through
  `rag.auto_docs.sync_auto_document`, and approved content does too.
- Tenants cannot yet enter their own model prices; models without a seeded price are "unpriced".
- No deployment configuration is included yet (local Docker Compose only).

---

## 16. Troubleshooting

| Symptom | Cause and fix |
| --- | --- |
| API tests or Playwright cannot connect | Postgres or Redis is not running: `docker compose up -d postgres redis` (start Docker Desktop first on Windows) |
| First upload or search is slow | The embedding model downloads once (about 30 s); later runs are fast |
| Documents stay `pending` | The Celery worker is not running, or it is an older copy than the API; start (or restart) it as in the quick start. After pulling changes, restart both the API and the worker, and run `uv run alembic upgrade head` |
| `429 Too Many Requests` with `Retry-After` | A per-user or per-tenant rate limit was hit; wait the number of seconds in the header |
| An SSE stream returns 401 | Stream tickets last 60 seconds and work once; request a new one from `POST /auth/stream-ticket` |
| Test button says private and loopback addresses are not allowed | Expected for `localhost`; set `ALLOW_PRIVATE_BASE_URLS=true` (local use) or use a tunnel |
| "This model has no known price, so the hard stop cannot be enforced" | The model is not in `model_pricing`; turn the hard stop off or use a priced model |
| "Set up a model for the strategy task" (409) | Add a connection and a `strategy` route under **AI models** |
| Vitest times out on a small machine | Run `pnpm exec vitest run --maxWorkers=2` |
| `tsc` cannot find `LayoutProps` on a fresh checkout | Run `pnpm exec next typegen` first |
| Migration says `app_user` role or RLS errors | Apply migrations with `DATABASE_URL_DIRECT` (owner), run the API with `DATABASE_URL` (`app_user`) |
