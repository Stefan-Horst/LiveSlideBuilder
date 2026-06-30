"""
Live microphone -> text -> sentence segmentation (Windows console app).

Pipeline
--------
1. Pick a microphone:
     - prefer the first "external" input device (matched by name keywords:
       USB / headset / bluetooth / webcam / etc.),
     - otherwise fall back to the Windows default input device,
     - if there is no input device at all -> print an error and exit.
2. Press SPACE to start recording. Audio is streamed to the offline Vosk
   speech-to-text engine (no LLM, no internet needed after the model is
   downloaded once). The current partial transcription is shown live.
3. Each time Vosk closes an utterance (on a natural pause), the text is sent
   to a background worker that restores punctuation with
   `deepmultilingualpunctuation` and splits it into sentences with `nltk`.
   Every finished sentence is appended to disk live (and flushed):
     - the complete transcript:  transcripts/<timestamp>/complete.txt
     - the current part file:     transcripts/<timestamp>/partNN.txt
   Saying the cue sentence "go to the next slide" starts a new part file. The
   cue is kept in complete.txt (which holds the raw recorded speech) but is left
   out of the part files. Speech before the first cue becomes part 1.
4. Press ESC to stop.
5. A separate window shows a live slide for the current part (title + bullet
   points), rebuilt as you speak via a local Ollama model (heuristic fallback if
   Ollama is unavailable). The cue resets the slide for the new part; each
   finished part's slide is saved as a PNG next to its .txt file.

Dependencies (see requirements.txt):
    pip install sounddevice vosk nltk deepmultilingualpunctuation

The Vosk model, the punctuation model and the nltk tokenizer data are all
downloaded automatically on first run.
"""

import sys
import os
import re
import json
import time
import queue
import threading
import zipfile
import urllib.request
import urllib.error

# msvcrt is Windows-only and used for non-blocking key detection in the console.
try:
    import msvcrt
except ImportError:
    print("ERROR: This program is designed for Windows (it uses the msvcrt module).")
    sys.exit(1)


# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #

# Load .env early so LANGUAGE / ANTHROPIC_API_KEY / CLAUDE_MODEL are available
# before the constants below (and the slide builder) are resolved.
try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

# Spoken language. Set LANGUAGE in .env to "en" (English) or "de" (German). Each
# entry selects the Vosk speech-to-text models, the nltk sentence-splitting
# language, the cue phrase, and the language the slides are written in.
#
# Each language has two Vosk models, chosen with VOSK_QUALITY in .env:
#   "performance" -> smaller, faster, lower latency (default)
#   "quality"     -> large model, more accurate but slower + a ~2 GB download
LANGUAGES = {
    "en": {
        "name": "English",
        "nltk": "english",
        "cue": "go to the next slide",
        "vosk_models": {
            "performance": "vosk-model-en-us-0.22-lgraph",   # ~128 MB
            "quality": "vosk-model-en-us-0.22",              # ~1.8 GB
        },
    },
    "de": {
        "name": "German",
        "nltk": "german",
        "cue": "spring zur nächsten folie",
        "vosk_models": {
            "performance": "vosk-model-small-de-0.15",       # ~45 MB
            "quality": "vosk-model-de-0.21",                 # ~1.9 GB
        },
    },
}
LANGUAGE = os.environ.get("LANGUAGE", "en").strip().lower()
if LANGUAGE not in LANGUAGES:
    LANGUAGE = "en"
_LANG = LANGUAGES[LANGUAGE]
LANGUAGE_NAME = _LANG["name"]
NLTK_LANGUAGE = _LANG["nltk"]

# Speech-to-text model quality: "performance" (default) or "quality".
VOSK_QUALITY = os.environ.get("VOSK_QUALITY", "performance").strip().lower()
if VOSK_QUALITY not in ("performance", "quality"):
    VOSK_QUALITY = "performance"

# Offline Vosk speech-to-text model (auto-downloaded on first run for the
# selected language + quality).
VOSK_MODEL_NAME = _LANG["vosk_models"][VOSK_QUALITY]
VOSK_MODEL_URL = f"https://alphacephei.com/vosk/models/{VOSK_MODEL_NAME}.zip"

