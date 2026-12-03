"""The rule half of the voice score (FR-CON-02): banned and required terms, checked in code.
Pure functions, no model and no database."""
import json
import time

import pytest

from app.content.voice import (
    BANNED_WEIGHT,
    CONTEXT_CHARS,
    POINTS_PER_BANNED_TERM,
    REQUIRED_WEIGHT,
    check_rules,
)

CLEAN = "Our small batch coffee is roasted slowly and poured kindly."


def score(
    text: str, banned: list[str] | None = None, required: list[str] | None = None
) -> int | None:
    return check_rules(text, banned, required).score


class TestNothingToCheck:
    @pytest.mark.parametrize("banned", [None, []])
    @pytest.mark.parametrize("required", [None, []])
    def test_a_profile_without_terms_has_no_rule_score_not_a_flattering_hundred(
        self, banned: list[str] | None, required: list[str] | None
    ) -> None:
        report = check_rules(CLEAN, banned, required)
        assert report.score is None and report.checked == []
        assert report.banned_found == [] and report.required_missing == []

    def test_blank_and_repeated_terms_do_not_count_as_terms(self) -> None:
        report = check_rules("Cheap!", ["", "  ", "cheap", "CHEAP", " Cheap "], None)
        assert report.checked == ["banned"]
        assert len(report.banned_found) == 1 and report.score == 100 - POINTS_PER_BANNED_TERM
        assert check_rules(CLEAN, ["", "   "], ["", "  "]).score is None


class TestBannedTerms:
    def test_a_clean_text_scores_a_hundred(self) -> None:
        assert score(CLEAN, banned=["cheap", "world-class"]) == 100

    def test_a_banned_term_lowers_the_score_and_is_named_with_where_it_is(self) -> None:
        text = "Try our cheap coffee today."
        report = check_rules(text, ["cheap"], None)
        assert report.score == 100 - POINTS_PER_BANNED_TERM
        [hit] = report.banned_found
        assert (hit.term, text[hit.start : hit.end]) == ("cheap", "cheap")
        assert hit.start == text.index("cheap") and hit.end == hit.start + 5
        assert "cheap coffee" in hit.context

    def test_removing_the_term_raises_the_score_again(self) -> None:
        banned = ["cheap", "world-class"]
        dirty = "A cheap, world-class cup."
        assert score(dirty, banned) == 100 - 2 * POINTS_PER_BANNED_TERM
        assert score("A cheap cup.", banned) == 100 - POINTS_PER_BANNED_TERM
        assert score("A fine cup.", banned) == 100

    def test_each_distinct_term_bites_once_however_often_it_appears(self) -> None:
        text = "Cheap, cheap, CHEAP coffee."
        report = check_rules(text, ["cheap"], None)
        assert report.score == 100 - POINTS_PER_BANNED_TERM
        assert [hit.start for hit in report.banned_found] == [0, 7, 14]  # but all are listed

    def test_the_score_never_goes_below_zero(self) -> None:
        terms = ["a1", "b2", "c3", "d4", "e5", "f6"]
        assert score("a1 b2 c3 d4 e5 f6", terms) == 0

    def test_hits_come_in_the_order_they_appear_whatever_order_the_terms_were_listed(self) -> None:
        report = check_rules("Bargain first, cheap second.", ["cheap", "bargain"], None)
        assert [hit.term for hit in report.banned_found] == ["bargain", "cheap"]

    def test_the_context_is_a_short_one_line_excerpt(self) -> None:
        text = ("word " * 40) + "cheap\n\nline" + (" word" * 40)
        [hit] = check_rules(text, ["cheap"], None).banned_found
        assert "\n" not in hit.context and "cheap line" in hit.context
        assert len(hit.context) <= 2 * CONTEXT_CHARS + len("cheap") + 2


class TestHowTermsAreMatched:
    @pytest.mark.parametrize(
        "text",
        ["cheap", "Cheap!", "CHEAP,", "a cheap-looking cup", "(cheap)", "so cheap.", "“cheap”"],
    )
    def test_a_whole_word_is_found_whatever_surrounds_it(self, text: str) -> None:
        assert len(check_rules(text, ["cheap"], None).banned_found) == 1

    @pytest.mark.parametrize("text", ["cheaper", "cheapest", "cheapskate", "supercheap", "cheap1"])
    def test_a_word_that_merely_contains_the_term_is_not_a_hit(self, text: str) -> None:
        assert check_rules(text, ["cheap"], None).banned_found == []

    @pytest.mark.parametrize(
        "text", ["small batch", "Small   Batch", "small\nbatch", "small\t batch"]
    )
    def test_a_phrase_matches_across_any_spacing(self, text: str) -> None:
        assert len(check_rules(text, ["small batch"], None).banned_found) == 1

    def test_a_phrase_is_not_found_in_pieces(self) -> None:
        assert check_rules("small and large batch", ["small batch"], None).banned_found == []

    @pytest.mark.parametrize(
        ("term", "text"),
        [
            ("#1", "We are #1 in town"),
            ("100%", "Made with 100% beans"),
            ("c++", "Ask about C++ classes"),
            ("what?", "So what? Nothing."),
            ("world-class", "A World-Class roast"),
            ("café", "Visit our CAFÉ"),
        ],
    )
    def test_terms_with_symbols_or_accents_are_matched_literally(
        self, term: str, text: str
    ) -> None:
        assert len(check_rules(text, [term], None).banned_found) == 1

    @pytest.mark.parametrize(("term", "text"), [("don't", "We don’t"), ("don’t", "we don't")])
    def test_curly_and_straight_quotes_are_the_same_quote(self, term: str, text: str) -> None:
        assert len(check_rules(text, [term], None).banned_found) == 1

    def test_a_pattern_in_a_term_is_not_run_as_a_pattern(self) -> None:
        assert check_rules("anything at all", [".*"], None).banned_found == []
        assert check_rules("a (b", ["(b"], None).banned_found != []

    def test_positions_are_those_of_the_original_text_even_with_curly_quotes(self) -> None:
        text = "We don’t sell cheap things"
        [hit] = check_rules(text, ["cheap"], None).banned_found
        assert text[hit.start : hit.end] == "cheap"


