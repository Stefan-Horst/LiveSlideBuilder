"""Cue detection: `_normalize`, `parse_cue_phrases`, and `is_cue`
(whole-phrase, word-bounded match against a list of cues)."""

import live_slide_builder as lt

EN = [lt._normalize("go to the next slide")]
DE = [lt._normalize("spring zur nächsten folie")]


def test_normalize_lowercases_strips_punctuation_and_collapses_space():
    assert lt._normalize("Go to the Next Slide!") == "go to the next slide"
    assert lt._normalize("  spring,  zur   folie.  ") == "spring zur folie"


def test_normalize_keeps_unicode_word_chars():
    assert lt._normalize("Nächste Folie") == "nächste folie"


# --- parse_cue_phrases: the "|"-separated CUE_PHRASES_<LANG> value ---------- #

def test_parse_cue_phrases_splits_on_pipe_and_trims():
    assert lt.parse_cue_phrases("go to the next slide") == ["go to the next slide"]
    assert lt.parse_cue_phrases(" next slide | weiter | jump ") == [
        "next slide", "weiter", "jump"]


def test_parse_cue_phrases_empty_or_unset_means_no_cue():
    assert lt.parse_cue_phrases("") == []
    assert lt.parse_cue_phrases(None) == []
    assert lt.parse_cue_phrases("  |  | ") == []          # only separators/space


# --- is_cue: whole-phrase match against a list ----------------------------- #

def test_is_cue_matches_phrase_with_surrounding_words():
    assert lt.is_cue("go to the next slide", EN)
    assert lt.is_cue("Go to the next slide.", EN)
    assert lt.is_cue("okay go to the next slide", EN)          # leading filler
    assert lt.is_cue("go to the next slide please", EN)        # trailing filler
    assert lt.is_cue("well go to the next slide now", EN)      # both sides


def test_is_cue_rejects_non_matches():
    assert not lt.is_cue("this is the introduction", EN)
    assert not lt.is_cue("go to the slide", EN)                # missing words
    assert not lt.is_cue("", EN)


def test_is_cue_matches_any_of_several_cues():
    cues = EN + [lt._normalize("next slide please")]
    assert lt.is_cue("okay next slide please", cues)           # second cue
    assert lt.is_cue("go to the next slide", cues)             # first cue
    assert not lt.is_cue("go to the previous slide", cues)


def test_is_cue_with_no_cues_configured_is_always_false():
    # The "no voice cue" case: only ENTER advances, so nothing is ever a cue.
    assert not lt.is_cue("go to the next slide", [])
    assert not lt.is_cue("spring zur nächsten folie", [])


def test_is_cue_german_leading_word_regression():
    # Reproduces the reported failure: the recognizer prepended "einen".
    assert lt.is_cue("einen spring zur nächsten folie.", DE)
    assert lt.is_cue("spring zur nächsten folie", DE)
    assert not lt.is_cue("einen", DE)
    assert not lt.is_cue("nun", DE)
