from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints

CommentBody = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)
]


class CommentIn(BaseModel):
    body: CommentBody
    # Picked from the member list after `@`; the server never reads names out of the body.
    mentions: list[UUID] = []


class CommentPatch(BaseModel):
    body: CommentBody
    mentions: list[UUID] = []


class CommentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    task_id: UUID
    author_id: UUID | None
    body: str
    mentions: list[UUID]
    edited_at: datetime | None
    created_at: datetime


class CommentListOut(BaseModel):
    items: list[CommentOut]
    next_cursor: str | None


class NotificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    type: str
    body: str
    task_id: UUID | None
    read_at: datetime | None
    created_at: datetime


class NotificationListOut(BaseModel):
    items: list[NotificationOut]
    next_cursor: str | None


class UnreadCountOut(BaseModel):
    count: int
