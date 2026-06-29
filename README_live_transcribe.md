# Live Microphone Transcriber

Records from the microphone, transcribes speech to text **live and offline**,
groups the text into sentences, and saves them to `.txt` files **as you speak**.
You can split the transcript into parts with your voice by saying a cue phrase.

## How it works

| Step | Library | Notes |
|------|---------|-------|
| Audio capture | `sounddevice` | First external mic (by name), else default mic |
| Speech-to-text | `vosk` | Offline, streaming, **no LLM**; downloads a ~40 MB model on first run |
| Punctuation restore | `deepmultilingualpunctuation` | Token-classification model; downloads on first run |
| Sentence split | `nltk` | `punkt` tokenizer, downloaded on first run |

Vosk produces no punctuation, so punctuation is restored before splitting into
sentences. If the punctuation model can't be loaded (e.g. no internet on the
first run), the program automatically falls back to **pause-based
segmentation** (one entry per spoken utterance) and prints a warning.

## Setup

```powershell
pip install -r requirements.txt
```

> `deepmultilingualpunctuation` installs `transformers` + `torch` (a large
> download). To skip it, remove that line from `requirements.txt`; the program
> still works with pause-based segmentation.

## Usage

```powershell
python live_transcribe.py
```

- **SPACE** — start recording (the live partial transcription is shown)
- **ESC** — stop recording
- **Ctrl+C** — stop early (files written so far are kept)
- say **"go to the next slide"** — start a new part file

Each completed sentence is appended to disk immediately (and flushed), so the
files grow live while you talk.

## Output files

Each run creates its own session folder:

```
transcripts/
  20260629_153000/
    complete.txt   # the whole transcript, one sentence per line
    part01.txt     # speech before the first cue
    part02.txt     # speech after the 1st "go to the next slide"
    part03.txt     # speech after the 2nd cue ...
```

- **complete.txt** holds the full raw transcript in one piece, **including**
  the cue sentences (it represents the raw recorded speech).
- **partNN.txt** files hold the speech split at each cue, **without** the cue
  sentences.

## Voice-controlled splitting

Saying **"go to the next slide"** starts a new part file. Detection is
case- and punctuation-insensitive, but the phrase must be its **own sentence**
— pause briefly before and after it so the recognizer treats it as a separate
utterance. Anything spoken before the first cue goes into `part01.txt`. Change
the phrase via the `CUE_PHRASE` constant near the top of `live_transcribe.py`.

## Microphone selection

"External" mics are detected by name keywords (USB, headset, bluetooth,
webcam, brand names, ...). The first match wins. If none match, the Windows
default input device is used. If there is no input device at all, the program
prints an error and exits. Edit `EXTERNAL_KEYWORDS` / `BUILTIN_KEYWORDS` near
the top of `live_transcribe.py` to tune this for your hardware.
