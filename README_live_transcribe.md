# Live Microphone Transcriber

Records from the microphone, transcribes speech to text **live and offline**,
groups the text into sentences, and saves them to a `.txt` file.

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
- **ESC** — stop recording, segment, and save
- **Ctrl+C** — quit without saving

The result is written to `transcripts/transcript_YYYYMMDD_HHMMSS.txt`, one
sentence per line.

## Microphone selection

"External" mics are detected by name keywords (USB, headset, bluetooth,
webcam, brand names, ...). The first match wins. If none match, the Windows
default input device is used. If there is no input device at all, the program
prints an error and exits. Edit `EXTERNAL_KEYWORDS` / `BUILTIN_KEYWORDS` near
the top of `live_transcribe.py` to tune this for your hardware.
