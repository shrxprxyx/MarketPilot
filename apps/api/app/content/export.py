"""Export of a piece of content as Markdown or HTML (FR-CON-07). The stored text is Markdown
written by a model from untrusted material, so it is never shown as HTML directly (SRS §10.4):
the HTML export renders it, then removes everything outside an allow-list of tags, attributes
and link schemes, whatever the Markdown or the raw HTML inside it said."""
import html
import json
import re

import nh3
from markdown_it import MarkdownIt

ALLOWED_TAGS = frozenset(
    {
        "p", "br", "hr", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre", "code",
        "ul", "ol", "li", "strong", "em", "s", "del", "a", "img",
        "table", "thead", "tbody", "tr", "th", "td",
    }
)
ALLOWED_ATTRIBUTES = {
    "a": {"href", "title"},
    "img": {"src", "alt", "title"},
    "ol": {"start"},
}
ALLOWED_SCHEMES = frozenset({"http", "https", "mailto"})  # anything else is removed from a link


def _renderer(breaks: bool) -> MarkdownIt:
    # Raw HTML is let through to the sanitiser, which removes what is not allowed.
    md = MarkdownIt("commonmark", {"html": True, "breaks": breaks})
    return md.enable("table").enable("strikethrough")


def sanitise(fragment: str) -> str:
    return nh3.clean(
        fragment,
        tags=set(ALLOWED_TAGS),
        attributes={tag: set(attrs) for tag, attrs in ALLOWED_ATTRIBUTES.items()},
        url_schemes=set(ALLOWED_SCHEMES),
        link_rel="noopener noreferrer",
    )


def render_fragment(body: str, *, breaks: bool = False) -> str:
    """The text as sanitised HTML with no page around it, for a place that has its own page (a
    WordPress post). The same allow-list as the export, so the two can never differ."""
    return sanitise(_renderer(breaks).render(body))


def render_markdown(
    *, title: str, body: str, description: str, keyword: str, platform: str | None
) -> str:
    """The text with a front matter block. Each value is a JSON string, which is also a valid
    YAML double-quoted string, so a title with a colon or a quote cannot break the block."""
    front = {"title": title, "description": description, "keyword": keyword, "platform": platform}
    lines = [f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in front.items() if v]
    return "---\n" + "\n".join(lines) + "\n---\n\n" + body.strip() + "\n"


def render_html(
    *, title: str, body: str, description: str, heading: bool, breaks: bool
) -> str:
    """A complete page. `heading` puts the title above the text, as a blog post has it; a social
    post's title is only a label for it."""
    parts = [render_fragment(body, breaks=breaks)]
    if heading:
        parts.insert(0, f"<h1>{html.escape(title)}</h1>\n")
    head = (
        '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        f"<title>{html.escape(title)}</title>\n"
    )
    if description:
        head += f'<meta name="description" content="{html.escape(description, quote=True)}">\n'
    return head + "</head>\n<body>\n" + "".join(parts) + "</body>\n</html>\n"


def file_name(title: str, extension: str) -> str:
    """A safe download name made from the title: ASCII letters, digits and hyphens."""
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:60].strip("-")
    return f"{slug or 'content'}.{extension}"
