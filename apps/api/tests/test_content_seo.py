"""The SEO score (FR-CON-03): a weighted table of checks, in code. Pure functions, no model and
no database."""
import pytest

from app.content.platforms import PLATFORMS
from app.content.seo import BLOG_WEIGHTS, SOCIAL_WEIGHTS, score_seo

KEYWORD = "small batch coffee"
TITLE = "Small batch coffee: a guide for new fans"  # 40 characters
META = (
    "Learn how small batch coffee is roasted, why it tastes fresh, and how to brew a great cup "
    "at home with simple tools."
)  # 117 characters is too short, so this one is padded below
META = META + " Start today."
FILLER = "We roast the beans. You brew a cup. It is fun to do. "


def perfect_body() -> str:
    intro = f"Here is how {KEYWORD} works. We keep it simple. "
    section = f"## Why {KEYWORD} wins\n\n" + FILLER * 20 + "\n\n"
    links = "See [our shop](/shop) and [our blog](https://www.example.com/blog).\n\n"
    more = f"Try {KEYWORD} today. " * 8
    return intro + FILLER * 20 + "\n\n" + section + "## Brew tips\n\n" + FILLER * 70 + more + links


def perfect(**over: object) -> dict:
    args = dict(
        keyword=KEYWORD, title=TITLE, body=perfect_body(), meta_description=META,
        site_host="example.com",
    )
    args.update(over)
    return args


def earned(report, name: str) -> int:
    return next(c.earned for c in report.checks if c.name == name)


def test_weights_add_up_to_one_hundred() -> None:
    assert sum(BLOG_WEIGHTS.values()) == 100
    assert sum(SOCIAL_WEIGHTS.values()) == 100


def test_a_page_that_hits_every_check_scores_exactly_one_hundred() -> None:
    report = score_seo(**perfect())
    misses = [(c.name, c.earned, c.reason) for c in report.checks if c.earned != c.weight]
    assert misses == []
    assert report.score == 100


def test_every_check_carries_a_reason() -> None:
    report = score_seo(**perfect(body="", title="", meta_description=""))
    assert all(c.reason for c in report.checks)


def test_the_same_text_always_scores_the_same() -> None:
    assert score_seo(**perfect()).as_dict() == score_seo(**perfect()).as_dict()


def test_keyword_missing_from_the_title_loses_its_weight() -> None:
    report = score_seo(**perfect(title="A guide for new fans of the roast"))
    assert earned(report, "keyword_in_title") == 0
    assert report.score == 100 - BLOG_WEIGHTS["keyword_in_title"]


def test_keyword_is_matched_as_a_whole_phrase_ignoring_case() -> None:
    report = score_seo(**perfect(title="SMALL BATCH COFFEE for new fans of the roast"))
    assert earned(report, "keyword_in_title") == BLOG_WEIGHTS["keyword_in_title"]


def test_keyword_only_after_the_first_hundred_words_loses_the_intro_check() -> None:
    body = FILLER * 20 + f"\n\nNow, {KEYWORD} at last.\n\n" + perfect_body()
    assert earned(score_seo(**perfect(body=body)), "keyword_in_intro") == 0


def test_stuffing_the_keyword_is_penalised() -> None:
    body = (f"{KEYWORD}. " * 200) + perfect_body()
    report = score_seo(**perfect(body=body))
    assert earned(report, "keyword_density") < BLOG_WEIGHTS["keyword_density"]
    assert "stuffing" in next(c.reason for c in report.checks if c.name == "keyword_density")


def test_a_short_post_earns_part_of_the_length_weight() -> None:
    report = score_seo(**perfect(body=f"We love {KEYWORD}. " * 100))
    assert 0 < earned(report, "length") < BLOG_WEIGHTS["length"]


def test_only_links_to_the_clients_own_pages_count() -> None:
    body = perfect_body().replace("/shop", "https://other.com/x").replace(
        "https://www.example.com/blog", "https://other.com/y"
    )
    assert earned(score_seo(**perfect(body=body)), "internal_links") == 0


def test_missing_meta_description_scores_nothing_for_it() -> None:
    assert earned(score_seo(**perfect(meta_description="")), "meta_description") == 0


def test_hard_to_read_text_loses_readability() -> None:
    hard = (
        "Notwithstanding considerable institutional complexity, comprehensive organisational "
        "transformation necessitates multidisciplinary collaboration. "
    ) * 30
    assert earned(score_seo(**perfect(body=hard)), "readability") == 0


class TestSocial:
    def post(self, **over: object) -> dict:
        args = dict(
            keyword=KEYWORD, title="", body=f"Fresh {KEYWORD} is here. Come and try a cup.",
            platform=PLATFORMS["x"],
        )
        args.update(over)
        return args

    def test_a_good_post_scores_one_hundred_on_the_reduced_set(self) -> None:
        report = score_seo(**self.post())
        assert {c.name for c in report.checks} == set(SOCIAL_WEIGHTS)
        assert report.score == 100

    def test_a_post_over_the_platform_limit_loses_the_fit_check(self) -> None:
        report = score_seo(**self.post(body=f"{KEYWORD} " + "word " * 100))
        assert earned(report, "platform_fit") == 0

    @pytest.mark.parametrize("body", ["", "Come and try a cup."])
    def test_a_post_without_the_keyword_loses_that_check(self, body: str) -> None:
        assert earned(score_seo(**self.post(body=body)), "keyword_in_text") == 0