# Punctuation-restoration model (Hugging Face id).
#   "oliverguhr/fullstop-punctuation-multilang-large" -> default, most accurate (large)
#   "kredor/punctuate-all"                            -> smaller multilingual alternative
PUNCT_MODEL = "oliverguhr/fullstop-punctuation-multilang-large"

# Preferred capture sample rate. Vosk works best at 16 kHz; if the chosen
# device does not support it we fall back to the device's default rate (Vosk
# handles the resampling internally).
TARGET_SAMPLERATE = 16000

# Heuristic name matching for "external" vs "built-in" microphones.
EXTERNAL_KEYWORDS = (
    "usb", "headset", "head set", "bluetooth", "wireless", "webcam", "web cam",
    "external", "airpods", "buds", "jabra", "logitech", "blue", "yeti", "rode",
    "rdebyte", "samson", "shure", "snowball", "hyperx", "razer", "steelseries",
    "elgato", "fifine", "boya",
)
BUILTIN_KEYWORDS = (
    "realtek", "internal", "built-in", "built in", "integrated",
    "intel smart sound", "microphone array", "synaptics", "amd audio",
)

# Where transcripts are written. Each recording session gets its own subfolder:
#   <OUTPUT_DIR>/<timestamp>/complete.txt  +  part01.txt, part02.txt, ...
OUTPUT_DIR = "transcripts"

# Saying this sentence starts a new part file (language-specific - set in the
# LANGUAGES table above). Matched case- and punctuation-insensitively, and is
# never written to any file.
CUE_PHRASE = _LANG["cue"]

# Live visual slides: build a slide per part and show it in a window.
SLIDES_ENABLED = True
DESIGN_DIR = os.path.join("designs", "coba")

# Key codes returned by msvcrt.getwch()
KEY_SPACE = " "
KEY_ESC = "\x1b"


# --------------------------------------------------------------------------- #
# Dependency loading (friendly errors instead of raw tracebacks)
# --------------------------------------------------------------------------- #

def load_dependencies():
    """Import the third-party libraries, exiting cleanly if any is missing."""
    mods = {}
    try:
        import sounddevice as sd
        mods["sd"] = sd
    except Exception as exc:  # ImportError or PortAudio load error
        print("ERROR: could not load 'sounddevice'.")
        print(f"       ({exc})")
        print("       Install it with:  pip install sounddevice")
        sys.exit(1)

    try:
        from vosk import Model, KaldiRecognizer, SetLogLevel
        mods["Model"] = Model
        mods["KaldiRecognizer"] = KaldiRecognizer
        SetLogLevel(-1)  # silence Vosk's verbose stderr logging
    except Exception as exc:
        print("ERROR: could not load 'vosk'.")
        print(f"       ({exc})")
        print("       Install it with:  pip install vosk")
        sys.exit(1)

    try:
        import nltk
        mods["nltk"] = nltk
    except Exception as exc:
        print("ERROR: could not load 'nltk'.")
        print(f"       ({exc})")
        print("       Install it with:  pip install nltk")
        sys.exit(1)

    return mods


# --------------------------------------------------------------------------- #
# Microphone selection
# --------------------------------------------------------------------------- #

def list_input_devices(sd):
    """Return [(index, info_dict), ...] for every device with input channels."""
    devices = sd.query_devices()
    return [(i, d) for i, d in enumerate(devices) if d.get("max_input_channels", 0) > 0]


def select_microphone(sd):
    """
    Choose a microphone according to the spec:
      1. first 'external' input device (by name heuristic),
      2. else the system default input device,
      3. else the first available input device.
    Returns (device_index, device_name) or (None, None) if none exist.
    """
    inputs = list_input_devices(sd)
    if not inputs:
        return None, None

    # 1) First external-looking device.
    for idx, info in inputs:
        name = info["name"].lower()
        looks_external = any(k in name for k in EXTERNAL_KEYWORDS)
        looks_builtin = any(k in name for k in BUILTIN_KEYWORDS)
        if looks_external and not looks_builtin:
            return idx, info["name"]

    # 2) System default input device.
    try:
        default_idx = sd.default.device[0]
    except Exception:
        default_idx = None
    if isinstance(default_idx, int) and default_idx >= 0:
        try:
            return default_idx, sd.query_devices(default_idx)["name"]
        except Exception:
            pass

    # 3) First input device.
    idx, info = inputs[0]
    return idx, info["name"]


