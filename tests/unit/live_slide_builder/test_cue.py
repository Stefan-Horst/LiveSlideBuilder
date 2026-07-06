"""Cue detection: `_normalize` and `is_cue` (whole-phrase, word-bounded match)."""

import live_slide_builder as lt


def test_normalize_lowercases_strips_punctuation_and_collapses_space():
    assert lt._normalize("Go to the Next Slide!") == "go to the next slide"
    assert lt._normalize("  spring,  zur   folie.  ") == "spring zur folie"


def test_normalize_keeps_unicode_word_chars():
    assert lt._normalize("Nächste Folie") == "nächste folie"


def test_is_cue_matches_phrase_with_surrounding_words(monkeypatch):
    monkeypatch.setattr(lt, "_CUE_NORMALIZED", lt._normalize("go to the next slide"))
    assert lt.is_cue("go to the next slide")
    assert lt.is_cue("Go to the next slide.")
    assert lt.is_cue("okay go to the next slide")          # leading filler
    assert lt.is_cue("go to the next slide please")        # trailing filler
    assert lt.is_cue("well go to the next slide now")      # both sides


def test_is_cue_rejects_non_matches(monkeypatch):
    monkeypatch.setattr(lt, "_CUE_NORMALIZED", lt._normalize("go to the next slide"))
    assert not lt.is_cue("this is the introduction")
    assert not lt.is_cue("go to the slide")                # missing words
    assert not lt.is_cue("")


def test_is_cue_german_leading_word_regression(monkeypatch):
    # Reproduces the reported failure: the recognizer prepended "einen".
    monkeypatch.setattr(lt, "_CUE_NORMALIZED", lt._normalize("spring zur nächsten folie"))
    assert lt.is_cue("einen spring zur nächsten folie.")
    assert lt.is_cue("spring zur nächsten folie")
    assert not lt.is_cue("einen")
    assert not lt.is_cue("nun")
