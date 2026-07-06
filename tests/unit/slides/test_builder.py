"""slides: heuristic builder, prompt building, and the Claude/Ollama/heuristic
routing in SlideBuilder. External calls are mocked - the suite makes no network
request and never a real Claude call."""

import json

import slides


# --- prompt ---------------------------------------------------------------- #

def test_build_system_prompt():
    assert slides.build_system_prompt() == slides._SLIDE_SYSTEM_PROMPT
    assert slides.build_system_prompt(None) == slides._SLIDE_SYSTEM_PROMPT
    german = slides.build_system_prompt("German")
    assert german.startswith(slides._SLIDE_SYSTEM_PROMPT)
    assert "in German" in german


# --- heuristic layout ------------------------------------------------------ #

def test_heuristic_layout_one_bullet_per_sentence():
    layout = slides.heuristic_layout(["sales grew ten percent.", "we hired engineers."])
    assert layout["title"]
    assert len(layout["body"]) == 2
    assert all(b["kind"] == "bullet" and b["level"] == 0 for b in layout["body"])


def test_heuristic_layout_splits_long_sentence():
    long = ("we automated the identity verification and reduced signup time and "
            "cut costs and improved reliability and satisfied many customers today.")
    layout = slides.heuristic_layout([long])
    assert len(layout["body"]) >= 2
    assert any(b["level"] == 1 for b in layout["body"])


def test_heuristic_layout_empty():
    assert slides.heuristic_layout([]) == {"title": "", "body": []}


# --- OllamaBuilder (mocked HTTP) ------------------------------------------- #

def test_ollama_builder_detect_and_build(monkeypatch):
    monkeypatch.setattr(slides, "_http_get_json",
                        lambda url, timeout=3: {"models": [{"name": "qwen2.5:3b"}]})
    builder = slides.OllamaBuilder()
    assert builder.available
    assert builder.model == "qwen2.5:3b"

    canned = json.dumps({"title": "T", "body": [{"kind": "bullet", "level": 0, "text": "x"}]})
    monkeypatch.setattr(slides, "_http_post_json",
                        lambda url, payload, timeout=120: {"message": {"content": canned}})
    layout = builder.build("some transcript text")
    assert layout["title"] == "T"
    assert layout["body"][0]["text"] == "x"


def test_ollama_builder_no_models(monkeypatch):
    monkeypatch.setattr(slides, "_http_get_json", lambda url, timeout=3: {"models": []})
    builder = slides.OllamaBuilder()
    assert not builder.available
    assert builder.build("x") is None


def test_ollama_builder_unreachable(monkeypatch):
    def boom(url, timeout=3):
        raise OSError("connection refused")
    monkeypatch.setattr(slides, "_http_get_json", boom)
    builder = slides.OllamaBuilder()
    assert not builder.available
    assert "not reachable" in builder.detail


# --- ClaudeBuilder (no network) -------------------------------------------- #

def test_claude_builder_no_key():
    builder = slides.ClaudeBuilder("")
    assert not builder.available
    assert builder.detail == "no API key"


def test_claude_builder_no_model():
    builder = slides.ClaudeBuilder("sk-ant-fake")   # key but no model -> unavailable
    assert not builder.available
    assert builder.detail == "no CLAUDE_MODEL set in .env"


def test_claude_builder_build_parses(monkeypatch):
    builder = slides.ClaudeBuilder("sk-ant-fake", "claude-opus-4-8")  # installed -> avail
    assert builder.available
    canned = json.dumps({"title": "T", "body": [{"kind": "bullet", "level": 0, "text": "x"}]})
    monkeypatch.setattr(builder, "_call", lambda text, structured: canned)
    layout = builder.build("text")
    assert layout["title"] == "T"


def test_claude_builder_error_returns_none(monkeypatch):
    builder = slides.ClaudeBuilder("sk-ant-fake", "claude-opus-4-8")

    def boom(text, structured):
        raise RuntimeError("boom")
    monkeypatch.setattr(builder, "_call", boom)
    assert builder.build("text") is None


# --- SlideBuilder routing -------------------------------------------------- #

def test_routing_heuristic_when_no_engine():
    builder = slides.SlideBuilder(api_key="", use_ollama=False)
    assert builder.claude is None and builder.ollama is None
    assert not builder.uses_model
    assert "heuristic" in builder.backend
    assert builder.build(["one sentence here.", "two sentence here."])["body"]


def test_routing_key_selects_claude():
    # CLAUDE_MODEL comes from the environment (conftest pins it, like .env does).
    builder = slides.SlideBuilder(api_key="sk-ant-fake", use_ollama=True)
    assert builder.claude is not None and builder.claude.available
    assert builder.claude.model == "claude-opus-4-8"
    assert builder.ollama is None            # ollama not started when claude is active
    assert builder.uses_model and "Claude" in builder.backend


def test_routing_key_without_model_falls_back(monkeypatch):
    # A key but no CLAUDE_MODEL anywhere: Claude can't run, so we fall back.
    monkeypatch.delenv("CLAUDE_MODEL", raising=False)
    builder = slides.SlideBuilder(api_key="sk-ant-fake", use_ollama=False)
    assert builder.claude is not None and not builder.claude.available
    assert not builder.uses_model
    assert "heuristic" in builder.backend


def test_routing_no_key_uses_ollama(monkeypatch):
    monkeypatch.setattr(slides, "_http_get_json",
                        lambda url, timeout=3: {"models": [{"name": "qwen2.5:3b"}]})
    builder = slides.SlideBuilder(api_key="", use_ollama=True)
    assert builder.claude is None
    assert builder.ollama is not None and builder.ollama.available
    assert "Ollama" in builder.backend


def test_routing_language_directive_reaches_active_prompt():
    builder = slides.SlideBuilder(api_key="sk-ant-fake", use_ollama=False, language="German")
    assert "in German" in builder.claude.system_prompt
