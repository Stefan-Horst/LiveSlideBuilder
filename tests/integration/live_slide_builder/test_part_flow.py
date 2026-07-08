"""End-to-end part flow: replicates record_and_transcribe's dispatch (content
sentences, a spoken cue, and an ENTER button advance) against a real
TranscriptWriter + SlideSystem, checking the .txt/.png files and complete.txt."""

import os
import time

import pytest

import live_slide_builder as lt
import slides

pytestmark = pytest.mark.integration


def test_cue_and_enter_advance_end_to_end(design_dir, tmp_path):
    design = slides.Design(design_dir)
    builder = slides.SlideBuilder(api_key="", use_ollama=False)   # heuristic, offline
    system = slides.SlideSystem(design, builder, "5 July 2026")
    writer = lt.TranscriptWriter(base_dir=str(tmp_path))
    state = {"dirty": False}

    def finalize():
        if state["dirty"] and writer.part_paths:
            png = os.path.splitext(writer.part_paths[-1])[0] + ".png"
            system.finalize(png, len(writer.parts))

    def add(sentence):
        writer.add_sentence(sentence)
        state["dirty"] = True
        system.update(writer.parts[-1], len(writer.parts))

    def cue(sentence):
        writer.add_cue(sentence)
        finalize()
        state["dirty"] = False
        system.reset(len(writer.parts) + 1)

    def enter():
        writer.next_part()
        finalize()
        state["dirty"] = False
        system.reset(len(writer.parts) + 1)

    try:
        add("welcome to part one.")
        time.sleep(0.2)
        cue("spring zur nächsten folie.")     # spoken cue
        time.sleep(0.4)
        add("this is part two.")
        time.sleep(0.2)
        enter()                                # ENTER button
        time.sleep(0.4)
        add("this is part three.")
        time.sleep(0.2)
        finalize()                             # end of recording
        time.sleep(0.4)
    finally:
        system.stop()
        writer.close()

    session = writer.session_dir
    txts = sorted(f for f in os.listdir(session) if f.startswith("part") and f.endswith(".txt"))
    pngs = sorted(f for f in os.listdir(session) if f.startswith("part") and f.endswith(".png"))
    assert txts == ["part01.txt", "part02.txt", "part03.txt"]
    assert pngs == ["part01.png", "part02.png", "part03.png"]

    with open(writer.complete_path, encoding="utf-8") as f:
        complete = [line.strip() for line in f]
    assert complete == [
        "welcome to part one.",
        "spring zur nächsten folie.",   # spoken cue kept in the raw transcript
        "this is part two.",
        "this is part three.",          # ENTER injected nothing
    ]
