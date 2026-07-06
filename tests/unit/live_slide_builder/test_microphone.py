"""`select_microphone`: external-preferred selection with a fake sounddevice."""

import types

import live_slide_builder as lt


class _FakeSd:
    def __init__(self, devices, default_index=-1):
        self._devices = devices
        self.default = types.SimpleNamespace(device=(default_index, -1))

    def query_devices(self, index=None):
        return self._devices if index is None else self._devices[index]


def test_prefers_external_over_builtin():
    sd = _FakeSd([
        {"name": "Realtek Microphone Array", "max_input_channels": 2},
        {"name": "USB Headset Mic", "max_input_channels": 1},
    ], default_index=0)
    idx, name = lt.select_microphone(sd)
    assert idx == 1 and "USB" in name


def test_falls_back_to_system_default_when_no_external():
    sd = _FakeSd([
        {"name": "Realtek Internal Mic", "max_input_channels": 2},
        {"name": "Intel Smart Sound", "max_input_channels": 2},
    ], default_index=1)
    idx, _name = lt.select_microphone(sd)
    assert idx == 1


def test_first_input_when_no_valid_default():
    sd = _FakeSd([
        {"name": "Some Internal Device", "max_input_channels": 1},
    ], default_index=-1)
    idx, _name = lt.select_microphone(sd)
    assert idx == 0


def test_no_input_devices_returns_none():
    sd = _FakeSd([{"name": "Speakers", "max_input_channels": 0}])
    assert lt.select_microphone(sd) == (None, None)
