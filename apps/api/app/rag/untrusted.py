"""Making untrusted text safe to put in a prompt (SRS §10.4). Documents, crawled pages and
earlier model output are data, not instructions, and sit in <source> blocks."""
import html
import re

from app.rag.retrieval import RetrievedChunk

_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
_SOURCE_TAG = re.compile(r"<(/?)\s*source", re.IGNORECASE)


def untrusted(text: str) -> str:
    """Make document text safe to embed in a <source> block: drop control characters and
    defuse anything that looks like our delimiter, so a document cannot close its own block
    and pose as prompt text."""
    return _SOURCE_TAG.sub(r"&lt;\1source", _CONTROL_CHARS.sub("", text))


def source_blocks(chunks: list[RetrievedChunk]) -> str:
    """The retrieved chunks as <source> blocks (the chunk id and document title in the tag),
    or a line saying there are none."""
    if not chunks:
        return "(no knowledge documents available)"
    return "\n".join(
        f'<source id="{c.chunk_id}" title="{html.escape(untrusted(c.document_title))}">\n'
        f"{untrusted(c.text)}\n</source>"
        for c in chunks
    )
