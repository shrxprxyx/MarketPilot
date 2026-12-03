"""Exporting content (FR-CON-07): Markdown with a front matter block, and HTML made safe. The
text is written by a model from untrusted material, so the HTML side is tested with hostile input
and checked by parsing the result: only allowed tags, attributes and link schemes may remain."""
import json
from html.parser import HTMLParser

import pytest

from app.content.export import (
    ALLOWED_ATTRIBUTES,
    ALLOWED_SCHEMES,
    ALLOWED_TAGS,
    file_name,
    render_html,
    render_markdown,
)

PAGE_TAGS = {"html", "head", "meta", "title", "body"}


class Audit(HTMLParser):
    """Collects everything in an HTML page that is not on the allow-list."""

    def __init__(self) -> None:
        super().__init__()
        self.problems: list[str] = []
        self.tags: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append(tag)
        if tag in PAGE_TAGS:
            if tag == "meta":  # only the charset and the description the page itself writes
                names = {k for k, _ in attrs}
                if not names <= {"charset", "name", "content"}:
                    self.problems.append(f"meta {names}")
            return
        if tag not in ALLOWED_TAGS:
            self.problems.append(f"tag <{tag}>")
        allowed = ALLOWED_ATTRIBUTES.get(tag, set()) | {"rel"}
        for name, value in attrs:
            if name not in allowed:
                self.problems.append(f"attribute {name} on <{tag}>")
            if name in ("href", "src") and value:
                scheme = value.strip().partition(":")[0].lower()
                if ":" in value and scheme not in ALLOWED_SCHEMES:
                    self.problems.append(f"scheme {scheme}: in {name}")


def audit(page: str) -> Audit:
    parsed = Audit()
    parsed.feed(page)
    return parsed


def page(body: str, **kw: object) -> str:
    args: dict[str, object] = {"title": "T", "description": "", "heading": False, "breaks": False}
    return render_html(body=body, **{**args, **kw})  # type: ignore[arg-type]


HOSTILE = [
    "<script>alert(1)</script>Hello",
    "<SCRIPT SRC=https://evil.test/x.js></SCRIPT>",
    "<scr<script>ipt>alert(1)</scr</script>ipt>",
    "<img src=x onerror=alert(1)>",
    '<img src="x" onerror="alert(1)" onload="alert(2)">',
    "<svg onload=alert(1)>",
    "<svg><script>alert(1)</script></svg>",
    "<math><mi xlink:href=\"javascript:alert(1)\">x</mi></math>",
    '<iframe src="javascript:alert(1)"></iframe>',
    '<iframe src="https://evil.test"></iframe>',
    '<object data="javascript:alert(1)"></object>',
    '<embed src="data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg==">',
    "<style>body{display:none}</style>",
    '<link rel="stylesheet" href="//evil.test/x.css">',
    '<meta http-equiv="refresh" content="0;url=javascript:alert(1)">',
    '<base href="javascript:alert(1)//">',
    '<form action="javascript:alert(1)"><button>go</button></form>',
    "<body onload=alert(1)>",
    "<details open ontoggle=alert(1)>x</details>",
    '<a href="javascript:alert(1)">x</a>',
    '<a href=" javascript:alert(1)">x</a>',
    '<a href="&#106;avascript:alert(1)">x</a>',
    '<a href="jav&#x09;ascript:alert(1)">x</a>',
    '<a href="https://ok.test" onclick="alert(1)">x</a>',
    "[click](javascript:alert(1))",
    "[click](JaVaScRiPt:alert(1))",
    "[click](vbscript:msgbox(1))",
    "[click](data:text/html;base64,PHNjcmlwdD4=)",
    "![x](javascript:alert(1))",
    "<javascript:alert(1)>",
    "<!-- --><script>alert(1)</script>",
    "`<script>alert(1)</script>` and\n\n    <script>alert(2)</script>",
]


class TestTheAuditItself:
    """The safety checks below only mean something if the audit can fail."""

    @pytest.mark.parametrize(
        "unsafe",
        [
            "<body><script>alert(1)</script></body>",
            '<body><img src="x" onerror="alert(1)"></body>',
            '<body><a href="javascript:alert(1)">x</a></body>',
            '<body><a href="https://ok.test" onclick="x()">x</a></body>',
            "<body><iframe src='https://evil.test'></iframe></body>",
            '<body><img src="data:text/html;base64,AAAA"></body>',
        ],
    )
    def test_it_flags_each_kind_of_unsafe_html(self, unsafe: str) -> None:
        assert audit(unsafe).problems

    def test_it_passes_html_that_is_allowed(self) -> None:
        allowed = '<body><p>Hi <a href="https://ok.test" rel="x">there</a></p></body>'
        assert audit(allowed).problems == []


