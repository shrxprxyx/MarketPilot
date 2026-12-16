# Ten-minute demo script

Source: `srs/Software Requirements Specification.md` section 15.2 (eight steps, ten minutes).
It runs on the seeded demo agency, so it needs no model key and no third-party account. Where a step
would normally call a model, a site or another service, the script shows the seeded result and names
what the live version needs.

## Before you start (2 minutes, not part of the ten)

```
scripts/demo.sh --reset      # starts the stack, resets and seeds the demo agency
```

Open `http://localhost:3000`. Keep two browser windows ready (step 7). Sign in as:

| Role | Email | Password |
| --- | --- | --- |
| Admin | `admin.demo@example.com` | `DemoPass-2026!` |
| Manager | `manager.demo@example.com` | `DemoPass-2026!` |
| Member | `member.demo@example.com` | `DemoPass-2026!` |

What is seeded: the agency "Harbor & Pine Studio" (green brand colour, report footer), the client
"Juniper Coffee Roasters" with a brand profile and three knowledge documents, a finished website audit
(score 71, with last month's 64), a December strategy with 6 tasks and a 10-item calendar, an approved
blog post and a draft Instagram post with variations, eight board cards with two comments, usage rows,
and a December report. The sample strategy and content are labelled provider `sample`.

## Steps

### 1. The agency and the team (1 min)

- Sign in as the admin. The dashboard shows the getting-started checklist.
- **Team**: the manager and the member are listed. Show **Create invite**: an invitation is a link, and
  the roles are admin, manager and member.
- Say: every table carries a tenant id and Postgres row-level security isolates agencies, proven by the
  isolation tests in `apps/api/tests/isolation/`.
- Live version: register a new agency at `/register`, then invite a manager.

### 2. A client, its brand profile and its knowledge (1 min)

- **Clients**, then Juniper Coffee Roasters. **Brand profile**: voice, tone, audience, keywords and the
  do and don't rules.
- **Knowledge**: three documents, each indexed (chunked and embedded) by the worker. Paste or upload
  another to show the job progress.
- Say: the brand profile is indexed too, and search is hybrid (vector plus full text, fused with RRF).

### 3. Connect a model and route tasks (1 min)

- **AI models**: **Add connection** (OpenAI, Anthropic, Ollama or any OpenAI-compatible endpoint). The key
  is stored encrypted and never shown again. Show the per-task routing and the fallback.
- Say: the platform pays for no AI. The agency brings its own model, which is what keeps the platform's
  AI cost at zero.
- Needs a real key to complete live. Without one, show the form and the routing table only.

### 4. The website audit (2 min)

- Client, **Audits**: open the finished audit. Score 71, a score for each category and six findings,
  each with a fix. Open a finding.
- Show the comparison with the previous audit (64 to 71).
- Live version: **Run audit** on a public site shows live progress (a polite crawler: robots.txt, one
  request a second, 100 pages, behind an SSRF guard). It needs internet access, and PageSpeed needs its
  API key.

### 5. The strategy (2 min)

- Client, **Strategy**: summary, objectives with KPIs, channels and risks. Point at **Sources used**:
  the chunks the plan was written from, plus the model, tokens and cost.
- Show the tasks and the 30-day calendar. Press **Approve**, then **Push tasks to board**.
- Say: figures the model quotes are checked against the data, and a new version is kept next to the old.
- Live version: **Regenerate** runs as a background job with live progress and a cost estimate first.
  It needs a model key.

### 6. Content, variations and the SEO score (1 min)

- Client, **Content**: the approved blog post "How to brew a better pour over" with its SEO and voice
  scores (82 and 88) and variations A and B. Open the Instagram draft.
- **Publish to WordPress** opens the publish dialog.
- Live version: **Write it** from a calendar item needs a model key. Publishing needs a connected
  WordPress site (`docs/phase-5/06h-wordpress-smoke-test.md`). Without one, stop at the dialog.

### 7. The board in two windows (1 min)

- Window one: the admin on **Board**. Window two: the manager on **Board** in another browser or a
  private window. Both show "Live", and each shows the other in the presence list.
- Move a card with its status select in one window: it moves in the other within a second.
- Show a card's comments and the @mention, and the **Send to…** button (Trello, Asana).
- Fallback: if the socket is blocked the board says "Live updates are off" and refreshes every 30
  seconds.

### 8. The white-label report and the cost (1 min)

- Client, **Reports**: **Open** the December report. Show the audit score trend, the content chart
  against last month, then **Download PDF**: the agency's name, colour and footer, and no product name.
- **Share with the client** creates a link that works with no sign-in, and **Revoke** ends it.
- **Usage**: calls, tokens and estimated cost by day, client, task or model, and the monthly budget.
- Live version: AI insights in the report need a model key and add one `analysis` call to the usage.

## If something goes wrong

| Symptom | Do this |
| --- | --- |
| The report is missing or empty | `scripts/demo.sh --reset`, and make sure the worker is up (`docker compose ps`) |
| A card was moved by a rehearsal | `scripts/demo.sh --reset` puts the board back |
| The board says "Live updates are off" | Say so, and show that it still refreshes by itself |
| No model key | Stay on the seeded strategy and content, and say they are recorded sample data (SRS risk R-03) |

## Not shown in ten minutes

Rate limits, the audit log, the budget hard stop, Google Analytics and Search Console, the competitor
audit, the social import, Trello and Asana sending, and the accessibility scans. Each is in the README.
