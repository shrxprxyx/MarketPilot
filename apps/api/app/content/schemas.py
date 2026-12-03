"""SRS §10.1: the `content` task's output schemas. A blog post is written in two calls (an
outline, then the draft from it); a social post is one call."""
from pydantic import BaseModel, Field


class OutlineSection(BaseModel):
    heading: str = Field(min_length=1, max_length=200)
    points: list[str] = Field(min_length=1, max_length=8)


class BlogOutline(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    sections: list[OutlineSection] = Field(min_length=3, max_length=8)


class ContentMeta(BaseModel):
    meta_description: str = Field(default="", max_length=320)  # blog; search results show ~160
    hashtags: list[str] = []  # social


class ContentDraft(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    body: str = Field(min_length=1)  # Markdown for a blog post, plain text for a social post
    meta: ContentMeta = Field(default_factory=ContentMeta)
    keywords: list[str] = []


class VoiceJudgement(BaseModel):
    """The `analysis` task's view of how well a draft sounds like the brand (FR-CON-02)."""

    score: int = Field(ge=0, le=100)
    strengths: list[str] = Field(default=[], max_length=5)
    issues: list[str] = Field(default=[], max_length=8)


class SeoSuggestions(BaseModel):
    """The `analysis` task's proposals for a blog post's title and meta description (FR-CON-03)."""

    titles: list[str] = Field(default=[], max_length=3)
    meta_descriptions: list[str] = Field(default=[], max_length=3)
