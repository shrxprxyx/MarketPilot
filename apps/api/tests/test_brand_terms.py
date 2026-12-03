"""Banned and required terms (FR-CON-02) in what the model reads: the profile text, the indexed
profile document, and the strategy and content prompts. No database."""
from uuid import uuid4

import app.db.base_imports  # noqa: F401  (registers every model so the relationships resolve)
from app.content.generator import Brief, _inputs
from app.models.brand_profile import BrandProfile
from app.models.client import Client
from app.rag.auto_docs import brand_profile_document_text, render_brand_profile
from app.strategy.generator import build_messages


def profile(**over: object) -> BrandProfile:
    return BrandProfile(
        voice="Warm", tone="Friendly", sample_text="We roast it slow.",
        banned_terms=["cheap", "world-class"], required_terms=["small batch"], **over,
    )


def test_the_profile_text_lists_the_terms_to_avoid_and_to_use() -> None:
    text = render_brand_profile(profile())
    assert "Never use these words or phrases: cheap; world-class" in text
    assert "Use these where they fit: small batch" in text


def test_a_profile_without_terms_says_nothing_about_them() -> None:
    text = render_brand_profile(BrandProfile(voice="Warm"))
    assert "Never use" not in text and "Use these" not in text


def test_the_indexed_profile_document_carries_them_too() -> None:
    doc = brand_profile_document_text(profile())
    assert "Never use these words or phrases: cheap; world-class" in doc


def test_the_strategy_prompt_carries_them() -> None:
    client = Client(id=uuid4(), name="Brew Co")
    prompt = " ".join(m["content"] for m in build_messages(client, profile(), [], "2026-12"))
    assert "Never use these words or phrases: cheap; world-class" in prompt


def test_the_content_prompt_carries_them_with_the_sample_text() -> None:
    client = Client(id=uuid4(), name="Brew Co")
    text = _inputs(client, profile(), Brief(topic="t", target_keyword="k"), [])
    assert "Never use these words or phrases: cheap; world-class" in text
    assert "Use these where they fit: small batch" in text
    assert "Sample text: We roast it slow." in text