class TestHtmlIsSafe:
    @pytest.mark.parametrize("payload", HOSTILE)
    def test_nothing_outside_the_allow_list_survives(self, payload: str) -> None:
        result = audit(page(payload))
        assert result.problems == [], page(payload)

    def test_the_acceptance_payload_leaves_neither_the_script_nor_the_handler(self) -> None:
        out = page("<script>alert(1)</script><img src=x onerror=alert(1)>Hello").lower()
        assert "<script" not in out and "onerror" not in out and "alert(" not in out
        assert "hello" in out

    def test_code_shown_as_code_stays_text_and_cannot_run(self) -> None:
        out = page("Use `<script>alert(1)</script>` carefully.")
        assert "<script" not in out and "&lt;script&gt;" in out
        assert audit(out).problems == []

    def test_a_title_or_description_that_tries_to_break_out_is_escaped(self) -> None:
        out = page(
            "Body", title="</title><script>alert(1)</script>",
            description='"><script>x</script>', heading=True,
        )
        assert "<script" not in out and out.count("<h1>") == 1
        assert audit(out).problems == []
        assert "&lt;/title&gt;" in out and "&quot;&gt;&lt;script&gt;" in out

    def test_links_that_are_kept_cannot_reach_back_into_the_page(self) -> None:
        out = page(
            "[site](https://example.com) and <a href='https://ok.test' target='_blank'>x</a>"
        )
        assert 'href="https://example.com"' in out and 'rel="noopener noreferrer"' in out
        assert "target" not in out


class TestHtmlKeepsTheWriting:
    def test_ordinary_markdown_becomes_the_expected_tags(self) -> None:
        body = (
            "## Brewing\n\nUse **fresh** beans and *cold* water.\n\n- one\n- two\n\n"
            "1. first\n2. second\n\n> A quote\n\n---\n\n"
            "| a | b |\n|---|---|\n| 1 | 2 |\n\n~~old~~\n\n```\ncode here\n```\n\n"
            "[docs](https://example.com/docs), [mail](mailto:hi@example.com), "
            "[home](/home) and [top](#top)\n"
        )
        out = page(body)
        for expected in (
            "<h2>Brewing</h2>", "<strong>fresh</strong>", "<em>cold</em>", "<li>one</li>",
            "<ol>", "<blockquote>", "<hr", "<table>", "<th>a</th>", "<td>2</td>", "<s>old</s>",
            "<pre><code>code here", 'href="mailto:hi@example.com"', 'href="/home"', 'href="#top"',
        ):
            assert expected in out
        assert audit(out).problems == []

    def test_a_blog_post_has_its_title_above_the_text_and_a_social_post_does_not(self) -> None:
        assert page("Body", title="Cold brew", heading=True).count("<h1>Cold brew</h1>") == 1
        assert "<h1>" not in page("Body", title="Launch post", heading=False)

    def test_a_social_posts_line_breaks_are_kept(self) -> None:
        assert "<br" in page("Line one\nLine two", breaks=True)
        assert "<br" not in page("Line one\nLine two", breaks=False)

    def test_the_page_is_a_complete_document_with_the_description(self) -> None:
        out = page("Body", title="Cold brew", description="How to make it")
        assert out.startswith("<!doctype html>") and '<meta charset="utf-8">' in out
        assert "<title>Cold brew</title>" in out
        assert '<meta name="description" content="How to make it">' in out


class TestMarkdown:
    def test_the_text_comes_with_a_front_matter_block(self) -> None:
        out = render_markdown(
            title="Cold brew", body="\n## Intro\n\nText.\n", description="How to make it",
            keyword="cold brew", platform=None,
        )
        assert out == (
            '---\ntitle: "Cold brew"\ndescription: "How to make it"\nkeyword: "cold brew"\n---\n\n'
            "## Intro\n\nText.\n"
        )

    def test_empty_values_are_left_out_and_a_platform_is_named(self) -> None:
        out = render_markdown(
            title="Launch", body="Hi #coffee", description="", keyword="coffee", platform="x"
        )
        assert out.startswith('---\ntitle: "Launch"\nkeyword: "coffee"\nplatform: "x"\n---\n')
        assert "description" not in out

    def test_a_title_with_quotes_colons_and_line_breaks_cannot_break_the_block(self) -> None:
        title = 'Brew: "the best"\nend --- # not a comment é'
        out = render_markdown(
            title=title, body="Body", description="", keyword="k", platform=None
        )
        front = out.split("---\n")[1]
        assert len(front.strip().splitlines()) == 2  # the newline is escaped inside the string
        assert json.loads(front.splitlines()[0].removeprefix("title: ")) == title


class TestFileName:
    @pytest.mark.parametrize(
        ("title", "expected"),
        [
            ("Cold brew: 10 tips!", "cold-brew-10-tips.md"),
            ("  Spaces   and---dashes  ", "spaces-and-dashes.md"),
            ("Ünïcödé only ☕", "n-c-d-only.md"),
            ("☕☕☕", "content.md"),
            ("", "content.md"),
            ('quote"; filename="evil.exe', "quote-filename-evil-exe.md"),
        ],
    )
    def test_the_name_is_made_of_letters_digits_and_hyphens(
        self, title: str, expected: str
    ) -> None:
        assert file_name(title, "md") == expected

    def test_a_long_title_gives_a_short_name(self) -> None:
        name = file_name("word " * 100, "html")
        assert name.endswith(".html") and len(name) <= 65 and not name.startswith("-")
