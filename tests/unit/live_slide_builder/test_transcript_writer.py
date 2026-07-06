"""TranscriptWriter: live complete.txt + per-part files, cue vs button advance."""

import os

import live_slide_builder as lt


def _lines(path):
    with open(path, encoding="utf-8") as f:
        return [line.rstrip("\n") for line in f]


def _names(paths):
    return [os.path.basename(p) for p in paths]


def test_parts_split_and_complete_keeps_cue(tmp_path):
    w = lt.TranscriptWriter(base_dir=str(tmp_path))
    w.add_sentence("welcome.")
    w.add_sentence("intro here.")
    w.add_cue("go to the next slide.")
    w.add_sentence("second part first.")
    w.close()

    assert _lines(w.complete_path) == [
        "welcome.", "intro here.", "go to the next slide.", "second part first."]
    assert _names(w.part_paths) == ["part01.txt", "part02.txt"]
    assert _lines(w.part_paths[0]) == ["welcome.", "intro here."]     # cue excluded
    assert _lines(w.part_paths[1]) == ["second part first."]
    assert w.parts[0] == ["welcome.", "intro here."]


def test_next_part_button_writes_no_cue_line(tmp_path):
    w = lt.TranscriptWriter(base_dir=str(tmp_path))
    w.add_sentence("a.")
    w.next_part()                       # ENTER button: no text
    w.add_sentence("b.")
    w.close()
    assert _lines(w.complete_path) == ["a.", "b."]      # nothing injected
    assert _names(w.part_paths) == ["part01.txt", "part02.txt"]


def test_back_to_back_advances_create_no_empty_part(tmp_path):
    w = lt.TranscriptWriter(base_dir=str(tmp_path))
    w.add_sentence("a.")
    w.add_cue("go to the next slide.")
    w.next_part()                       # second advance, no content between
    w.add_sentence("b.")
    w.close()
    assert _names(w.part_paths) == ["part01.txt", "part02.txt"]
    assert _lines(w.part_paths[0]) == ["a."]
    assert _lines(w.part_paths[1]) == ["b."]


def test_session_dirs_are_unique(tmp_path):
    w1 = lt.TranscriptWriter(base_dir=str(tmp_path))
    w2 = lt.TranscriptWriter(base_dir=str(tmp_path))
    assert w1.session_dir != w2.session_dir
    w1.close()
    w2.close()


def test_no_speech_writes_nothing(tmp_path):
    w = lt.TranscriptWriter(base_dir=str(tmp_path))
    w.close()
    assert w.sentence_count == 0
    assert w.part_paths == []
    assert not os.path.exists(w.complete_path)
