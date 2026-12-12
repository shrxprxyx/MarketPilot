# app/db/base_imports.py
# This file exists solely to import all ORM models so that
# Base.metadata is populated before Alembic autogenerate runs.

from app.db.base import Base  # noqa: F401
from app.models.ai_connection import AIConnection  # noqa: F401
from app.models.audit import Audit, AuditFinding  # noqa: F401
from app.models.audit_log import AuditLog  # noqa: F401
from app.models.brand_profile import BrandProfile  # noqa: F401
from app.models.calendar_item import CalendarItem  # noqa: F401
from app.models.client import Client  # noqa: F401
from app.models.competitor import Competitor, CompetitorAnalysis  # noqa: F401
from app.models.content import ContentPiece, ContentVariation  # noqa: F401
from app.models.document import Document, DocumentChunk  # noqa: F401
from app.models.google import GoogleLink, Integration  # noqa: F401
from app.models.insight import AiInsight  # noqa: F401
from app.models.invite import Invite  # noqa: F401
from app.models.job import Job  # noqa: F401
from app.models.membership import Membership  # noqa: F401
from app.models.model_pricing import ModelPricing  # noqa: F401
from app.models.notification import Notification  # noqa: F401
from app.models.password_reset import PasswordResetToken  # noqa: F401
from app.models.refresh_token import RefreshToken  # noqa: F401
from app.models.report import Report  # noqa: F401
from app.models.social import SocialAccount, SocialDaily, SocialPost  # noqa: F401
from app.models.strategy import Strategy  # noqa: F401
from app.models.strategy_task import StrategyTask  # noqa: F401
from app.models.task import Task  # noqa: F401
from app.models.task_comment import TaskComment  # noqa: F401
from app.models.task_external_link import TaskExternalLink  # noqa: F401
from app.models.task_model_route import TaskModelRoute  # noqa: F401
from app.models.tenant import Tenant  # noqa: F401
from app.models.usage_log import UsageLog  # noqa: F401
from app.models.user import User  # noqa: F401
