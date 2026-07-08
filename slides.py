"""
Slide generation for the Live Slide Builder app.

Pieces
------
* Design        - loads designs/<name>/design.json + assets (background, fonts,
                  colors, bounding boxes, footer elements).
* render_slide  - turns a SlideLayout (title + body items) into a 1920x1080
                  PIL image, respecting the design's bounding boxes.
* SlideBuilder  - turns the accumulated speech of a part into a SlideLayout, using
                  Claude or a local Ollama model (offline) with a heuristic fallback.
* SlideWindow   - a resizable Tkinter window (main thread) that displays the
                  slide, scaled to fit while keeping the design's aspect ratio
                  (gaps filled with the design's background colour).
* SlideSystem   - a background worker that rebuilds the current part's slide as
                  speech arrives (coalesced), hands rendered images to the
                  window, saves the finished slide to PNG, and resets per part.

Text model used for the body items (also what the model is asked to emit):

    layout = {
        "title": "Concise slide title",
        "body": [
            {"kind": "header", "text": "A sub-header"},
            {"kind": "bullet", "level": 0, "text": "A point with **bold** words"},
            {"kind": "bullet", "level": 1, "text": "A sub-point"},
            ...
        ],
    }
"""

import os
import re
import json
import queue
import threading
import urllib.request

from PIL import Image, ImageDraw, ImageFont


# --------------------------------------------------------------------------- #
# Design
# --------------------------------------------------------------------------- #

class Design:
    """Loads a slide design folder (design.json + referenced assets)."""

    def __init__(self, design_dir):
        self.dir = design_dir
        with open(os.path.join(design_dir, "design.json"), encoding="utf-8") as f:
            spec = json.load(f)
        self.spec = spec

        self.size = tuple(spec["size"])
        # Fill colour for the slide window's letterbox gaps (RGB); black default.
        self.background_color = tuple(spec.get("background_color", (0, 0, 0)))
        self.colors = {k: tuple(v) for k, v in spec["colors"].items()}
        self.layout = {k: tuple(v) for k, v in spec["layout"].items()}
        self.elements = spec.get("elements", {})

        self.background = Image.open(
            os.path.join(design_dir, spec["background_image"])
        ).convert("RGB")
        if self.background.size != self.size:
            self.background = self.background.resize(self.size)

        # Font roles from the spec (title / body / header / footer).
        self._font_specs = spec["fonts"]
        self.fonts = {
            role: self._load_font(fs["font"], fs["size"])
            for role, fs in self._font_specs.items()
        }
        # A bold variant of the body font, for inline **bold** emphasis. We reuse
        # the title/header (bold) font file at the body size.
        bold_file = spec["fonts"]["header"]["font"]
        self.body_bold = self._load_font(bold_file, self._font_specs["body"]["size"])

    def _load_font(self, filename, size):
        return ImageFont.truetype(os.path.join(self.dir, filename), size)

    def color(self, name, default=(0, 0, 0)):
        return self.colors.get(name, default)


# --------------------------------------------------------------------------- #
# Text layout helpers (word wrapping, inline bold)
# --------------------------------------------------------------------------- #

def _tokenize_bold(text):
    """Split text into (word, is_bold, space_before) tokens, honouring
    **markdown** bold. `space_before` is False when a token should attach to the
    previous one with no gap - e.g. a comma right after a **bold** word - so
    punctuation never gets a stray leading space at a bold boundary."""
    tokens = []
    bold = False
    pending_space = False           # whether a space precedes the next word
    for chunk in re.split(r"(\*\*)", text):
        if chunk == "**":
            bold = not bold
            continue
        if not chunk:
            continue
        if chunk[0].isspace():
            pending_space = True
        words = chunk.split()
        for i, word in enumerate(words):
            tokens.append((word, bold, pending_space if i == 0 else True))
        if words:
            pending_space = chunk[-1].isspace()
    return tokens


