"""slides inline-bold tokenization / spacing.

The bug fixed here: a comma (or other punctuation) directly after a **bold** word
must not get a leading space. `_runs_to_text` shares its spacing rule with
`_draw_runs`, so testing it verifies what actually gets rendered - without needing
a font/display. `_tokenize_bold`'s middle element (is_bold) is ignored by
`_runs_to_text`, so the two compose directly."""

import slides


def _text(s):
    return slides._runs_to_text(slides._tokenize_bold(s))


def test_comma_after_bold_has_no_leading_space():
    assert _text("uses **bold**, then more") == "uses bold, then more"


def test_several_punctuation_marks_after_bold():
    assert _text("**done**. and **wait**...") == "done. and wait..."
    assert _text("the **auth** service; **fast**!") == "the auth service; fast!"


def test_normal_bold_spacing_is_preserved():
    assert _text("a **b** c") == "a b c"
    assert _text("the **auth** service") == "the auth service"


def test_brackets_glue_around_bold():
    assert _text("text (**bold**) end") == "text (bold) end"


def test_plain_text_unaffected():
    assert _text("plain, text; here.") == "plain, text; here."


def test_space_before_flags_glue_comma_to_bold_word():
    runs = slides._tokenize_bold("x **y**, z")
    words = [(word, space_before) for word, _bold, space_before in runs]
    assert words == [("x", False), ("y", True), (",", False), ("z", True)]