def choose_samplerate(sd, device_idx):
    """Use 16 kHz if the device supports it, otherwise the device default."""
    try:
        sd.check_input_settings(
            device=device_idx, samplerate=TARGET_SAMPLERATE,
            channels=1, dtype="int16",
        )
        return TARGET_SAMPLERATE
    except Exception:
        info = sd.query_devices(device_idx)
        return int(info["default_samplerate"])


# --------------------------------------------------------------------------- #
# Model / data bootstrapping
# --------------------------------------------------------------------------- #

def _download_progress(count, block_size, total_size):
    if total_size > 0:
        pct = min(100, count * block_size * 100 // total_size)
        sys.stdout.write(f"\r  downloading Vosk model: {pct:3d}%")
        sys.stdout.flush()


def ensure_vosk_model(model_name=None):
    """Download + unzip a Vosk model into ./models/ if not already present.
    Defaults to the model for the selected LANGUAGE."""
    model_name = model_name or VOSK_MODEL_NAME
    target = os.path.join("models", model_name)
    if os.path.isdir(target):
        return target

    url = f"https://alphacephei.com/vosk/models/{model_name}.zip"
    print(f"Vosk model '{model_name}' not found. Downloading...")
    zip_path = model_name + ".zip"
    try:
        urllib.request.urlretrieve(url, zip_path, _download_progress)
        sys.stdout.write("\n")
        print("  extracting...")
        os.makedirs("models", exist_ok=True)
        with zipfile.ZipFile(zip_path) as zf:
            zf.extractall("models")
    except (urllib.error.URLError, OSError) as exc:
        print(f"\nERROR: could not download the Vosk model ({exc}).")
        print("       Check your internet connection, or download it manually from:")
        print(f"       {url}")
        print(f"       and unzip it as ./models/{model_name}/")
        sys.exit(1)
    finally:
        if os.path.exists(zip_path):
            try:
                os.remove(zip_path)
            except OSError:
                pass

    if not os.path.isdir(target):
        print("ERROR: Vosk model did not extract to the expected folder.")
        sys.exit(1)
    return target


def ensure_all_vosk_models():
    """Download the active-quality (VOSK_QUALITY) Vosk model for every configured
    language, so a later LANGUAGE switch needs no download. Switching VOSK_QUALITY
    later downloads its model on demand. A single failure is non-fatal."""
    for code, cfg in LANGUAGES.items():
        try:
            ensure_vosk_model(cfg["vosk_models"][VOSK_QUALITY])
        except SystemExit:
            print(f"  (could not download the {code} Vosk model; skipping)")


def ensure_nltk_data(nltk):
    """Make sure the sentence tokenizer data is available (punkt / punkt_tab)."""
    for resource in ("punkt", "punkt_tab"):
        try:
            nltk.data.find(f"tokenizers/{resource}")
        except LookupError:
            try:
                nltk.download(resource, quiet=True)
            except Exception:
                # Newer nltk only needs punkt_tab; older only needs punkt.
                # As long as one of them is present sent_tokenize works.
                pass


def _build_punctuation_model(model_name):
    """
    Build a deepmultilingualpunctuation PunctuationModel whose internal
    transformers pipeline is created with the current API.

    The published library calls `pipeline("ner", model, grouped_entities=False)`,
    but `grouped_entities` was removed in modern transformers. Its correct
    replacement is `aggregation_strategy="none"` (per-token labels), which is
    exactly what the library's predict() expects (it reads result[i]['entity']).
    Grouped/"simple" aggregation would emit 'entity_group' instead and break it.

    Only `self.pipe` is needed by the library's methods, so we create the
    instance with __new__ and attach the pipeline ourselves.
    """
    from deepmultilingualpunctuation import PunctuationModel
    from transformers import pipeline
    import torch

    device = 0 if torch.cuda.is_available() else -1
    pipe = pipeline(
        "token-classification",
        model=model_name,
        aggregation_strategy="none",
        device=device,
    )
    model = PunctuationModel.__new__(PunctuationModel)
    model.pipe = pipe
    return model


def load_punctuation_model():
    """
    Load the punctuation-restoration model. Returns a callable
    restore(text) -> text, or None if the model is unavailable (in which
    case the caller falls back to pause-based segmentation).
    """
    try:
        from deepmultilingualpunctuation import PunctuationModel
    except Exception as exc:
        print("WARNING: 'deepmultilingualpunctuation' is not installed "
              f"({exc}).")
        print("         Falling back to pause-based segmentation "
              "(one entry per spoken utterance).")
        return None

    print("Loading punctuation model (first run downloads it; this can "
          "take a while)...")

    # Preferred path: build the pipeline with the modern transformers API.
    try:
        model = _build_punctuation_model(PUNCT_MODEL)
    except Exception as exc_modern:
        # Fallback: the library's own constructor, which works on older
        # transformers versions that still accept `grouped_entities`.
        try:
            model = PunctuationModel(model=PUNCT_MODEL)
        except Exception as exc_legacy:
            print("WARNING: could not load the punctuation model "
                  f"({exc_modern} / {exc_legacy}).")
            print("         Falling back to pause-based segmentation "
                  "(one entry per spoken utterance).")
            return None

    # Warm up / validate the model with a tiny inference.
    try:
        model.restore_punctuation("hello world this is a test")
    except Exception as exc:
        print(f"WARNING: punctuation model failed its self-test ({exc}).")
        print("         Falling back to pause-based segmentation "
              "(one entry per spoken utterance).")
        return None

    print("  punctuation model ready.")
    return model.restore_punctuation


# --------------------------------------------------------------------------- #
# Segmentation
# --------------------------------------------------------------------------- #

def make_segmenter(nltk, restore_punctuation, language="english"):
    """
    Build a function utterance_text -> [sentence, sentence, ...].

    If a punctuation model is available: restore punctuation, then split with
    nltk. Otherwise: treat each utterance as a single segment (pause-based).
    """
    from nltk.tokenize import sent_tokenize

    def segment(text):
        text = (text or "").strip()
        if not text:
            return []

        if restore_punctuation is None:
            # Pure pause-based fallback: the utterance itself is one segment.
            return [text]

        try:
            restored = restore_punctuation(text).strip()
        except Exception:
            restored = text

        try:
            sentences = sent_tokenize(restored, language=language)
        except Exception:
            # Last-resort split if tokenizer data is missing.
            import re
            sentences = re.split(r"(?<=[.!?])\s+", restored)

        return [s.strip() for s in sentences if s.strip()]

    return segment


# --------------------------------------------------------------------------- #
# Cue detection (voice command to split the transcript into parts)
# --------------------------------------------------------------------------- #

def _normalize(text):
    """Lower-case, drop punctuation, and collapse whitespace for comparison."""
    text = re.sub(r"[^\w\s]", " ", text.lower())
    return re.sub(r"\s+", " ", text).strip()


_CUE_NORMALIZED = _normalize(CUE_PHRASE)


def is_cue(sentence):
    """True if the part-splitting cue phrase appears in a segmented sentence.

    Matched as a whole phrase on word boundaries (not necessarily the entire
    sentence), so a stray word the recognizer adds before or after the cue - e.g.
    "einen spring zur nächsten folie" - still triggers a new part."""
    norm = f" {_normalize(sentence)} "
    return f" {_CUE_NORMALIZED} " in norm


# --------------------------------------------------------------------------- #
# Recording / transcription loop
# --------------------------------------------------------------------------- #

def drain_pending_key():
    """Consume any keystrokes already sitting in the console buffer."""
    while msvcrt.kbhit():
        msvcrt.getwch()


def wait_for_start(slide_window=None):
    """Block until SPACE is pressed (console or slide window). Pumps the slide
    window so it stays responsive while waiting."""
    drain_pending_key()
    while True:
        if slide_window is not None and not slide_window.closed:
            if slide_window.pop_key() == "space":
                return
            slide_window.pump()
        if msvcrt.kbhit():
            ch = msvcrt.getwch()
            # Function/arrow keys arrive as a 2-char sequence; swallow the tail.
            if ch in ("\x00", "\xe0"):
                if msvcrt.kbhit():
                    msvcrt.getwch()
                continue
            if ch == KEY_SPACE:
                return
        time.sleep(0.02)


def _poll_key(slide_window=None):
    """Return 'esc', 'space', or None from the console or the slide window. If
    both are pending, 'esc' wins."""
    keys = set()
    while msvcrt.kbhit():
        ch = msvcrt.getwch()
        if ch in ("\x00", "\xe0"):           # 2-char function/arrow key
            if msvcrt.kbhit():
                msvcrt.getwch()
            continue
        if ch == KEY_ESC:
            keys.add("esc")
        elif ch == KEY_SPACE:
            keys.add("space")
    if slide_window is not None:
        while True:
            key = slide_window.pop_key()
            if key is None:
                break
            if key in ("esc", "space"):
                keys.add(key)
    if "esc" in keys:
        return "esc"
    if "space" in keys:
        return "space"
    return None


def show_partial(text):
    line = ("listening> " + text)[:79].ljust(79)
    sys.stdout.write("\r" + line)
    sys.stdout.flush()


def record_and_transcribe(sd, recognizer, device_idx, samplerate, segment, writer,
                          slide_window=None, slide_system=None):
    """
    Stream microphone audio into Vosk until ESC is pressed. Finalized utterances
    are segmented in a background thread; each resulting sentence is either the
    cue (-> finish the current slide, start a new part) or written live, via
    `writer`, to the complete transcript and the current part file. As sentences
    arrive the current part's slide is rebuilt and the window updated; when a
    part ends its slide is saved as a PNG next to the part .txt file.
    """
    audio_q = queue.Queue()
    text_q = queue.Queue()
    state = {"part_dirty": False}      # current part has content not yet saved

    def audio_callback(indata, frames, time_info, status):
        # `status` may report overflows; we ignore them and keep streaming.
        audio_q.put(bytes(indata))

    def finalize_current_slide():
        if slide_system is not None and state["part_dirty"] and writer.part_paths:
            png_path = os.path.splitext(writer.part_paths[-1])[0] + ".png"
            slide_system.finalize(png_path, len(writer.parts))

    def segmentation_worker():
        while True:
            utterance = text_q.get()
            if utterance is None:
                break
            for sentence in segment(utterance):
                if is_cue(sentence):
                    writer.add_cue(sentence)
                    finalize_current_slide()        # save the finished slide
                    state["part_dirty"] = False
                    if slide_system is not None:
                        slide_system.reset()         # clean slide for the new part
                else:
                    writer.add_sentence(sentence)
                    state["part_dirty"] = True
                    if slide_system is not None:
                        slide_system.update(writer.parts[-1], len(writer.parts))

    worker = threading.Thread(target=segmentation_worker, daemon=True)
    worker.start()

    last_partial = None
    paused = False
    win = slide_window
    try:
        with sd.RawInputStream(
            samplerate=samplerate, blocksize=8000, device=device_idx,
            dtype="int16", channels=1, callback=audio_callback,
        ):
            print("\n>>> Recording. Speak now.  SPACE = pause/resume,  "
                  "ESC = stop. <<<\n")
            while True:
                # Refresh the slide window with any freshly rendered slide.
                if win is not None:
                    if win.closed:
                        win = None
                    else:
                        img = slide_system.drain_image() if slide_system else None
                        if img is not None:
                            win.show(img)
                        win.pump()

                # ESC = stop; SPACE = pause/resume (console or slide window).
                key = _poll_key(win)
                if key == "esc":
                    break
                if key == "space":
                    paused = not paused
                    if paused:
                        # Keep the speech said up to the pause, then ignore audio
                        # until SPACE is pressed again.
                        while not audio_q.empty():
                            if recognizer.AcceptWaveform(audio_q.get()):
                                t = json.loads(recognizer.Result()).get("text", "").strip()
                                if t:
                                    text_q.put(t)
                        flush = json.loads(recognizer.FinalResult()).get("text", "").strip()
                        if flush:
                            text_q.put(flush)
                        last_partial = None
                        sys.stdout.write("\r" + " " * 79 + "\r")
                        print("[paused]  SPACE = resume,  ESC = stop")
                    else:
                        # Resume: drop whatever was captured while paused.
                        try:
                            while True:
                                audio_q.get_nowait()
                        except queue.Empty:
                            pass
                        print("[recording resumed]")

                try:
                    data = audio_q.get(timeout=0.1)
                except queue.Empty:
                    continue

                if paused:
                    continue          # discard audio captured while paused

                if recognizer.AcceptWaveform(data):
                    result = json.loads(recognizer.Result())
                    text = result.get("text", "").strip()
                    if text:
                        text_q.put(text)
                        last_partial = None
                        show_partial("")
                else:
                    partial = json.loads(recognizer.PartialResult()).get("partial", "")
                    if partial and partial != last_partial:
                        last_partial = partial
                        show_partial(partial)
    finally:
        sys.stdout.write("\r" + " " * 79 + "\r")
        sys.stdout.flush()

        # Process whatever audio is still buffered, then flush the recognizer.
        # (Skip if paused - that audio was meant to be ignored.)
        while not audio_q.empty():
            data = audio_q.get()
            if not paused and recognizer.AcceptWaveform(data):
                text = json.loads(recognizer.Result()).get("text", "").strip()
                if text:
                    text_q.put(text)
        if not paused:
            final_text = json.loads(recognizer.FinalResult()).get("text", "").strip()
            if final_text:
                text_q.put(final_text)

        # Let the segmentation worker finish the queue, then stop it.
        text_q.put(None)
        worker.join(timeout=60)

        # Save the slide for the final part (the one with no closing cue).
        finalize_current_slide()


# --------------------------------------------------------------------------- #
# Output (live, during recording)
# --------------------------------------------------------------------------- #

class TranscriptWriter:
    """
    Writes transcribed sentences to disk live, while recording:

        <OUTPUT_DIR>/<timestamp>/complete.txt   -> every sentence, in order
        <OUTPUT_DIR>/<timestamp>/partNN.txt     -> sentences of one part

    A "part" is the speech between two cue sentences. The cue is written to
    complete.txt (the raw transcript) but not to the part files. Recording
    starts with part 1 active, so anything said before the first cue is part 1.

    Files are created lazily (an empty part produces no file) and are flushed
    after every sentence so the .txt files grow live during recording.
    """

    def __init__(self, base_dir=OUTPUT_DIR):
        timestamp = time.strftime("%Y%m%d_%H%M%S")
        # Guard against two sessions starting within the same second.
        session_dir = os.path.join(base_dir, timestamp)
        suffix = 1
        while os.path.exists(session_dir):
            suffix += 1
            session_dir = os.path.join(base_dir, f"{timestamp}_{suffix}")
        os.makedirs(session_dir)
        self.session_dir = session_dir
        self.complete_path = os.path.join(self.session_dir, "complete.txt")

        self.part_paths = []       # paths of the part files actually created
        self.parts = []            # list of [sentence, ...] per part (for summary)
        self.sentence_count = 0

        self._complete_file = None
        self._part_file = None
        self._parts_created = 0
        self._pending_new_part = False
        self._lock = threading.Lock()

    def _open_new_part(self):
        if self._part_file is not None:
            self._part_file.close()
        self._parts_created += 1
        path = os.path.join(self.session_dir, f"part{self._parts_created:02d}.txt")
        self._part_file = open(path, "w", encoding="utf-8")
        self.part_paths.append(path)
        self.parts.append([])

    def add_sentence(self, sentence):
        """Append one sentence to the complete file and the current part file."""
        with self._lock:
            if self._complete_file is None:
                self._complete_file = open(self.complete_path, "w", encoding="utf-8")
            self._complete_file.write(sentence + "\n")
            self._complete_file.flush()

            if self._part_file is None or self._pending_new_part:
                self._open_new_part()
                self._pending_new_part = False
            self._part_file.write(sentence + "\n")
            self._part_file.flush()
            self.parts[-1].append(sentence)

            self.sentence_count += 1

    def add_cue(self, sentence):
        """Write the cue to the complete transcript only (it is part of the raw
        recorded speech), then start a new part for the sentences that follow.
        The cue is intentionally not written to any part file."""
        with self._lock:
            if self._complete_file is None:
                self._complete_file = open(self.complete_path, "w", encoding="utf-8")
            self._complete_file.write(sentence + "\n")
            self._complete_file.flush()
            self._pending_new_part = True
            self.sentence_count += 1

    def close(self):
        with self._lock:
            if self._complete_file is not None:
                self._complete_file.close()
                self._complete_file = None
            if self._part_file is not None:
                self._part_file.close()
                self._part_file = None


# --------------------------------------------------------------------------- #
# Live slides setup
# --------------------------------------------------------------------------- #

def setup_slides():
    """Create the slide builder, background system and window. Returns
    (slide_window, slide_system), or (None, None) if slides are disabled or
    unavailable (recording then proceeds without slides)."""
    if not SLIDES_ENABLED:
        return None, None
    try:
        import slides
        design = slides.Design(DESIGN_DIR)
        builder = slides.SlideBuilder(language=LANGUAGE_NAME)  # API key, else Ollama
        date_str = time.strftime("%d %B %Y")
        slide_window = slides.SlideWindow(design)            # window first ...
        slide_system = slides.SlideSystem(design, builder, date_str)
        slide_window.show(slides.blank_slide(design, date_str))
        slide_window.pump()
        print(f"\nSlides: ON   (builder: {builder.backend})")
        if not builder.uses_model:
            print("        Tip: put ANTHROPIC_API_KEY in .env for the Claude API, or")
            print("        install Ollama + run 'ollama pull qwen2.5:3b' for offline slides.")
        return slide_window, slide_system
    except Exception as exc:
        print(f"\nSlides: OFF  ({exc})")
        return None, None


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #

def main():
    print("=" * 70)
    print(" Live microphone -> text -> sentence segmentation")
    print("=" * 70)
    print(f"Language: {LANGUAGE_NAME}  |  STT quality: {VOSK_QUALITY} "
          f"({VOSK_MODEL_NAME})  (change LANGUAGE / VOSK_QUALITY in .env)")

    mods = load_dependencies()
    sd = mods["sd"]
    nltk = mods["nltk"]

    # --- microphone ---
    device_idx, device_name = select_microphone(sd)
    if device_idx is None:
        print("\nERROR: No microphone / audio input device detected.")
        print("       Please connect a microphone and try again.")
        sys.exit(1)
    samplerate = choose_samplerate(sd, device_idx)
    print(f"\nMicrophone: [{device_idx}] {device_name}")
    print(f"Sample rate: {samplerate} Hz")

    # --- models / data ---
    model_path = ensure_vosk_model()
    speech_model = mods["Model"](model_path)
    ensure_nltk_data(nltk)
    restore_punctuation = load_punctuation_model()
    segment = make_segmenter(nltk, restore_punctuation, NLTK_LANGUAGE)

    # --- live slides (best effort; recording still works if this fails) ---
    slide_window, slide_system = setup_slides()

    # --- record ---
    writer = TranscriptWriter()
    print("\nReady.")
    print("  SPACE  = start recording  (and pause / resume while recording)")
    print(f'  say "{CUE_PHRASE}" = finish this slide, start the next part')
    print("  ESC    = stop recording and save (console or slide window)")
    print("  Ctrl+C = stop (files written so far are kept)")
    try:
        wait_for_start(slide_window)
        recognizer = mods["KaldiRecognizer"](speech_model, samplerate)
        record_and_transcribe(sd, recognizer, device_idx, samplerate, segment,
                              writer, slide_window, slide_system)
    except KeyboardInterrupt:
        print("\nInterrupted.")
    finally:
        writer.close()
        if slide_system is not None:
            slide_system.stop()          # flush the final part's slide PNG

    # --- summary ---
    if writer.sentence_count == 0:
        print("\nNo speech was captured; nothing was saved.")
        try:
            os.rmdir(writer.session_dir)  # remove the (empty) session folder
        except OSError:
            pass
        if slide_window is not None:
            slide_window.close()
        return

    print(f"\nCaptured {writer.sentence_count} sentence(s) in "
          f"{len(writer.parts)} part(s):")
    for i, part in enumerate(writer.parts, 1):
        print(f"\n  --- part {i}  ({os.path.basename(writer.part_paths[i - 1])}) ---")
        for sentence in part:
            print(f"    {sentence}")
    print(f"\nComplete transcript: {os.path.abspath(writer.complete_path)}")
    print(f"Session folder:      {os.path.abspath(writer.session_dir)}")

    # Keep the slide window open so the final slide can be reviewed.
    if slide_window is not None and not slide_window.closed:
        slide_window.show(slide_system.current_image())
        print("\n(Close the slide window to exit.)")
        slide_window.mainloop()


if __name__ == "__main__":
    main()
