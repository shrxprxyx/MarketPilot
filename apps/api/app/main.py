import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1 import (
    ai_budget,
    ai_connections,
    ai_routes,
    ai_usage,
    analytics,
    audit,
    audits,
    auth,
    clients,
    competitors,
    content,
    content_variations,
    content_workflow,
    google,
    health,
    integrations,
    jobs,
    knowledge,
    me,
    members,
    notifications,
    public_reports,
    ready,
    reports,
    social,
    strategies,
    strategy_items,
    task_comments,
    task_push,
    tasks,
    tenant,
    ws,
)
from app.config import settings
from app.core.errors import ProblemException, problem_exception_handler, unhandled_exception_handler
from app.core.logging import configure_logging
from app.core.middleware import RequestIDMiddleware
from app.realtime.hub import hub

configure_logging()
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    logger.info("Starting %s", settings.app_name)
    yield
    await hub.stop()
    logger.info("Stopping %s", settings.app_name)


app = FastAPI(title=settings.app_name, version="0.1.0", lifespan=lifespan)

app.add_middleware(RequestIDMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.add_exception_handler(ProblemException, problem_exception_handler)
app.add_exception_handler(Exception, unhandled_exception_handler)

app.include_router(health.router, prefix="/api/v1")
app.include_router(ready.router, prefix="/api/v1")
app.include_router(me.router, prefix="/api/v1")
app.include_router(auth.router, prefix="/api/v1")
app.include_router(clients.router, prefix="/api/v1")
app.include_router(members.router, prefix="/api/v1")
app.include_router(audit.router, prefix="/api/v1")
app.include_router(audits.router, prefix="/api/v1")
app.include_router(social.router, prefix="/api/v1")
app.include_router(competitors.router, prefix="/api/v1")
app.include_router(google.router, prefix="/api/v1")
app.include_router(ai_budget.router, prefix="/api/v1")
app.include_router(ai_connections.router, prefix="/api/v1")
app.include_router(ai_routes.router, prefix="/api/v1")
app.include_router(ai_usage.router, prefix="/api/v1")
app.include_router(knowledge.router, prefix="/api/v1")
app.include_router(strategies.router, prefix="/api/v1")
app.include_router(strategy_items.router, prefix="/api/v1")
app.include_router(tasks.router, prefix="/api/v1")
app.include_router(analytics.router, prefix="/api/v1")
app.include_router(reports.router, prefix="/api/v1")
app.include_router(public_reports.router, prefix="/api/v1")
app.include_router(integrations.router, prefix="/api/v1")
app.include_router(task_push.router, prefix="/api/v1")
app.include_router(task_comments.router, prefix="/api/v1")
app.include_router(notifications.router, prefix="/api/v1")
app.include_router(content.router, prefix="/api/v1")
app.include_router(content_workflow.router, prefix="/api/v1")
app.include_router(content_variations.router, prefix="/api/v1")
app.include_router(tenant.router, prefix="/api/v1")
app.include_router(jobs.router, prefix="/api/v1")
app.include_router(ws.router, prefix="/api/v1")