class TestRequiredTerms:
    def test_every_term_present_scores_a_hundred(self) -> None:
        report = check_rules(CLEAN, None, ["small batch", "roasted"])
        assert report.score == 100 and report.required_missing == []
        assert report.required_found == ["small batch", "roasted"]

    def test_the_score_is_the_share_found_and_the_missing_ones_are_named(self) -> None:
        report = check_rules(CLEAN, None, ["small batch", "organic", "fair trade", "roasted"])
        assert report.score == 50
        assert report.required_missing == ["organic", "fair trade"]

    def test_halves_round_up(self) -> None:
        terms = ["aa", "bb", "cc", "dd", "ee", "ff", "gg", "hh"]
        assert score("aa", required=terms) == 13  # 12.5
        assert score("aa bb cc", required=terms) == 38  # 37.5

    def test_none_present_scores_zero(self) -> None:
        assert score("Nothing relevant here.", required=["organic", "fair trade"]) == 0

    def test_adding_a_missing_term_raises_the_score(self) -> None:
        assert score("Plain coffee.", required=["organic"]) == 0
        assert score("Plain organic coffee.", required=["organic"]) == 100

    def test_required_terms_are_matched_the_same_way_as_banned_ones(self) -> None:
        assert score("SMALL   BATCH", required=["small batch"]) == 100
        assert score("small batches", required=["small batch"]) == 0

    def test_an_empty_text_misses_everything(self) -> None:
        report = check_rules("", None, ["organic"])
        assert report.score == 0 and report.required_missing == ["organic"]


class TestCombiningTheChecks:
    def test_the_weights_are_what_the_plan_says(self) -> None:
        assert (BANNED_WEIGHT, REQUIRED_WEIGHT) == (70, 30)

    def test_both_checks_share_the_score_by_weight(self) -> None:
        # banned: one term found = 75; required: none present = 0 -> (70*75 + 30*0) / 100 = 52.5
        assert score("A cheap cup.", ["cheap"], ["organic"]) == 53  # halves go up, not to even
        # banned clean = 100; required all present = 100
        assert score("A fine organic cup.", ["cheap"], ["organic"]) == 100
        # banned clean = 100; required none = 0 -> 70
        assert score("A fine cup.", ["cheap"], ["organic"]) == 70
        # banned two found = 50; required all present = 100 -> 35 + 30
        assert score("A cheap bargain organic cup.", ["cheap", "bargain"], ["organic"]) == 65

    def test_a_check_that_does_not_apply_is_left_out_not_counted_as_a_hundred(self) -> None:
        assert score("A cheap cup.", ["cheap"], None) == 75  # not 0.7 * 75 + 30
        assert score("A fine cup.", None, ["organic"]) == 0  # not 30
        report = check_rules("A cheap cup.", ["cheap"], ["organic"])
        assert report.checked == ["banned", "required"]

    def test_the_same_text_always_scores_the_same(self) -> None:
        args = ("A cheap bargain organic cup, so cheap.", ["cheap", "bargain"], ["organic", "fair"])
        assert check_rules(*args) == check_rules(*args)


class TestTheReport:
    def test_it_can_be_stored_as_json(self) -> None:
        report = check_rules("A cheap cup.", ["cheap"], ["organic"])
        stored = json.loads(json.dumps(report.as_dict()))
        assert stored["score"] == 53 and stored["checked"] == ["banned", "required"]
        assert stored["required_missing"] == ["organic"]
        assert stored["banned_found"] == [
            {"term": "cheap", "start": 2, "end": 7, "context": "A cheap cup."}
        ]

    def test_the_inputs_are_left_as_they_were(self) -> None:
        banned, required = ["cheap", "cheap"], [" organic "]
        check_rules("A cheap cup.", banned, required)
        assert banned == ["cheap", "cheap"] and required == [" organic "]

    def test_a_long_text_with_many_terms_is_checked_quickly(self) -> None:
        text = "A perfectly ordinary sentence about coffee. " * 500
        terms = [f"term{i}" for i in range(100)]
        started = time.perf_counter()
        report = check_rules(text, terms, terms)
        assert time.perf_counter() - started < 2
        assert report.banned_found == [] and len(report.required_missing) == 100
