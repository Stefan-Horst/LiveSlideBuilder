"""Shared pytest configuration for the Live Slide Builder test suite.

The app module (`live_slide_builder`) calls `load_dotenv()` at import time. To
keep the suite hermetic and independent of the developer's local `.env`, we fix
the environment here - *before* any test imports the app - and because
`load_dotenv(override=False)` never overrides an already-set variable, these win.
In particular ANTHROPIC_API_KEY is blanked so the suite can never make a real
(paid) Claude call by accident; CLAUDE_MODEL is pinned so the Claude-routing
tests are deterministic (the model lives only in .env at runtime).
"""

import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

os.environ["LANGUAGE"] = "en"
os.environ["VOSK_QUALITY"] = "performance"
os.environ["DESIGN"] = "example"
os.environ["CLAUDE_MODEL"] = "claude-opus-4-8"
os.environ["MICROPHONE"] = ""
os.environ["CUE_PHRASES_EN"] = "go to the next slide"
os.environ["CUE_PHRASES_DE"] = "spring zur nächsten folie"
os.environ["ANTHROPIC_API_KEY"] = ""

import pytest


@pytest.fixture(scope="session")
def project_root():
    return _ROOT


@pytest.fixture(scope="session")
def design_dir(project_root):
    return os.path.join(project_root, "designs", "example")
