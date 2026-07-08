# Live Slide Builder

Turns live microphone speech into presentation **slides** based on specified designs. While you talk, the
app transcribes offline, splits the text into sentences, and builds a slide
for each part of your talk — shown live in a separate window and saved as a PNG.
Split your talk into parts by voice (a cue phrase) and switch the spoken
language (English / German). The full transcript is saved too (`complete.txt`
plus per-part `.txt`).

## Example

This is an unedited exemplary transcript & generated slides:

<img src="./sample_transcript/part01.png" alt="Sample Slide 1" width=960 />
<img src="./sample_transcript/part02.png" alt="Sample Slide 2" width=960 />

```
okay, so to start i go with a table of contents for today's presentation.
first i will talk about the pros and cons of metal ice cubes vs water ice cubes.
then i will talk about types of metal ice cubes.
next i will talk about the market for them.
and lastly, i'll give an outlook on how we can integrate them into our products.
the.
the go to the next slide.
the or.
on this slide i will present the pros and cons of metal ice cubes.
that start with the pros saw the first pro metal ice cubes to not melt them.
meaning no additional wall targets in the drink.
secondly, they are reusable and finally, they can come in any design.
now for the cons of metal ice cubes.
first, little ice cubes don't cool as efficiently as water ice cubes.
secondly, they are inevitable and dangerous when swallowed.
and lastly, metal ice cubes have a higher cost than what ice cubes.
the.
```

## How it works

| Step | Library | Notes |
|------|---------|-------|
| Audio capture | `sounddevice` | `MICROPHONE` name if set, else first external mic, else default |
| Speech-to-text | `vosk` | Offline, streaming, no LLM; downloads a model on first run (size depends on language/quality) |
| Punctuation restore | `deepmultilingualpunctuation` | Token-classification model; downloads on first run |
| Sentence split | `nltk` | `punkt` tokenizer, downloaded on first run |
| Slide layout | Claude API *or* Ollama (local) | Claude API if `ANTHROPIC_API_KEY` is in `.env`, else local Ollama; heuristic fallback |
| Slide rendering | `Pillow` + `tkinter` | Renders onto the design, shows a live window, saves PNG |

Vosk produces no punctuation, so punctuation is restored before splitting into
sentences. If the punctuation model can't be loaded (e.g. no internet on the
first run), the program automatically falls back to **pause-based
segmentation** (one entry per spoken utterance) and prints a warning.

## Setup

### Quick setup (recommended)

The all-in-one script creates the virtual environment, installs the Python
dependencies, installs Ollama and pulls the slide model, and pre-downloads the
offline models so the first run is fast:

```powershell
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

Or just double-click **`setup.cmd`**. Useful flags:

```powershell
.\setup.ps1 -SkipOllama          # skip Ollama; use the heuristic slide builder
.\setup.ps1 -SkipModelPrefetch   # fetch the speech/punctuation models on first run instead
```

The script is safe to re-run; it detects and skips anything already in place.

### Manual setup

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
# then install Ollama (see "Live slides" below)
```

> `deepmultilingualpunctuation` installs `transformers` + `torch` (a large
> download). To skip it, remove that line from `requirements.txt`; the program
> still works with pause-based segmentation.

## Usage

```powershell
.\.venv\Scripts\python.exe live_slide_builder.py
```

- **SPACE** — start recording; **press again while recording to pause, once more to resume**
- **ENTER** — go to the next slide / part
- say a **cue phrase** (default **"go to the next slide"**) — the same, by voice
- **ESC** — stop recording and save
- **F5** — toggle the slide window fullscreen (on/off)
- **Ctrl+C** — stop early (files written so far are kept)

Each completed sentence is appended to disk immediately (and flushed), so the
files grow live while you talk.

**Pause/resume** lets you talk *off-slide* without stopping the recording: press
SPACE to pause — audio captured while paused is discarded, so it never reaches
the transcript or the slides (speech *up to* the pause is kept) — and press SPACE
again to resume. Works from the console or the slide window.

## Microphone

By default the app picks the first **external** microphone it recognises (by
name), then the system default, then the first input device. To force a specific
microphone, set `MICROPHONE` in `.env` to part of its name:

