"""Seed the demo agency through the public API (Phase 6, part 1).

    cd apps/api
    uv run python seed/seed_demo.py --base-url http://localhost:8000/api/v1

Creates the agency "Harbor & Pine Studio" with an admin, a manager and a member, one client with a
brand profile, and a populated board. Everything goes through the same endpoints the web app uses,
so RBAC, validation and RLS apply. Safe to run twice: it logs in instead of registering and skips
what already exists. --reset deletes the agency first. Needs no model key, but the worker must be
running. Run it against a development database.
"""

import argparse
import sys
import time
from datetime import date, timedelta

import httpx

PASSWORD = "DemoPass-2026!"
AGENCY = "Harbor & Pine Studio"
ADMIN = "admin.demo@example.com"
PEOPLE = {"manager": "manager.demo@example.com", "member": "member.demo@example.com"}

CLIENT = {
    "name": "Juniper Coffee Roasters",
    "website_url": "https://juniper-coffee.example.com",
    "industry": "Specialty coffee",
    "goals": [
        "Grow online subscriptions",
        "Rank for 'single origin coffee'",
        "Build a weekly newsletter",
    ],
}
BRAND = {
    "voice": "Warm, curious, plain-spoken",
    "tone": "Friendly and confident",
    "audience": "Home brewers aged 25 to 45 who care where their coffee comes from",
    "keywords": ["single origin", "small batch", "fresh roasted", "pour over"],
    "do_rules": ["Name the farm or region", "Give a brewing tip in every post"],
    "dont_rules": ["No hype words like 'ultimate'", "No health claims"],
    "banned_terms": ["cheap", "best ever"],
    "required_terms": ["Juniper"],
    "sample_text": (
        "Our Huila lot lands this week: red apple, brown sugar, a clean finish. "
        "Roasted on Tuesday, shipped on Wednesday."
    ),
}

# (title, description, status, priority, assignee role or None, due in days, effort hours)
CARDS = [
    (
        "Write the spring blend launch email",
        "Subject line, hero image, one call to action.",
        "todo",
        "p1",
        "member",
        3,
        3,
    ),
    (
        "Refresh product page titles",
        "Add the origin and roast level to each title.",
        "todo",
        "p2",
        "member",
        7,
        2,
    ),
    (
        "Fix missing alt text on the shop page",
        "Found in the website audit; 14 images.",
        "doing",
        "p1",
        "member",
        2,
        1.5,
    ),
    (
        "Draft blog: how to brew a better pour over",
        "1,200 words, target keyword 'pour over coffee'.",
        "doing",
        "p2",
        "manager",
        5,
        4,
    ),
    (
        "Review the Instagram calendar for this month",
        "Check tone against the brand profile.",
        "review",
        "p3",
        "manager",
        1,
        1,
    ),
    (
        "Approve this month's strategy",
        "Approve version 1 so tasks can be pushed.",
        "review",
        "p2",
        "manager",
        0,
        0.5,
    ),
    (
        "Set up the newsletter sign-up form",
        "Embed on the home page and the blog.",
        "done",
        "p2",
        "member",
        -4,
        2,
    ),
    (
        "Collect customer reviews for the site",
        "Ask the ten most recent subscribers.",
        "done",
        "p4",
        None,
        -9,
        1,
    ),
]


def die(message: str) -> None:
    print(f"error: {message}", file=sys.stderr)
    raise SystemExit(1)


def check(r: httpx.Response, what: str) -> httpx.Response:
    if r.status_code >= 400:
        die(f"{what}: {r.status_code} {r.text[:300]}")
    return r


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def sign_in(http: httpx.Client, email: str) -> str | None:
    r = http.post("/auth/login", json={"email": email, "password": PASSWORD})
    return str(r.json()["access_token"]) if r.status_code == 200 else None


