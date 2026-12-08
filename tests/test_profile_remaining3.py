"""Unit tests for Indiana Jones and the Great Circle, 007 First Light, and Crimson Desert profiles."""

import json

from config_manager import registry_io
from config_manager.settings_parser import extract_key_settings, setting_options_for_game
from config_manager.settings_writer import write_settings
from tests.test_profile_registry_games import FakeWinreg


def test_indiana_jones_read_and_write_round_trip(tmp_path):
    game = "Indiana Jones and The Great Circle"
    content = '// Local settings\nconfigVersion 1\nr_mode "181"\n'
    path = tmp_path / "TheGreatCircleConfig.local"
    path.write_text(content, encoding="utf-8")

    def _files():
        return [{"found": True, "content": path.read_text(encoding="utf-8"), "expanded_path": str(path)}]

    initial = extract_key_settings(game, _files())
    assert initial["resolution"] == "1920x1080"
    assert initial["screen_mode"] == "Borderless Windowed"
    assert initial["upscaling"] == "TAA"

    res = write_settings(
        game,
        _files(),
        {
            "resolution": "2560x1440",
            "screen_mode": "Windowed",
            "vsync": "On",
            "frame_limit": "120 FPS",
            "dynamic_resolution": "On",
            "upscaling": "XeSS",
            "upscaling_mode": "Quality",
            "frame_generation": "FSR Frame Gen",
        },
    )
    assert res[0]["status"] == "ok"
    parsed = extract_key_settings(game, _files())
    assert parsed["resolution"] == "2560x1440"
    assert parsed["screen_mode"] == "Windowed"
    assert parsed["vsync"] == "On"
    assert parsed["frame_limit"] == "120 FPS"
    assert parsed["dynamic_resolution"] == "On"
    assert parsed["upscaling"] == "XeSS"
    assert parsed["upscaling_mode"] == "Quality"
    assert parsed["frame_generation"] == "FSR Frame Gen"


def test_007_first_light_registry_read_and_write(monkeypatch):
    game = "007 First Light"
    reg_key = "HKCU\\Software\\IO Interactive\\007 First Light"
    fake = FakeWinreg({
        reg_key: {
            "ResolutionWidth": (1920, 4),
            "ResolutionHeight": (1080, 4),
            "WindowWidth": (1920, 4),
            "WindowHeight": (1080, 4),
            "Fullscreen": (1, 4),
            "ExclusiveFullscreen": (0, 4),
            "VSync": (0, 4),
            "VSyncInterval": (1, 4),
            "SuperSampling": (100, 4),
            "SSAAMethod": (0, 4),
            "DLSSQuality": (0, 4),
            "FSRResolution": (1, 4),
            "DLSSFrameGen": (0, 4),
            "FSRFrameGen": (0, 4),
            "QualityProfile": (2, 4),
        }
    })
    monkeypatch.setattr(registry_io, "default_backend", lambda: fake)

    def _files():
        entry = registry_io.read_key_as_json("HKEY_CURRENT_USER\\Software\\IO Interactive\\007 First Light", fake)
        return [entry]

    initial = extract_key_settings(game, _files())
    assert initial["resolution"] == "1920x1080"
    assert initial["screen_mode"] == "Borderless Fullscreen"
    assert initial["vsync"] == "Off"
    assert initial["frame_limit"] == "Unlimited"
    assert initial["upscaling"] == "Off"
    assert initial["frame_generation"] == "Off"
    assert initial["quick_preset"] == "Medium"

    res = write_settings(
        game,
        _files(),
        {
            "resolution": "2560x1440",
            "screen_mode": "Windowed",
            "vsync": "On",
            "frame_limit": "Half Refresh Rate",
            "upscaling": "FSR",
            "upscaling_mode": "Balanced",
            "frame_generation": "FSR Frame Gen",
            "quick_preset": "High",
        },
    )
    assert res[0]["status"] == "ok"
    after = extract_key_settings(game, _files())
    assert after["resolution"] == "2560x1440"
    assert after["screen_mode"] == "Windowed"
    assert after["vsync"] == "On"
    assert after["frame_limit"] == "Half Refresh Rate"
    assert after["upscaling"] == "FSR"
    assert after["upscaling_mode"] == "Balanced"
    assert after["frame_generation"] == "FSR Frame Gen"
    assert after["quick_preset"] == "High"


def test_crimson_desert_xml_read_and_write_round_trip(tmp_path):
    game = "Crimson Desert"
    content = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<EngineOptions>\n"
        '  <option id="ResolutionWidth" value="1920" />\n'
        '  <option id="ResolutionHeight" value="1080" />\n'
        '  <option id="ScreenMode" value="Borderless Windowed" />\n'
        '  <option id="VSync" value="0" />\n'
        '  <option id="Upscaling" value="XeSS" />\n'
        '  <option id="UpscalingMode" value="Quality" />\n'
        '  <option id="FrameGeneration" value="0" />\n'
        '  <option id="QuickPreset" value="High" />\n'
        "</EngineOptions>\n"
    )
    path = tmp_path / "user_engine_option_save.xml"
    path.write_text(content, encoding="utf-8")

    def _files():
        return [{"found": True, "content": path.read_text(encoding="utf-8"), "expanded_path": str(path)}]

    initial = extract_key_settings(game, _files())
    assert initial["resolution"] == "1920x1080"
    assert initial["screen_mode"] == "Borderless Windowed"
    assert initial["vsync"] == "Off"
    assert initial["upscaling"] == "XeSS"
    assert initial["upscaling_mode"] == "Quality"
    assert initial["frame_generation"] == "Off"
    assert initial["quick_preset"] == "High"

    res = write_settings(
        game,
        _files(),
        {
            "resolution": "3840x2160",
            "screen_mode": "Fullscreen",
            "vsync": "On",
            "upscaling": "FSR",
            "upscaling_mode": "Balanced",
            "frame_generation": "On",
            "quick_preset": "Ultra",
        },
    )
    assert res[0]["status"] == "ok"
    after = extract_key_settings(game, _files())
    assert after["resolution"] == "3840x2160"
    assert after["screen_mode"] == "Fullscreen"
    assert after["vsync"] == "On"
    assert after["upscaling"] == "FSR"
    assert after["upscaling_mode"] == "Balanced"
    assert after["frame_generation"] == "On"
    assert after["quick_preset"] == "Ultra"
