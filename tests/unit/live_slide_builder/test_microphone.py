"""`select_microphone`: preferred-by-name and external-preferred selection,
tested against a fake sounddevice."""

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


# --- MICROPHONE preferred-by-name ------------------------------------------ #

def test_named_microphone_partial_case_insensitive():
    sd = _FakeSd([
        {"name": "Realtek Microphone Array", "max_input_channels": 2},
        {"name": "USB Headset Mic", "max_input_channels": 1},
        {"name": "Blue Yeti X", "max_input_channels": 1},
    ], default_index=0)
    # 'yeti' matches "Blue Yeti X" even though it is not an "external" keyword.
    idx, name = lt.select_microphone(sd, preferred_name="yeti")
    assert idx == 2 and name == "Blue Yeti X"


def test_named_microphone_first_match_wins():
    sd = _FakeSd([
        {"name": "Realtek Mic", "max_input_channels": 2},
        {"name": "USB Mic (Front)", "max_input_channels": 1},
        {"name": "USB Mic (Rear)", "max_input_channels": 1},
    ], default_index=0)
    idx, name = lt.select_microphone(sd, preferred_name="USB Mic")
    assert idx == 1 and name == "USB Mic (Front)"


def test_named_microphone_not_found_falls_back_to_heuristic():
    sd = _FakeSd([
        {"name": "Realtek Microphone Array", "max_input_channels": 2},
        {"name": "USB Headset Mic", "max_input_channels": 1},
    ], default_index=0)
    idx, name = lt.select_microphone(sd, preferred_name="nonexistent device")
    assert idx == 1 and "USB" in name       # fell back to the external preference


def test_empty_preferred_name_uses_heuristic():
    sd = _FakeSd([
        {"name": "Realtek Microphone Array", "max_input_channels": 2},
        {"name": "USB Headset Mic", "max_input_channels": 1},
    ], default_index=0)
    idx, _name = lt.select_microphone(sd, preferred_name="")
    assert idx == 1                          # empty name ignored, heuristic used
