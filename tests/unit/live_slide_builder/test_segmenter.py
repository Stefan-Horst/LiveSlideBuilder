"""`make_segmenter`: pause-based fallback and punctuation+split path (stubbed)."""

import nltk

import live_slide_builder as lt


def test_pause_based_fallback_when_no_punctuation_model():
    segment = lt.make_segmenter(nltk, None)
    assert segment("hello there. more words") == ["hello there. more words"]
    assert segment("   ") == []


def test_splits_restored_text_into_sentences():
    def restore(_text):
        return "First sentence. Second sentence."

    segment = lt.make_segmenter(nltk, restore, language="english")
    assert segment("first sentence second sentence") == [
        "First sentence.", "Second sentence."]