def _wrap_tokens(tokens, font_regular, font_bold, max_width):
    """Greedy word-wrap. Returns a list of lines; each line is a list of
    (word, font, space_before) runs (space_before=False glues a token to the
    previous one, e.g. a comma right after a **bold** word)."""
    lines = []
    current = []
    current_w = 0
    space_w = font_regular.getlength(" ")
    for word, bold, space_before in tokens:
        font = font_bold if bold else font_regular
        word_w = font.getlength(word)
        gap = space_w if (current and space_before) else 0
        if current and current_w + gap + word_w > max_width:
            lines.append(current)
            current, current_w = [], 0
            gap = 0
        current.append((word, font, space_before))
        current_w += gap + word_w
    if current:
        lines.append(current)
    return lines or [[]]


def _draw_runs(draw, x, baseline, line, fill, space_w):
    """Draw a line of (word, font, space_before) runs on a shared baseline so that
    mixed regular and bold text line up vertically. (Top-anchoring would misalign
    them because the regular and bold fonts have different ascent metrics.) A run
    with space_before=False attaches to the previous word with no gap, so a comma
    after a **bold** word never gets a leading space."""
    cx = x
    for i, (word, font, space_before) in enumerate(line):
        if i and space_before:          # no leading space at the start of a line
            cx += space_w
        draw.text((cx, baseline), word, font=font, fill=fill, anchor="ls")
        cx += font.getlength(word)


def _runs_to_text(line):
    """Join a line of (word, font, space_before) runs back into a string,
    honouring the space_before flags (so glued punctuation stays attached)."""
    out = []
    for i, (word, _, space_before) in enumerate(line):
        if i and space_before:
            out.append(" ")
        out.append(word)
    return "".join(out)


def _wrap_plain(text, font, max_width):
    """Wrap plain (non-bold) text; returns list of strings."""
    lines = _wrap_tokens(_tokenize_bold(text), font, font, max_width)
    return [_runs_to_text(line) for line in lines]


# --------------------------------------------------------------------------- #
# Rendering layout constants
#
# Tunable spacing/indentation used when laying out a slide's text. Horizontal
# offsets are in pixels, measured from the relevant bounding box's left edge;
# the *_FACTOR values are multiples of a line height.
# --------------------------------------------------------------------------- #

# Line height as a multiple of the font's (ascent + descent).
LINE_HEIGHT_FACTOR = 1.18

# Bullets.
BULLET_GLYPH = "•"
BULLET_TEXT_GAP = 34          # px from a bullet glyph to the start of its text
SUBBULLET_INDENT = 44         # px extra indent for a level-1 (sub-)bullet

# Vertical spacing between blocks, as a fraction of the body line height.
BULLET_SPACING_FACTOR = 0.2   # gap added after each bullet
HEADER_SPACING_FACTOR = 0.4   # gap added above a sub-header (except the first item)

# How far a block may overflow its bounding box before being cut, in lines.
TITLE_OVERFLOW_LINES = 1

# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #

def render_slide(design, layout, page_number=1, date_str=""):
    """Render a SlideLayout onto a copy of the design background."""
    img = design.background.copy()
    draw = ImageDraw.Draw(img)

    primary = design.color("primary")
    accent = design.color("accent")

    # ---- title -----------------------------------------------------------
    tx0, ty0, tx1, ty1 = design.layout["title"]
    title_font = design.fonts["title"]
    title_lh = _line_height(title_font)
    y = ty0
    for line in _wrap_plain(layout.get("title", ""), title_font, tx1 - tx0):
        if y + title_lh > ty1 + title_lh * TITLE_OVERFLOW_LINES:
            break
        draw.text((tx0, y), line, font=title_font, fill=primary)
        y += title_lh

    # ---- body ------------------------------------------------------------
    bx0, by0, bx1, by1 = design.layout["body"]
    body_font = design.fonts["body"]
    body_bold = design.body_bold
    header_font = design.fonts["header"]
    body_lh = _line_height(body_font)
    header_lh = _line_height(header_font)
    space_w = body_font.getlength(" ")
    body_ascent = body_font.getmetrics()[0]   # baseline offset shared by all runs

    # indentation per bullet level: (bullet_x, text_x)
    indents = {
        0: (bx0, bx0 + BULLET_TEXT_GAP),
        1: (bx0 + SUBBULLET_INDENT, bx0 + SUBBULLET_INDENT + BULLET_TEXT_GAP),
    }

    y = by0
    for i, item in enumerate(layout.get("body", [])):
        kind = item.get("kind", "bullet")
        text = item.get("text", "").strip()
        if not text:
            continue

        if kind == "header":
            if i > 0:
                y += int(body_lh * HEADER_SPACING_FACTOR)   # spacing above a sub-header
            for line in _wrap_plain(text, header_font, bx1 - bx0):
                if y + header_lh > by1:
                    return _finish(img, draw, design, page_number, date_str)
                draw.text((bx0, y), line, font=header_font, fill=accent)
                y += header_lh
            continue

        # bullet
        level = 1 if item.get("level", 0) else 0
        bullet_x, text_x = indents[level]
        wrapped = _wrap_tokens(_tokenize_bold(text), body_font, body_bold, bx1 - text_x)
        # bullet glyph on the first line
        if y + body_lh > by1:
            break
        draw.text((bullet_x, y + body_ascent), BULLET_GLYPH, font=body_font, fill=primary,
                  anchor="ls")
        for line in wrapped:
            if y + body_lh > by1:
                break
            _draw_runs(draw, text_x, y + body_ascent, line, primary, space_w)
            y += body_lh
        y += int(body_lh * BULLET_SPACING_FACTOR)   # small gap between bullets

    return _finish(img, draw, design, page_number, date_str)


