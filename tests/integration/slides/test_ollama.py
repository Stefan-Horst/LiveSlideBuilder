"""slides: OllamaBuilder against a *real* Ollama server. Skipped when it isn't
reachable at localhost:11434, so the suite stays green offline."""

import pytest

import slides


def _ollama_reachable():
    try:
        slides._http_get_json(slides.OLLAMA_URL + "/api/tags", timeout=2)
        return True
    except Exception:
        return False


pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not _ollama_reachable(),
                       reason="Ollama not reachable at localhost:11434"),
]


def test_ollama_real_build():
    builder = slides.OllamaBuilder()
    if not builder.available:
        pytest.skip("Ollama is running but has no models pulled")
    layout = builder.build(
        "today we shipped the new search feature and cut latency in half.")
    assert layout is not None
    assert isinstance(layout.get("title"), str)
    assert layout.get("body")
