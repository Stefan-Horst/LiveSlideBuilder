"""slides: SlideSystem background worker renders and saves per-part PNGs."""

import os
import time

import pytest
from PIL import Image

import slides

pytestmark = pytest.mark.integration


def test_slide_system_saves_part_pngs(design_dir, tmp_path):
    design = slides.Design(design_dir)
    builder = slides.SlideBuilder(api_key="", use_ollama=False)   # heuristic, offline
    system = slides.SlideSystem(design, builder, "5 July 2026")

    p1 = str(tmp_path / "part01.png")
    p2 = str(tmp_path / "part02.png")
    try:
        system.update(["first part sentence one.", "second sentence here."], page=1)
        time.sleep(0.3)
        system.finalize(p1, page=1)
        time.sleep(0.4)
        system.reset(2)
        time.sleep(0.1)
        system.update(["second part begins now.", "another distinct point."], page=2)
        time.sleep(0.3)
        system.finalize(p2, page=2)
        time.sleep(0.4)
    finally:
        system.stop()

    for path in (p1, p2):
        assert os.path.exists(path)
        assert Image.open(path).size == (1920, 1080)


def test_reset_blank_shows_the_new_part_number(design_dir):
    # Regression: the blank slide shown on reset must carry the new part number,
    # not always "1".
    design = slides.Design(design_dir)
    builder = slides.SlideBuilder(api_key="", use_ollama=False)
    system = slides.SlideSystem(design, builder, "5 July 2026")
    try:
        system.reset(3)
        time.sleep(0.2)
        got = system.current_image()
        assert got.tobytes() == slides.blank_slide(design, "5 July 2026", 3).tobytes()
        assert got.tobytes() != slides.blank_slide(design, "5 July 2026", 1).tobytes()
    finally:
        system.stop()