def ensure_admin(http: httpx.Client) -> str:
    token = sign_in(http, ADMIN)
    if token:
        return token
    r = check(
        http.post(
            "/auth/register", json={"email": ADMIN, "password": PASSWORD, "tenant_name": AGENCY}
        ),
        "register",
    )
    print(f"registered {AGENCY}")
    return str(r.json()["access_token"])


def ensure_person(http: httpx.Client, admin: dict[str, str], email: str, role: str) -> None:
    if sign_in(http, email):
        return
    r = check(
        http.post("/members/invite", json={"email": email, "role": role}, headers=admin),
        f"invite {role}",
    )
    check(
        http.post(
            "/auth/accept-invite", json={"token": r.json()["invite_token"], "password": PASSWORD}
        ),
        f"accept invite {role}",
    )
    print(f"added {role} {email}")


def seed_branding(http: httpx.Client, admin: dict[str, str]) -> None:
    """A footer and a brand colour, so the report PDF shows the white-label look."""
    body = {
        "primary_color": "#1f6f43",
        "report_footer": f"{AGENCY} · Portland · hello@harborpine.example",
    }
    check(http.put("/tenant/branding", json=body, headers=admin), "branding")


def ensure_client(http: httpx.Client, admin: dict[str, str]) -> str:
    listed = check(http.get("/clients", headers=admin), "list clients").json()["items"]
    found = next((c for c in listed if c["name"] == CLIENT["name"]), None)
    if found:
        return str(found["id"])
    client_id = check(http.post("/clients", json=CLIENT, headers=admin), "create client").json()[
        "id"
    ]
    check(
        http.put(f"/clients/{client_id}/brand-profile", json=BRAND, headers=admin), "brand profile"
    )
    print(f"added client {CLIENT['name']}")
    return str(client_id)


def seed_board(http: httpx.Client, admin: dict[str, str], client_id: str) -> None:
    existing = check(
        http.get("/tasks", params={"client_id": client_id, "limit": 100}, headers=admin),
        "list tasks",
    )
    have = {t["title"]: t for t in existing.json()["items"]}
    people = {
        a["role"]: a["user_id"]
        for a in check(http.get("/tasks/assignees", headers=admin), "assignees").json()["items"]
        if a["email"] in PEOPLE.values()
    }
    today = date.today()
    for title, description, status, priority, role, due, effort in CARDS:
        if title in have:
            continue
        body = {
            "client_id": client_id,
            "title": title,
            "description": description,
            "status": status,
            "priority": priority,
            "assignee_id": people.get(role) if role else None,
            "due_date": (today + timedelta(days=due)).isoformat(),
            "effort_hours": effort,
        }
        check(http.post("/tasks", json=body, headers=admin), f"create card {title!r}")
        print(f"added card {title!r}")
    if have:
        return  # comments went in with the cards on the first run
    tasks = check(
        http.get("/tasks", params={"client_id": client_id, "limit": 100}, headers=admin),
        "list tasks",
    )
    by_title = {t["title"]: t["id"] for t in tasks.json()["items"]}
    manager = people.get("manager")
    comments = [
        (
            "Fix missing alt text on the shop page",
            "Started on this. Product shots first, then the banner images.",
            [],
        ),
        (
            "Approve this month's strategy",
            "Can you look at the channel mix before Friday?",
            [manager] if manager else [],
        ),
    ]
    for title, text, mentions in comments:
        check(
            http.post(
                f"/tasks/{by_title[title]}/comments",
                json={"body": text, "mentions": mentions},
                headers=admin,
            ),
            f"comment on {title!r}",
        )
    print("added 2 comments")


