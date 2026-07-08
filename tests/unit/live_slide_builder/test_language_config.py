"""Language / STT-quality resolution and the LANGUAGES table."""

import live_slide_builder as lt


def test_resolve_language_known():
    assert lt.resolve_language("en") is lt.LANGUAGES["en"]
    assert lt.resolve_language("de") is lt.LANGUAGES["de"]


def test_resolve_language_case_and_whitespace_insensitive():
    assert lt.resolve_language("DE") is lt.LANGUAGES["de"]
    assert lt.resolve_language("  de ") is lt.LANGUAGES["de"]


def test_resolve_language_unknown_defaults_to_english():
    assert lt.resolve_language("fr") is lt.LANGUAGES["en"]
    assert lt.resolve_language(None) is lt.LANGUAGES["en"]
    assert lt.resolve_language("") is lt.LANGUAGES["en"]


def test_resolve_quality():
    assert lt.resolve_quality("performance") == "performance"
    assert lt.resolve_quality("quality") == "quality"
    assert lt.resolve_quality("QUALITY") == "quality"
    assert lt.resolve_quality("bogus") == "performance"
    assert lt.resolve_quality(None) == "performance"


def test_languages_table_shape():
    for code in ("en", "de"):
        cfg = lt.LANGUAGES[code]
        assert {"name", "nltk", "vosk_models"} <= set(cfg)
        assert set(cfg["vosk_models"]) == {"performance", "quality"}


def test_language_model_names():
    en = lt.LANGUAGES["en"]["vosk_models"]
    de = lt.LANGUAGES["de"]["vosk_models"]
    assert en["performance"] == "vosk-model-en-us-0.22-lgraph"
    assert en["quality"] == "vosk-model-en-us-0.22"
    assert de["performance"] == "vosk-model-small-de-0.15"
    assert de["quality"] == "vosk-model-de-0.21"


def test_module_constants_reflect_env():
    # conftest fixes LANGUAGE=en, VOSK_QUALITY=performance.
    assert lt.LANGUAGE == "en"
    assert lt.LANGUAGE_NAME == "English"
    assert lt.NLTK_LANGUAGE == "english"
    assert lt.VOSK_QUALITY == "performance"
    assert lt.VOSK_MODEL_NAME == "vosk-model-en-us-0.22-lgraph"
    assert lt.VOSK_MODEL_URL.endswith("vosk-model-en-us-0.22-lgraph.zip")
    # conftest sets CUE_PHRASES_EN="go to the next slide" and LANGUAGE=en.
    assert lt.CUE_PHRASES == ["go to the next slide"]
