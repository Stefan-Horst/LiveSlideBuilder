"""slides._fit_contain: the aspect-preserving letterbox math behind resizing.

Pure geometry, so it needs no Tk display (SlideWindow itself requires one and is
not unit-tested here)."""

import slides


def test_fit_same_aspect_scales_exactly():
    assert slides._fit_contain((1920, 1080), (1280, 720)) == (1280, 720)


def test_fit_wider_container_is_limited_by_height():
    # Container wider than 16:9 -> black bars left/right (pillarbox).
    assert slides._fit_contain((1920, 1080), (2000, 720)) == (1280, 720)


def test_fit_taller_container_is_limited_by_width():
    # Container taller than 16:9 -> black bars top/bottom (letterbox).
    assert slides._fit_contain((1920, 1080), (1280, 1000)) == (1280, 720)


def test_fit_upscales_when_container_is_larger():
    assert slides._fit_contain((1920, 1080), (3840, 2160)) == (3840, 2160)


def test_fit_preserves_aspect_ratio_within_rounding():
    w, h = slides._fit_contain((1920, 1080), (1000, 1000))
    assert (w, h) == (1000, 562)          # limited by width, 1000 * 1080/1920
    assert abs(w / h - 1920 / 1080) < 0.01


def test_fit_degenerate_sizes_return_zero():
    assert slides._fit_contain((1920, 1080), (0, 500)) == (0, 0)
    assert slides._fit_contain((0, 0), (1280, 720)) == (0, 0)


# --- _rgb_to_hex: design background colour -> Tk colour string -------------- #

def test_rgb_to_hex_formats_two_digits_per_channel():
    assert slides._rgb_to_hex((233, 233, 233)) == "#e9e9e9"
    assert slides._rgb_to_hex((0, 0, 0)) == "#000000"
    assert slides._rgb_to_hex((255, 255, 255)) == "#ffffff"
    assert slides._rgb_to_hex((45, 187, 213)) == "#2dbbd5"