def _finish(img, draw, design, page_number, date_str):
    """Draw footer elements (date + page number)."""
    footer_color = design.color("primary")
    elements = design.elements
    if date_str and "date" in elements:
        el = elements["date"]
        font = design.fonts[el["font"]]
        draw.text(tuple(el["position"]), date_str, font=font, fill=footer_color, anchor="la")
    if page_number and "page" in elements:
        el = elements["page"]
        font = design.fonts[el["font"]]
        draw.text(tuple(el["position"]), str(page_number), font=font,
                  fill=footer_color, anchor="ra")
    return img


def _line_height(font, factor=LINE_HEIGHT_FACTOR):
    ascent, descent = font.getmetrics()
    return int((ascent + descent) * factor)


def blank_slide(design, date_str="", page_number=1):
    """A clean slide (background only) for the start of a new part, showing the
    given part/page number in the footer."""
    return render_slide(design, {"title": "", "body": []},
                        page_number=page_number, date_str=date_str)


# --------------------------------------------------------------------------- #
# Slide builder: speech text -> SlideLayout (Ollama, with heuristic fallback)
# --------------------------------------------------------------------------- #

OLLAMA_URL = "http://localhost:11434"
# Preferred Ollama model. If it is not pulled, the first available model is used.
#   Faithfulness/quality on CPU (bigger = more faithful but slower per slide):
#     qwen2.5:1.5b  fast,  ~5-10 s   (better than llama3.2:1b at following rules)
#     qwen2.5:3b    balanced, ~10-20 s   <- recommended
#     qwen2.5:7b    best,  ~30-50 s   (laggy for live, fine for the final slide)
OLLAMA_MODEL = "qwen2.5:3b"

# The Claude API model is configured ONLY in .env (CLAUDE_MODEL) - no concrete
# model is hardcoded here. Claude is used when both ANTHROPIC_API_KEY and
# CLAUDE_MODEL are set; e.g. CLAUDE_MODEL=claude-opus-4-8 (most capable),
# claude-sonnet-4-6 or claude-haiku-4-5 (cheaper). Model IDs are exact.