```
MICROPHONE=Yeti
```

The match is a **partial, case-insensitive** substring (so `yeti` matches
"Blue Yeti X"), and the **first** matching device wins. If the name isn't found
(or `MICROPHONE` is blank), the app prints a note and uses the automatic
selection above.

## Language (English / German)

Set `LANGUAGE` in `.env` to `en` (default) or `de`:

```
LANGUAGE=de
```

This switches the whole pipeline:

- **Speech-to-text** — the Vosk model for the language + quality (see below),
  auto-downloaded on first run after you change it.
- **Sentence splitting** — nltk uses the right language.
- **Voice cue** — the active language picks its cue list (`CUE_PHRASES_EN` /
  `CUE_PHRASES_DE`, see [Splitting into parts](#splitting-into-parts)).
- **Slides** — the model is told to write the title and bullets in that language.

### Speech-to-text quality

`VOSK_QUALITY` in `.env` picks the Vosk model per language:

| | `performance` (default) | `quality` |
|---|---|---|
| English | `vosk-model-en-us-0.22-lgraph` (~128 MB) | `vosk-model-en-us-0.22` (~1.8 GB) |
| German | `vosk-model-small-de-0.15` (~45 MB) | `vosk-model-de-0.21` (~1.9 GB) |

`performance` is fast and low-latency (the right fit for this real-time app);
`quality` is more accurate but heavier — bigger download, more RAM, slower on
CPU, so the live text trails speech more. `setup.ps1` pre-fetches the *active*
quality for both languages; switching `VOSK_QUALITY` later downloads its model on
the next run.

The punctuation model and the Arial fonts already cover both languages. To add a
language or swap a model, edit the `LANGUAGES` table near the top of
`live_slide_builder.py` (cue phrases live in `.env` — see below). Note the no-AI
**heuristic fallback is English-tuned**, so for German prefer the Claude API or an
Ollama model.

## Output files

Each run creates its own session folder:

```
transcripts/
  20260629_153000/
    complete.txt   # the whole transcript, one sentence per line
    part01.txt     # speech before the first cue
    part01.png     # slide built from part 1
    part02.txt     # speech after the 1st "go to the next slide"
    part02.png     # slide built from part 2
    part03.txt     # speech after the 2nd cue ...
    part03.png
```

- **complete.txt** holds the full raw transcript in one piece, **including**
  the cue sentences (it represents the raw recorded speech).
- **partNN.txt** files hold the speech split at each cue, **without** the cue
  sentences.

## Splitting into parts

Advance to the next part (and its slide) either by **pressing ENTER** or by
**saying a cue phrase** — by default **"go to the next slide"** (English) or
**"spring zur (/auf die) nächste(n) folie"** (German). Either way, speech you said just before
you advance stays in the part you're leaving; anything before the first split goes
into `part01.txt`.

The spoken cue is detected case- and punctuation-insensitively but must be its
**own sentence** — pause briefly before and after it so the recognizer treats it
as a separate utterance.

### Configuring the cue phrases

Cue phrases live in `.env`, per language, as a `|`-separated list — so you can
have **more than one** phrase trigger the next part (handy when the recognizer
tends to hear a slightly different wording):

```
CUE_PHRASES_EN=go to the next slide|next slide please
CUE_PHRASES_DE=spring zur nächsten folie|nächste folie
```

The app uses the list for the active `LANGUAGE`. **Leave a value empty for no
voice cue** — then parts advance only with the **ENTER** key:

```
CUE_PHRASES_EN=
```

## Live slides

While recording, a window shows a slide for the **current part**, rebuilt as you
speak (coalesced to the latest text). Each slide has a **title** and a **body**
of bullet points (with sub-bullets / sub-headers / inline **bold**), rendered
onto a **slide design** and laid out inside that design's bounding boxes, with
the date and part number in the footer. A design is a folder under `designs/`
(with a `design.json` and its assets); choose which one with `DESIGN` in `.env`
(default `example`), so you can keep several designs and switch between them.
Saying the cue **resets the slide** for the new part; when a part ends (cue or
stop) its slide is saved as `partNN.png` next to `partNN.txt`.
`complete.txt`/`partNN.txt` are still written exactly as before.

The window is **resizable** and can be maximized — the slide scales to fit while
keeping the design's aspect ratio, and any leftover area is filled with the
design's `background_color` from `design.json` (letterbox/pillarbox).

### Slide model: Claude API (online) or Ollama (offline)

The slide layout is built by a language model, chosen at **program start**.

**Claude API — best quality.** Put an Anthropic API key in `.env`:

```
ANTHROPIC_API_KEY=sk-ant-...
CLAUDE_MODEL=claude-opus-4-8
```

It's an online, paid API. **Both** `ANTHROPIC_API_KEY` and `CLAUDE_MODEL` must be
set to use it (the model is configured only in `.env`, never hardcoded).
`claude-opus-4-8` is the most capable; set `CLAUDE_MODEL` to `claude-sonnet-4-6`
or `claude-haiku-4-5` for lower cost.
Because slides rebuild on every sentence, a recording makes many small calls —
cost adds up, so choose the model accordingly. Install deps with
`pip install -r requirements.txt` (adds `anthropic` + `python-dotenv`).

**Ollama — offline, used automatically when no key is set.** A local
[Ollama](https://ollama.com) model. One-time setup, in PowerShell:

```powershell
# 1. install Ollama:
irm https://ollama.com/install.ps1 | iex
# 2. pull the slide model:
ollama pull qwen2.5:3b
```

Ollama then runs in the background and the app talks to it at
`http://localhost:11434`. Change the model via `OLLAMA_MODEL` in `slides.py`
(any pulled model works; if the configured one is missing, the first available
model is used).

Bigger models are more faithful to what was said but slower per slide on CPU:

| Model | Pull | Speed (CPU) | Quality |
|-------|------|-------------|---------|
| `qwen2.5:1.5b` | `ollama pull qwen2.5:1.5b` | ~5-10 s | good |
| `qwen2.5:3b` (default) | `ollama pull qwen2.5:3b` | ~10-20 s | recommended |
| `qwen2.5:7b` | `ollama pull qwen2.5:7b` | ~30-50 s | best (laggy live) |

The slide prompt is **extractive** (it reorganises the speaker's own words and is
told never to invent facts), which is the main defence against hallucinated or
generic text — but a larger model follows that instruction more reliably.

**Neither configured?** With no API key and no Ollama, the app falls back to a
**heuristic** builder (keyword title + one bullet per sentence, long points
split) so slides still work — just with cruder titles/structure. The heuristic
also covers transient Claude/Ollama failures. Set `SLIDES_ENABLED = False` in
`live_slide_builder.py` to turn slides off entirely.

Tips:
- Keep the **console focused** (or the slide window) for SPACE/ESC — both accept
  those keys.
- On CPU, an Ollama rebuild takes a few seconds, so the slide trails your speech
  slightly and updates in steps.

## Microphone selection

"External" mics are detected by name keywords (USB, headset, bluetooth,
webcam, brand names, ...). The first match wins. If none match, the Windows
default input device is used. If there is no input device at all, the program
prints an error and exits. Edit `EXTERNAL_KEYWORDS` / `BUILTIN_KEYWORDS` near
the top of `live_slide_builder.py` to tune this for your hardware.

## Tests

Tests live in `tests/`, organised **by type then module**:

```
tests/
  unit/          fast, offline, no models — cue detection, key handling, the
                 transcript writer, language/quality resolution, the segmenter,
                 mic selection, slide-layout helpers, builder routing
  integration/   offline but heavier — design loading + rendering, the threaded
                 slide system, and the full cue / ENTER part flow
```

External services are stubbed, so the suite makes **no network request and never
a paid Claude call**. The one live-Ollama test auto-skips when Ollama isn't
running.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt   # once
.\.venv\Scripts\python.exe -m pytest                # full suite (~13 s)
.\.venv\Scripts\python.exe -m pytest tests/unit     # fast unit-only (~1 s)
.\.venv\Scripts\python.exe -m pytest -m "not integration"
```
