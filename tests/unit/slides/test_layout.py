"""slides: pure text/layout helpers - tokenising, normalising, JSON parsing."""

import pytest

import slides


def test_tokenize_bold():
    # tokens are (word, is_bold, space_before)
    assert slides._tokenize_bold("normal **bold words** back") == [
        ("normal", False, False), ("bold", True, True),
        ("words", True, True), ("back", False, True)]
    assert slides._tokenize_bold("plain text") == [
        ("plain", False, False), ("text", False, True)]


def test_normalize_layout_basic():
    layout = slides.normalize_layout({"title": "T", "body": [
        {"kind": "bullet", "level": 0, "text": "a"},
        {"kind": "header", "text": "H"},
    ]})
    assert layout["title"] == "T"
    assert layout["body"][0] == {"kind": "bullet", "level": 0, "text": "a"}
    assert layout["body"][1]["kind"] == "header"


def test_normalize_layout_aliases_and_string_items():
    layout = slides.normalize_layout({"title": "X", "points": ["one", "two"]})
    assert [b["text"] for b in layout["body"]] == ["one", "two"]
    assert all(b["kind"] == "bullet" for b in layout["body"])


def test_normalize_layout_coerces_level_and_kind():
    layout = slides.normalize_layout({"title": "T", "body": [
        {"kind": "weird", "level": "1", "text": "sub"},
    ]})
    assert layout["body"][0]["kind"] == "bullet"   # unknown kind -> bullet
    assert layout["body"][0]["level"] == 1          # "1" -> 1


def test_normalize_layout_empty_and_invalid():
    assert slides.normalize_layout({"title": "", "body": []}) is None
    assert slides.normalize_layout("not a dict") is None
    assert slides.normalize_layout({"title": "only title", "body": []})["title"] == "only title"


def test_loads_json_variants():
    assert slides._loads_json('{"a": 1}') == {"a": 1}
    assert slides._loads_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert slides._loads_json('prefix {"a": 1} suffix') == {"a": 1}


def test_loads_json_invalid_raises():
    with pytest.raises(Exception):
        slides._loads_json("not json at all")


def test_keywords_ranks_by_frequency_and_drops_stopwords():
    kws = slides._keywords("project project sales sales sales rose", n=2)
    assert kws[0] == "sales"
    assert "the" not in slides._keywords("the and of project growth")