# The prompt is deliberately EXTRACTIVE: the model must reorganise the speaker's
# own words, never invent. This is the main lever against hallucinated / generic
# "presentation-speak" text.
_SLIDE_SYSTEM_PROMPT = (
    "You convert a transcript of someone speaking into slide notes. Your job is "
    "to ORGANISE the speaker's own words into a list of points, not to write new "
    "content.\n"
    "Respond with ONLY a JSON object of the form:\n"
    '{"title": "...", "body": [{"kind": "bullet"|"header", "level": 0, "text": "..."}]}\n'
    "Hard rules:\n"
    "1. Use ONLY facts, names, numbers and claims that are actually in the "
    "transcript. Never add, infer, guess or embellish.\n"
    "2. COVER EVERYTHING. Turn every distinct statement the speaker makes into "
    "its own bullet, in the order spoken. Never drop, skip, summarise away or "
    "merge separate statements together. The slide must keep ALL points from the "
    "transcript, including the earlier ones - later points are ADDED, they do "
    "not replace earlier points.\n"
    "3. Reuse the speaker's own wording; only drop filler words (\"okay\", \"so\", "
    "\"um\") and fix obvious grammar. Do NOT rephrase into formal language.\n"
    "4. One idea per bullet. If one sentence contains several ideas, split it "
    "into multiple bullets, using level 1 for a sub-point under the bullet above.\n"
    "5. title: a short, natural phrase naming the overall topic (not a list of "
    "keywords).\n"
    "6. You may wrap one or two genuinely stressed words in **double asterisks**; "
    "when in doubt use none. headers are optional and only group related bullets."
)

# One faithful example (few-shot) — anchors the extractive behaviour for small
# models: the output reuses the speaker's facts and wording, invents nothing.
_FEWSHOT_USER = (
    "so today i want to walk through the new onboarding flow. the old process "
    "was slow and needed a lot of manual steps. we automated the identity checks "
    "and cut signup time to about two minutes."
)
_FEWSHOT_ASSISTANT = json.dumps({
    "title": "New Onboarding Flow",
    "body": [
        {"kind": "bullet", "level": 0,
         "text": "Old process was **slow** and needed many manual steps"},
        {"kind": "bullet", "level": 0, "text": "Automated the identity checks"},
        {"kind": "bullet", "level": 0, "text": "Cut signup time to about **two minutes**"},
    ],
})


def build_system_prompt(language_name=None):
    """The slide system prompt, optionally pinned to an output language so the
    title and bullets come out in the speaker's language. This reinforces rule 3
    ("reuse the speaker's wording") and overrides the English few-shot example -
    important for smaller models."""
    if not language_name:
        return _SLIDE_SYSTEM_PROMPT
    return (_SLIDE_SYSTEM_PROMPT +
            f"\n7. Write the title and every bullet in {language_name} - the "
            "language the speaker uses - regardless of the language of these "
            "instructions or the example above.")


def _http_get_json(url, timeout=3):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _http_post_json(url, payload, timeout=120):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def normalize_layout(layout):
    """Coerce a model's JSON into a valid SlideLayout, or return None."""
    if not isinstance(layout, dict):
        return None
    title = str(layout.get("title", "")).strip()
    raw = layout.get("body")
    if not isinstance(raw, list):
        raw = layout.get("points") or layout.get("bullets") or []
    body = []
    for it in raw if isinstance(raw, list) else []:
        if isinstance(it, str):
            text = it.strip()
            if text:
                body.append({"kind": "bullet", "level": 0, "text": text})
        elif isinstance(it, dict):
            text = str(it.get("text") or it.get("content") or "").strip()
            if not text:
                continue
            kind = "header" if str(it.get("kind", "bullet")).lower() == "header" else "bullet"
            level = 1 if str(it.get("level", 0)) in ("1", "true", "True") else 0
            body.append({"kind": kind, "level": level, "text": text})
    if not title and not body:
        return None
    return {"title": title, "body": body}


class OllamaBuilder:
    """Builds slides with a local Ollama model. Offline once a model is pulled."""

    def __init__(self, model=OLLAMA_MODEL, url=OLLAMA_URL, timeout=120, system_prompt=None):
        self.url = url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.system_prompt = system_prompt or _SLIDE_SYSTEM_PROMPT
        self.available = False
        self.detail = ""
        self._detect()

    def _detect(self):
        try:
            tags = _http_get_json(self.url + "/api/tags", timeout=3)
        except Exception as exc:
            self.detail = f"not reachable at {self.url} ({exc})"
            return
        names = [m.get("name", "") for m in tags.get("models", [])]
        if not names:
            self.detail = "running but no models pulled (try: ollama pull qwen2.5:3b)"
            return
        if self.model in names:
            chosen = self.model
        else:                                   # same family, else first model
            fam = self.model.split(":")[0]
            chosen = next((n for n in names if n.split(":")[0] == fam), names[0])
        self.model = chosen
        self.available = True
        self.detail = f"model '{chosen}'"

    def build(self, text):
        if not self.available:
            return None
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": self.system_prompt},
                {"role": "user", "content": _FEWSHOT_USER},
                {"role": "assistant", "content": _FEWSHOT_ASSISTANT},
                {"role": "user", "content": text},
            ],
            "stream": False,
            "format": "json",
            # temperature 0 = deterministic, least "creative" (least hallucination);
            # num_ctx wide enough to hold a whole part so nothing gets truncated.
            "options": {"temperature": 0, "num_ctx": 4096},
        }
        try:
            resp = _http_post_json(self.url + "/api/chat", payload, timeout=self.timeout)
            content = resp.get("message", {}).get("content", "")
            return normalize_layout(json.loads(content))
        except Exception:
            return None


