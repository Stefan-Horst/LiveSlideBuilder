"""`_poll_key`: maps console / slide-window keys to 'esc' | 'enter' | 'space'."""

import live_slide_builder as lt


class _FakeWin:
    def __init__(self, keys):
        self._keys = list(keys)

    def pop_key(self):
        return self._keys.pop(0) if self._keys else None


def _no_console(monkeypatch):
    monkeypatch.setattr(lt.msvcrt, "kbhit", lambda: False)


def test_single_keys(monkeypatch):
    _no_console(monkeypatch)
    assert lt._poll_key(_FakeWin(["enter"])) == "enter"
    assert lt._poll_key(_FakeWin(["space"])) == "space"
    assert lt._poll_key(_FakeWin(["esc"])) == "esc"


def test_priority_is_esc_then_enter_then_space(monkeypatch):
    _no_console(monkeypatch)
    assert lt._poll_key(_FakeWin(["esc", "enter", "space"])) == "esc"
    assert lt._poll_key(_FakeWin(["enter", "space"])) == "enter"


def test_no_keys_returns_none(monkeypatch):
    _no_console(monkeypatch)
    assert lt._poll_key(_FakeWin([])) is None
    assert lt._poll_key(None) is None
