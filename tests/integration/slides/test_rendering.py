"""slides: loading the design and rendering slides (Pillow + designs/example assets)."""

import pytest

import slides

pytestmark = pytest.mark.integration


def test_design_loads(design_dir):
    design = slides.Design(design_dir)
    assert design.size == (1920, 1080)
    assert design.background_color == (233, 233, 233)   # from design.json
    assert design.background.size == (1920, 1080)
    for role in ("title", "body", "header", "footer"):
        assert role in design.fonts
    for area in ("title", "body", "footer"):
        assert area in design.layout


def test_render_slide_size_and_mode(design_dir):
    design = slides.Design(design_dir)
    layout = {"title": "Quarterly Update", "body": [
        {"kind": "header", "text": "Highlights"},
        {"kind": "bullet", "level": 0, "text": "Shipped the **auth** service"},
        {"kind": "bullet", "level": 1, "text": "Latency down **40 percent**"},
    ]}
    img = slides.render_slide(design, layout, page_number=3, date_str="5 July 2026")
    assert img.size == (1920, 1080)
    assert img.mode == "RGB"


def test_blank_slide(design_dir):
    design = slides.Design(design_dir)
    assert slides.blank_slide(design, "5 July 2026").size == (1920, 1080)


def test_blank_slide_renders_its_page_number(design_dir):
    # The footer number must follow page_number (the bug: blank was always "1").
    design = slides.Design(design_dir)
    one = slides.blank_slide(design, "5 July 2026", page_number=1)
    two = slides.blank_slide(design, "5 July 2026", page_number=2)
    assert one.size == two.size == (1920, 1080)
    assert one.tobytes() != two.tobytes()      # the footer page number differs


def test_render_overflow_does_not_crash(design_dir):
    design = slides.Design(design_dir)
    layout = {"title": "T", "body": [
        {"kind": "bullet", "level": 0, "text": f"point {i} with several words here"}
        for i in range(80)]}
    assert slides.render_slide(design, layout).size == (1920, 1080)


def test_wrap_helpers(design_dir):
    design = slides.Design(design_dir)
    lines = slides._wrap_plain("word " * 200, design.fonts["body"], 300)
    assert len(lines) > 1
    tokens = slides._tokenize_bold("a **b** c")
    wrapped = slides._wrap_tokens(tokens, design.fonts["body"], design.body_bold, 100000)
    assert len(wrapped) == 1
