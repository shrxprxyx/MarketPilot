"""Platform rules for social posts (FR-CON-01): the table, how length is measured, what is asked
of the model when a post is too long, and the last-resort trimming. No model, no database."""
import pytest

from app.content.platforms import (
    ELLIPSIS,
    PLATFORMS,
    X_LINK_LENGTH,
    Platform,
    count_hashtags,
    fit,
    measure,
    platform_for,
    problems,
    prompt_rules,
)
from app.models.content import SOCIAL_PLATFORMS

X, LINKEDIN, FACEBOOK, INSTAGRAM = (
    PLATFORMS[n] for n in ("x", "linkedin", "facebook", "instagram")
)


def test_the_table_covers_exactly_the_platforms_a_post_can_be_for() -> None:
    assert set(PLATFORMS) == set(SOCIAL_PLATFORMS)
    assert {p.name: p.limit for p in PLATFORMS.values()} == {
        "x": 280, "linkedin": 3000, "facebook": 63206, "instagram": 2200,
    }
    assert INSTAGRAM.max_hashtags == 5 and FACEBOOK.aim == 500


def test_an_unknown_platform_is_named_with_the_valid_ones() -> None:
    with pytest.raises(ValueError, match="Unknown platform 'tiktok'.*x, linkedin"):
        platform_for("tiktok")
    assert platform_for("x") is X


class TestMeasure:
    def test_characters_are_counted_as_they_are(self) -> None:
        assert measure(LINKEDIN, "a" * 100) == 100
        assert measure(INSTAGRAM, "héllo wörld 🎉") == len("héllo wörld 🎉")

    def test_a_link_counts_as_23_characters_on_x_whatever_its_length(self) -> None:
        short = "see https://a.co now"
        long = "see https://example.com/" + "p" * 80 + " now"
        assert measure(X, short) == measure(X, long) == len("see  now") + X_LINK_LENGTH
        assert measure(LINKEDIN, long) == len(long)  # only X counts links this way

    def test_each_link_is_counted_on_its_own(self) -> None:
        assert measure(X, "https://a.co https://b.co") == 2 * X_LINK_LENGTH + 1


class TestHashtags:
    def test_hashtags_are_counted(self) -> None:
        assert count_hashtags("Fresh #coffee and #espresso_lovers, #2026!") == 3

    @pytest.mark.parametrize("text", ["C# is a language", "price &#39;5&#39;", "a # b", "no tags"])
    def test_things_that_only_look_like_hashtags_are_not(self, text: str) -> None:
        assert count_hashtags(text) == 0


class TestProblems:
    @pytest.mark.parametrize("platform", PLATFORMS.values(), ids=lambda p: p.name)
    def test_a_post_exactly_at_the_limit_fits(self, platform: Platform) -> None:
        assert problems(platform, "a" * platform.limit) == []

    @pytest.mark.parametrize("platform", PLATFORMS.values(), ids=lambda p: p.name)
    def test_one_character_over_says_how_long_it_is_and_how_much_to_cut(
        self, platform: Platform
    ) -> None:
        [message] = problems(platform, "a" * (platform.limit + 1))
        assert f"is {platform.limit + 1} characters" in message
        assert f"allows {platform.limit}" in message
        assert "by at least 1 characters" in message

    def test_too_many_hashtags_are_reported_where_they_are_limited(self) -> None:
        text = "Hello " + " ".join(f"#t{i}" for i in range(6))
        assert problems(INSTAGRAM, text) == [
            "The Instagram post has 6 hashtags; use at most 5"
        ]
        assert problems(LINKEDIN, text) == []  # no hard hashtag limit there

    def test_both_problems_are_reported_together(self) -> None:
        text = "a" * 2200 + " " + " ".join(f"#t{i}" for i in range(6))
        assert len(problems(INSTAGRAM, text)) == 2


class TestFit:
    @pytest.mark.parametrize("platform", PLATFORMS.values(), ids=lambda p: p.name)
    def test_a_post_that_fits_is_left_alone(self, platform: Platform) -> None:
        assert fit(platform, "Fresh beans today #coffee") == ("Fresh beans today #coffee", [])

    @pytest.mark.parametrize("platform", PLATFORMS.values(), ids=lambda p: p.name)
    def test_a_post_that_is_too_long_is_shortened_to_fit_with_a_warning(
        self, platform: Platform
    ) -> None:
        text = "Roasted fresh every single morning. " * (platform.limit // 20)
        fitted, warnings = fit(platform, text)
        assert problems(platform, fitted) == []
        assert fitted.endswith(ELLIPSIS) and len(fitted) < len(text)
        assert any("shortened" in w and str(platform.limit) in w for w in warnings)

    def test_the_cut_falls_on_a_word_not_in_the_middle_of_one(self) -> None:
        fitted, _ = fit(X, "extraordinarily " * 40)
        assert fitted.removesuffix(ELLIPSIS).split(" ")[-1] == "extraordinarily"

    def test_a_link_that_counts_as_23_is_not_cut_for_its_real_length(self) -> None:
        link = "https://example.com/" + "p" * 200
        text = f"New blend {link} out now"  # 200+ characters long, but only about 47 on X
        assert fit(X, text) == (text, [])

    def test_a_long_post_with_a_link_still_fits_x_after_cutting(self) -> None:
        text = "Read this: https://example.com/long-article-path " + "word " * 100
        fitted, warnings = fit(X, text)
        assert measure(X, fitted) <= X.limit and warnings

    def test_extra_hashtags_are_removed_from_the_end_and_the_gap_closed(self) -> None:
        text = "Cold brew season #coldbrew #summer #iced #coffee #cafe #extra #more"
        fitted, warnings = fit(INSTAGRAM, text)
        assert fitted == "Cold brew season #coldbrew #summer #iced #coffee #cafe"
        assert warnings == ["Removed hashtags over Instagram's limit of 5."]

    def test_hashtags_are_trimmed_before_length_is_judged(self) -> None:
        # Over 2,200 only because of the extra hashtags: removing them is enough.
        body = "a" * 2170
        text = body + " " + " ".join(f"#tag{i}" for i in range(8))
        fitted, warnings = fit(INSTAGRAM, text)
        assert problems(INSTAGRAM, fitted) == [] and not fitted.endswith(ELLIPSIS)
        assert len(warnings) == 1 and "hashtags" in warnings[0]

    def test_an_empty_post_is_returned_as_it_is(self) -> None:
        assert fit(X, "") == ("", [])


class TestPromptRules:
    def test_the_prompt_states_the_limit_and_the_platforms_own_guidance(self) -> None:
        rules = prompt_rules(X)
        assert "at most 280 characters" in rules and "two short hashtags" in rules

    def test_the_soft_aim_and_the_hashtag_cap_appear_only_where_they_exist(self) -> None:
        assert "Aim for under 500 characters" in prompt_rules(FACEBOOK)
        assert "Aim for" not in prompt_rules(LINKEDIN)
        assert "Use at most 5 hashtags" in prompt_rules(INSTAGRAM)
        assert "Use at most" not in prompt_rules(LINKEDIN)