# JSON schema for the Claude structured-output call (guarantees valid layout).
_SLIDE_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "body": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": ["bullet", "header"]},
                    "level": {"type": "integer", "enum": [0, 1]},
                    "text": {"type": "string"},
                },
                "required": ["kind", "level", "text"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["title", "body"],
    "additionalProperties": False,
}


def _loads_json(raw):
    """Parse a JSON object out of a model response, tolerating ``` fences."""
    raw = (raw or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-zA-Z]*", "", raw).strip().rstrip("`").strip()
    start, end = raw.find("{"), raw.rfind("}")
    if start != -1 and end != -1:
        raw = raw[start:end + 1]
    return json.loads(raw)


class ClaudeBuilder:
    """Builds slides with the Claude API (online). Used when an Anthropic API
    key is provided; otherwise the app stays on the offline Ollama model."""

    def __init__(self, api_key, model=None, system_prompt=None):
        self.model = (model or "").strip()
        self.system_prompt = system_prompt or _SLIDE_SYSTEM_PROMPT
        self.available = False
        self.detail = ""
        self._client = None
        self._warned = False
        if not api_key:
            self.detail = "no API key"
            return
        if not self.model:
            self.detail = "no CLAUDE_MODEL set in .env"
            return
        try:
            import anthropic
        except Exception as exc:
            self.detail = f"anthropic SDK not importable ({exc}); pip install anthropic"
            return
        try:
            self._client = anthropic.Anthropic(api_key=api_key)
            self.available = True
            self.detail = f"model '{self.model}'"
        except Exception as exc:
            self.detail = f"init failed ({exc})"

    def _call(self, text, structured):
        kwargs = {
            "model": self.model,
            "max_tokens": 1024,
            "system": self.system_prompt,
            "messages": [
                {"role": "user", "content": _FEWSHOT_USER},
                {"role": "assistant", "content": _FEWSHOT_ASSISTANT},
                {"role": "user", "content": text},
            ],
        }
        if structured:
            kwargs["output_config"] = {
                "format": {"type": "json_schema", "schema": _SLIDE_SCHEMA}
            }
        resp = self._client.messages.create(**kwargs)
        return "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")

    def build(self, text):
        if not self.available:
            return None
        # Prefer structured outputs; fall back to plain JSON parsing if the SDK
        # version or model doesn't support output_config.
        last = None
        for structured in (True, False):
            try:
                layout = normalize_layout(_loads_json(self._call(text, structured)))
                if layout:
                    return layout
            except Exception as exc:
                last = exc
        if last is not None and not self._warned:
            self._warned = True
            print(f"\n[slides] Claude API call failed ({last}); using fallback. "
                  "Check ANTHROPIC_API_KEY / internet connection.")
        return None


_STOPWORDS = set("""a an the and or but so to of in on at for with from by as is are was were be been
being this that these those it its i you he she they we me my your our their his her them us do does
did have has had will would can could should may might must not no yes if then than there here what
which who whom whose when where why how about into over under again further once also just very our""".split())


def _keywords(text, n=4):
    freq = {}
    for w in re.findall(r"[A-Za-z][A-Za-z'-]+", text.lower()):
        if len(w) > 2 and w not in _STOPWORDS:
            freq[w] = freq.get(w, 0) + 1
    return sorted(freq, key=lambda w: (-freq[w], w))[:n]


def heuristic_layout(sentences):
    """Build a simple slide without any model (instant, offline fallback)."""
    sentences = [s.strip() for s in sentences if s.strip()]
    if not sentences:
        return {"title": "", "body": []}
    text = " ".join(sentences)

    kws = _keywords(text, 4)
    if len(kws) >= 2:
        title = " ".join(w.capitalize() for w in kws)
    else:
        title = " ".join(sentences[0].rstrip(".!?").split()[:8])

    body = []
    for s in sentences:
        clean = re.sub(r"\s+", " ", s).strip()
        if len(clean.split()) > 18:
            parts = [p.strip(" ,.;") for p in
                     re.split(r",| and | but | which | because | so ", clean)
                     if p.strip(" ,.;")]
            if len(parts) > 1:
                body.append({"kind": "bullet", "level": 0, "text": parts[0]})
                body.extend({"kind": "bullet", "level": 1, "text": p} for p in parts[1:])
                continue
        body.append({"kind": "bullet", "level": 0, "text": clean})
    return {"title": title, "body": body}


class SlideBuilder:
    """Builds slides from speech. The engine is chosen at startup:
    Claude API if an ANTHROPIC_API_KEY is provided, otherwise the local Ollama
    model - with a heuristic (no-AI) fallback in every case."""

    def __init__(self, api_key=None, claude_model=None,
                 ollama_model=OLLAMA_MODEL, ollama_url=OLLAMA_URL, use_ollama=True,
                 language=None):
        if api_key is None:
            api_key = os.environ.get("ANTHROPIC_API_KEY", "")
        api_key = api_key.strip()
        claude_model = claude_model or os.environ.get("CLAUDE_MODEL", "")
        system_prompt = build_system_prompt(language)

        self.claude = (ClaudeBuilder(api_key, claude_model, system_prompt=system_prompt)
                       if api_key else None)
        # Start Ollama only when Claude is not the active engine (no key, or the
        # key/SDK is unusable), keeping the "key => API, no key => offline" rule.
        self.ollama = None
        if (self.claude is None or not self.claude.available) and use_ollama:
            self.ollama = OllamaBuilder(ollama_model, ollama_url, system_prompt=system_prompt)

        if self.claude and self.claude.available:
            self.backend = f"Claude API ({self.claude.detail})"
        elif self.ollama and self.ollama.available:
            extra = f"; Claude {self.claude.detail}" if self.claude else ""
            self.backend = f"Ollama {self.ollama.detail}{extra}"
        else:
            bits = []
            if self.claude:
                bits.append(f"Claude {self.claude.detail}")
            if self.ollama:
                bits.append(f"Ollama {self.ollama.detail}")
            self.backend = "heuristic (no AI model)" + (f" - {'; '.join(bits)}" if bits else "")

    @property
    def uses_model(self):
        return bool((self.claude and self.claude.available)
                    or (self.ollama and self.ollama.available))

    def build(self, sentences):
        text = " ".join(s.strip() for s in sentences if s.strip()).strip()
        if not text:
            return {"title": "", "body": []}
        for engine in (self.claude, self.ollama):
            if engine and engine.available:
                layout = engine.build(text)
                if layout:
                    return layout
        return heuristic_layout(sentences)


# --------------------------------------------------------------------------- #
# Slide window (Tkinter, main thread only)
# --------------------------------------------------------------------------- #

# Resampling filter for scaling the slide to the window. Pillow >= 9.1 moved the
# enum to Image.Resampling; fall back to the old top-level constant on older ones.
_RESAMPLE = getattr(Image, "Resampling", Image).LANCZOS


def _rgb_to_hex(rgb):
    """(r, g, b) -> Tk '#rrggbb' colour string."""
    r, g, b = rgb
    return f"#{int(r):02x}{int(g):02x}{int(b):02x}"


def _fit_contain(src_size, container_size):
    """Largest (width, height) with src_size's aspect ratio that fits inside
    container_size. Used to letterbox/pillarbox the slide so a resized window
    keeps the design's aspect ratio (the leftover gaps are filled with the
    design's background colour). Returns (0, 0) if either size is degenerate."""
    sw, sh = src_size
    cw, ch = container_size
    if min(sw, sh, cw, ch) <= 0:
        return (0, 0)
    scale = min(cw / sw, ch / sh)
    return (max(1, int(sw * scale)), max(1, int(sh * scale)))


class SlideWindow:
    """Displays the current slide, scaled to fit the window while preserving the
    design's aspect ratio; any leftover area is filled with the design's
    background colour. The window is resizable, can be maximized, and toggles
    fullscreen with F5 - the slide grows/shrinks to match."""

    def __init__(self, design, max_w=1280, max_h=720, title="Live Slide"):
        import tkinter as tk
        from PIL import ImageTk
        self._tk = tk
        self._imagetk = ImageTk

        self.design_size = tuple(design.size)          # source of the aspect ratio
        w, h = self.design_size
        scale = min(max_w / w, max_h / h, 1.0)
        self.size = (int(w * scale), int(h * scale))   # initial window size

        self._bg = _rgb_to_hex(design.background_color)   # letterbox fill colour

        self.root = tk.Tk()
        self.root.title(title)
        self.root.configure(bg=self._bg)
        self.root.geometry(f"{self.size[0]}x{self.size[1]}")
        self.root.minsize(320, max(1, int(320 * h / w)))
        # A label filling the window; the image is centred inside it, so the
        # design's background colour shows through wherever the window's aspect
        # ratio differs from the design's (letterbox / pillarbox).
        self.label = tk.Label(self.root, bg=self._bg, bd=0)
        self.label.pack(fill="both", expand=True)
        self._photo = None
        self._image = None            # last slide shown (design-sized PIL image)
        self._display_size = None     # size the slide is currently scaled to
        self._closed = False
        self._fullscreen = False
        self._keys = queue.Queue()
        self.root.bind("<space>", lambda e: self._keys.put("space"))
        self.root.bind("<Escape>", lambda e: self._keys.put("esc"))
        self.root.bind("<Return>", lambda e: self._keys.put("enter"))
        self.root.bind("<F5>", self._toggle_fullscreen)
        self.root.bind("<Configure>", self._on_configure)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def show(self, pil_image):
        if self._closed:
            return
        self._image = pil_image
        self._render(force=True)

    def _container_size(self):
        """Current drawable size, falling back to the initial size before the
        window has been realised (winfo_* returns 1 until first drawn)."""
        cw, ch = self.label.winfo_width(), self.label.winfo_height()
        return self.size if cw <= 1 or ch <= 1 else (cw, ch)

    def _render(self, force=False, container=None):
        """Scale the current slide to fit `container` (or the live window size)
        while preserving the design's aspect ratio, and show it. Skips work when
        the fit size is unchanged, unless force=True."""
        if self._closed or self._image is None:
            return
        if container is None:
            container = self._container_size()
        target = _fit_contain(self.design_size, container)
        if target == (0, 0) or (not force and target == self._display_size):
            return
        self._display_size = target
        self._photo = self._imagetk.PhotoImage(self._image.resize(target, _RESAMPLE))
        self.label.configure(image=self._photo)

    def _on_configure(self, event):
        # The event carries the window's new size directly, which - unlike
        # winfo_* queried during the same event - is already up to date, so the
        # slide re-scales without a one-frame lag. Ignore child-widget events.
        if event.widget is self.root:
            self._render(container=(event.width, event.height))

    def _toggle_fullscreen(self, *_):
        """F5: toggle fullscreen. The resulting resize fires <Configure>, so the
        slide re-scales and stays aspect-correct with the design background
        filling any gaps. (ESC is reserved for stopping, so F5 also exits.)"""
        if self._closed:
            return
        self._fullscreen = not self._fullscreen
        self.root.attributes("-fullscreen", self._fullscreen)

    def pump(self):
        if self._closed:
            return
        try:
            self.root.update_idletasks()
            self.root.update()
        except self._tk.TclError:
            self._closed = True

    def pop_key(self):
        try:
            return self._keys.get_nowait()
        except queue.Empty:
            return None

    def _on_close(self):
        self._closed = True
        try:
            self.root.destroy()
        except Exception:
            pass

    @property
    def closed(self):
        return self._closed

    def mainloop(self):
        if not self._closed:
            try:
                self.root.mainloop()
            except Exception:
                pass

    def close(self):
        self._on_close()


# --------------------------------------------------------------------------- #
# Slide system: background build/render worker + per-part save/reset
# --------------------------------------------------------------------------- #

class SlideSystem:
    """Rebuilds the current part's slide as speech arrives (coalesced), hands
    rendered images to the window queue, and saves finished slides to PNG."""

    def __init__(self, design, builder, date_str):
        self.design = design
        self.builder = builder
        self.date_str = date_str
        self._gui_q = queue.Queue()
        self._event_q = queue.Queue()
        self._lock = threading.Lock()
        self._text = []
        self._page = 1
        self._version = 0
        self._last_built = 0
        blank = blank_slide(design, date_str, self._page)
        self._current = blank
        self._gui_q.put(blank)
        self._worker = threading.Thread(target=self._run, daemon=True)
        self._worker.start()

    # ---- producer API (called from the segmentation-worker thread) ----
    def update(self, sentences, page):
        with self._lock:
            self._text = list(sentences)
            self._page = page
            self._version += 1

    def finalize(self, png_path, page):
        self._event_q.put(("finalize", png_path, page))

    def reset(self, page):
        """Show a clean slide for a new part, numbered `page`."""
        self._event_q.put(("reset", page))

    def stop(self):
        self._event_q.put(("stop",))
        self._worker.join(timeout=180)

    # ---- consumer API (called from the main thread) ----
    def drain_image(self):
        """Return the most recent rendered image, or None if nothing new."""
        img = None
        try:
            while True:
                img = self._gui_q.get_nowait()
        except queue.Empty:
            pass
        return img

    def current_image(self):
        """The most recently rendered slide image."""
        return self._current

    # ---- worker ----
    def _render(self, text, page):
        if not text:
            return blank_slide(self.design, self.date_str, page)
        layout = self.builder.build(text)
        return render_slide(self.design, layout, page_number=page, date_str=self.date_str)

    def _run(self):
        while True:
            try:
                ev = self._event_q.get(timeout=0.05)
            except queue.Empty:
                ev = None

            if ev is not None:
                if ev[0] == "stop":
                    break
                if ev[0] == "reset":
                    page = ev[1]
                    with self._lock:
                        self._text = []
                        self._page = page
                        self._version += 1
                        self._last_built = self._version
                    self._current = blank_slide(self.design, self.date_str, page)
                    self._gui_q.put(self._current)
                    continue
                if ev[0] == "finalize":
                    _, png_path, page = ev
                    with self._lock:
                        text = list(self._text)
                        self._last_built = self._version
                    img = self._render(text, page)
                    self._current = img
                    self._gui_q.put(img)
                    try:
                        img.save(png_path)
                    except Exception as exc:
                        print(f"\n[slides] could not save {png_path}: {exc}")
                    continue

            with self._lock:
                ver = self._version
                text = list(self._text)
                page = self._page
            if ver != self._last_built:
                self._last_built = ver
                img = self._render(text, page)
                self._current = img
                self._gui_q.put(img)


# --------------------------------------------------------------------------- #
# Self-test: render a sample slide
# --------------------------------------------------------------------------- #

if __name__ == "__main__":
    import sys

    design = Design(os.path.join("designs", "example"))
    sample = {
        "title": "Quarterly Engineering Update and Roadmap",
        "body": [
            {"kind": "header", "text": "Highlights"},
            {"kind": "bullet", "level": 0,
             "text": "We **shipped** the new authentication service to production."},
            {"kind": "bullet", "level": 1,
             "text": "Latency dropped by **40 percent** after the rollout."},
            {"kind": "bullet", "level": 0,
             "text": "Customer onboarding is now fully automated end to end."},
            {"kind": "header", "text": "Next Steps"},
            {"kind": "bullet", "level": 0,
             "text": "Finalize the **data migration** plan for the legacy system."},
            {"kind": "bullet", "level": 0,
             "text": "Begin **load testing** ahead of the public launch in March."},
        ],
    }
    out = sys.argv[1] if len(sys.argv) > 1 else "sample_slide.png"
    render_slide(design, sample, page_number=3, date_str="29 June 2026").save(out)
    print("wrote", out)
