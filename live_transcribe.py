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
   The resulting sentences are appended (in order) to an in-memory array.
4. Press ESC to stop. The array of sentences is written to a .txt file.

Dependencies (see requirements.txt):
    pip install sounddevice vosk nltk deepmultilingualpunctuation

The Vosk model, the punctuation model and the nltk tokenizer data are all
downloaded automatically on first run.
"""

import sys
import os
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

# Offline Vosk speech-to-text model (small English model, ~40 MB).
VOSK_MODEL_NAME = "vosk-model-small-en-us-0.15"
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

# Where the final transcript file is written.
OUTPUT_DIR = "transcripts"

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


def ensure_vosk_model():
    """Download + unzip the Vosk model if it is not already present."""
    if os.path.isdir("models/" + VOSK_MODEL_NAME):
        return "models/" + VOSK_MODEL_NAME

    print(f"Vosk model '{VOSK_MODEL_NAME}' not found. Downloading (~40 MB)...")
    zip_path = VOSK_MODEL_NAME + ".zip"
    try:
        urllib.request.urlretrieve(VOSK_MODEL_URL, zip_path, _download_progress)
        sys.stdout.write("\n")
        print("  extracting...")
        with zipfile.ZipFile(zip_path) as zf:
            zf.extractall(".")
    except (urllib.error.URLError, OSError) as exc:
        print(f"\nERROR: could not download the Vosk model ({exc}).")
        print("       Check your internet connection, or download it manually from:")
        print(f"       {VOSK_MODEL_URL}")
        print(f"       and unzip it next to this script as ./models/{VOSK_MODEL_NAME}/")
        sys.exit(1)
    finally:
        if os.path.exists(zip_path):
            try:
                os.remove(zip_path)
            except OSError:
                pass

    if not os.path.isdir("models/" + VOSK_MODEL_NAME):
        print("ERROR: Vosk model did not extract to the expected folder.")
        sys.exit(1)
    return "models/" + VOSK_MODEL_NAME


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

def make_segmenter(nltk, restore_punctuation):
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
            sentences = sent_tokenize(restored)
        except Exception:
            # Last-resort split if tokenizer data is missing.
            import re
            sentences = re.split(r"(?<=[.!?])\s+", restored)

        return [s.strip() for s in sentences if s.strip()]

    return segment


# --------------------------------------------------------------------------- #
# Recording / transcription loop
# --------------------------------------------------------------------------- #

def drain_pending_key():
    """Consume any keystrokes already sitting in the console buffer."""
    while msvcrt.kbhit():
        msvcrt.getwch()


def wait_for_key(targets):
    """Block until one of the target characters is pressed; return it."""
    drain_pending_key()
    while True:
        if msvcrt.kbhit():
            ch = msvcrt.getwch()
            # Function/arrow keys arrive as a 2-char sequence; swallow the tail.
            if ch in ("\x00", "\xe0"):
                if msvcrt.kbhit():
                    msvcrt.getwch()
                continue
            if ch in targets:
                return ch
        time.sleep(0.02)


def show_partial(text):
    line = ("listening> " + text)[:79].ljust(79)
    sys.stdout.write("\r" + line)
    sys.stdout.flush()


def record_and_transcribe(sd, recognizer, device_idx, samplerate, segment, sentences):
    """
    Stream microphone audio into Vosk until ESC is pressed. Finalized
    utterances are segmented (in a background thread) and appended to
    `sentences` in order.
    """
    audio_q = queue.Queue()
    text_q = queue.Queue()

    def audio_callback(indata, frames, time_info, status):
        # `status` may report overflows; we ignore them and keep streaming.
        audio_q.put(bytes(indata))

    def segmentation_worker():
        while True:
            utterance = text_q.get()
            if utterance is None:
                break
            for sentence in segment(utterance):
                sentences.append(sentence)

    worker = threading.Thread(target=segmentation_worker, daemon=True)
    worker.start()

    last_partial = None
    try:
        with sd.RawInputStream(
            samplerate=samplerate, blocksize=8000, device=device_idx,
            dtype="int16", channels=1, callback=audio_callback,
        ):
            print("\n>>> Recording. Speak now. Press ESC to stop. <<<\n")
            while True:
                # Stop on ESC.
                if msvcrt.kbhit():
                    ch = msvcrt.getwch()
                    if ch == KEY_ESC:
                        break

                try:
                    data = audio_q.get(timeout=0.1)
                except queue.Empty:
                    continue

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
        while not audio_q.empty():
            data = audio_q.get()
            if recognizer.AcceptWaveform(data):
                text = json.loads(recognizer.Result()).get("text", "").strip()
                if text:
                    text_q.put(text)
        final_text = json.loads(recognizer.FinalResult()).get("text", "").strip()
        if final_text:
            text_q.put(final_text)

        # Let the segmentation worker finish the queue, then stop it.
        text_q.put(None)
        worker.join(timeout=60)


# --------------------------------------------------------------------------- #
# Output
# --------------------------------------------------------------------------- #

def save_sentences(sentences):
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    timestamp = time.strftime("%Y%m%d_%H%M%S")
    path = os.path.join(OUTPUT_DIR, f"transcript_{timestamp}.txt")
    with open(path, "w", encoding="utf-8") as f:
        for sentence in sentences:
            f.write(sentence + "\n")
    return os.path.abspath(path)


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #

def main():
    print("=" * 70)
    print(" Live microphone -> text -> sentence segmentation")
    print("=" * 70)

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
    segment = make_segmenter(nltk, restore_punctuation)

    # --- record ---
    sentences = []
    print("\nReady.")
    print("  SPACE = start recording")
    print("  ESC   = stop recording and save")
    print("  Ctrl+C = quit without saving")
    try:
        wait_for_key({KEY_SPACE})
        recognizer = mods["KaldiRecognizer"](speech_model, samplerate)
        record_and_transcribe(sd, recognizer, device_idx, samplerate, segment, sentences)
    except KeyboardInterrupt:
        print("\nInterrupted. Nothing was saved.")
        sys.exit(0)

    # --- output ---
    print(f"\nCaptured {len(sentences)} segment(s):")
    for i, sentence in enumerate(sentences, 1):
        print(f"  {i:>3}. {sentence}")

    if sentences:
        path = save_sentences(sentences)
        print(f"\nSaved to: {path}")
    else:
        print("\nNo speech was captured; nothing was saved.")


if __name__ == "__main__":
    main()