DOCUMENTS = [
    (
        "Juniper brand story",
        "Juniper Coffee Roasters is a small-batch roaster in Portland. We buy single origin lots "
        "directly from farms, pay before harvest, and roast to order every Tuesday. Orders ship "
        "on Wednesday so coffee arrives within five days of roasting. Our voice is warm and "
        "plain-spoken. We name the farm, give one brewing tip, and never use hype words.",
    ),
    (
        "Sourcing and sustainability",
        "This season's lots: Huila, Colombia (red apple, brown sugar) and Yirgacheffe, Ethiopia "
        "(jasmine, lemon). We pay farms 30 percent above fair trade minimums and publish the price "
        "we paid for each lot. Packaging is compostable and shipping is carbon neutral.",
    ),
    (
        "Subscriptions FAQ",
        "Subscriptions ship every two or four weeks. You can pause, skip or cancel before the "
        "Monday cutoff. A 250 g bag costs 16 dollars and a 1 kg bag costs 52 dollars. The first "
        "bag of a new subscription ships with a free brewing guide.",
    ),
]


def seed_knowledge(http: httpx.Client, admin: dict[str, str], client_id: str) -> None:
    """Indexed by the worker, so the strategy and content have real documents behind them."""
    have = check(http.get(f"/clients/{client_id}/documents", headers=admin), "documents")
    titles = {d["title"] for d in have.json()["items"]}
    for title, text in DOCUMENTS:
        if title not in titles:
            body = {"title": title, "text": text, "source_type": "brand_doc"}
            check(http.post(f"/clients/{client_id}/documents", json=body, headers=admin), title)
            print(f"added document {title!r}")


def wait_for_documents(http: httpx.Client, admin: dict[str, str], client_id: str) -> None:
    """The strategy's sources come from indexed chunks, so wait for the worker (up to 3 minutes)."""
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        items = check(http.get(f"/clients/{client_id}/documents", headers=admin), "docs").json()
        states = {d["status"] for d in items["items"]}
        if states <= {"ready"}:
            return
        if "failed" in states:
            die("a document failed to index; is the worker running and up to date?")
        time.sleep(2)
    die("documents are still not indexed after 3 minutes; is the Celery worker running?")


def seed_report(http: httpx.Client, admin: dict[str, str], client_id: str) -> None:
    """Built by the worker (the real PDF), for the current month."""
    have = check(http.get(f"/clients/{client_id}/reports", headers=admin), "reports")
    if have.json()["items"]:
        return
    month = date.today().strftime("%Y-%m")
    body = {"month": month}
    check(http.post(f"/clients/{client_id}/reports", json=body, headers=admin), "report")
    print(f"queued report for {month} (the worker builds it)")


def reset(http: httpx.Client) -> None:
    """Deletes the demo agency and everything in it, so the seed starts from nothing."""
    token = sign_in(http, ADMIN)
    if not token:
        return
    r = http.request("DELETE", "/tenant", json={"confirm_name": AGENCY}, headers=auth(token))
    check(r, "delete the demo agency")
    print(f"deleted {AGENCY}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-url", default="http://localhost:8000/api/v1")
    parser.add_argument("--reset", action="store_true", help="delete the demo agency first")
    args = parser.parse_args()
    with httpx.Client(base_url=args.base_url, timeout=30) as http:
        if args.reset:
            reset(http)
        admin = auth(ensure_admin(http))
        for role, email in PEOPLE.items():
            ensure_person(http, admin, email, role)
        seed_branding(http, admin)
        client_id = ensure_client(http, admin)
        seed_board(http, admin, client_id)
        seed_knowledge(http, admin, client_id)
        wait_for_documents(http, admin, client_id)
        me = check(http.get("/me", headers=admin), "me").json()
        people = check(http.get("/tasks/assignees", headers=admin), "assignees").json()["items"]
        manager = next((a["user_id"] for a in people if a["email"] == PEOPLE["manager"]), None)
        from generated import run  # noqa: PLC0415 - imports the app, which the API-only steps do not need

        run(me["tenant_id"], client_id, me["user_id"], manager)
        seed_report(http, admin, client_id)  # last: the report reads what run() just added
    print(f"done. Sign in as {ADMIN} / {PASSWORD}")


if __name__ == "__main__":
    main()
