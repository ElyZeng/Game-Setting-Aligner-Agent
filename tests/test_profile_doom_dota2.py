"""Unit tests for DOOM: The Dark Ages and Dota 2 (+ CS2 convars sidecar) profiles."""

from config_manager.settings_parser import (
    extract_key_settings,
    setting_options_for_game,
    _parse_doom_dark_ages,
    _parse_dota2,
)
from config_manager.settings_writer import write_settings


DOOM_GAME = "DOOM: The Dark Ages"
DOTA_GAME = "Dota 2"


def test_doom_dark_ages_minimal_local_config_defaults():
    content = '// This file is for local settings only and will not be cloud synchronized\nconfigVersion 19\nr_mode "181"\n'
    files = [{"found": True, "content": content, "expanded_path": "DOOMTheDarkAgesConfig.local"}]
    via_profile = extract_key_settings(DOOM_GAME, files)
    via_legacy = _parse_doom_dark_ages(content)

    assert via_profile == via_legacy
    assert via_profile["resolution"] == "1920x1080"
    assert via_profile["screen_mode"] == "Borderless Windowed"
    assert via_profile["vsync"] == "Off"
    assert via_profile["frame_limit"] == "Unlimited"
    assert via_profile["dynamic_resolution"] == "Off"
    assert via_profile["upscaling"] == "TAA"
    assert via_profile["upscaling_mode"] == "N/A"
    assert via_profile["frame_generation"] == "Off"
    assert via_profile["quick_preset"] == "N/A"


def test_doom_dark_ages_write_round_trips_all_options(tmp_path):
    content = '// This file is for local settings only and will not be cloud synchronized\nconfigVersion 19\nr_mode "181"\n'
    path = tmp_path / "DOOMTheDarkAgesConfig.local"
    path.write_text(content, encoding="utf-8")

    for method in setting_options_for_game(DOOM_GAME, "upscaling")[1:]:
        modes = setting_options_for_game(DOOM_GAME, "upscaling_mode", upscaling_method=method)[1:] or ["N/A"]
        for mode in modes:
            payload = {"upscaling": method}
            if mode != "N/A":
                payload["upscaling_mode"] = mode
            res = write_settings(DOOM_GAME, [{"found": True, "content": path.read_text(encoding="utf-8"), "expanded_path": str(path)}], payload)
            assert res[0]["status"] == "ok"
            parsed = extract_key_settings(DOOM_GAME, [{"found": True, "content": path.read_text(encoding="utf-8"), "expanded_path": str(path)}])
            assert parsed["upscaling"] == method
            assert parsed["upscaling_mode"] == mode

    res = write_settings(
        DOOM_GAME,
        [{"found": True, "content": path.read_text(encoding="utf-8"), "expanded_path": str(path)}],
        {
            "resolution": "2560x1440",
            "screen_mode": "Windowed",
            "vsync": "Triple Buffered",
            "frame_limit": "120 FPS",
            "dynamic_resolution": "On",
            "frame_generation": "FSR Frame Gen",
        },
    )
    assert res[0]["status"] == "ok"
    parsed = extract_key_settings(DOOM_GAME, [{"found": True, "content": path.read_text(encoding="utf-8"), "expanded_path": str(path)}])
    assert parsed["resolution"] == "2560x1440"
    assert parsed["screen_mode"] == "Windowed"
    assert parsed["vsync"] == "Triple Buffered"
    assert parsed["frame_limit"] == "120 FPS"
    assert parsed["dynamic_resolution"] == "On"
    assert parsed["frame_generation"] == "FSR Frame Gen"


def test_dota2_read_and_write_with_convars_sidecar(tmp_path):
    video_txt = (
        '"video.cfg"\n{\n'
        '\t"setting.defaultres"\t\t"1920"\n'
        '\t"setting.defaultresheight"\t\t"1080"\n'
        '\t"setting.fullscreen"\t\t"0"\n'
        '\t"setting.nowindowborder"\t\t"1"\n'
        '\t"setting.mat_vsync"\t\t"0"\n'
        '}\n'
    )
    convars_txt = '"config"\n{\n\t"convars"\n\t{\n\t\t"fps_max"\t\t"120"\n\t}\n}\n'
    vid_path = tmp_path / "video.txt"
    conv_path = tmp_path / "machine_convars.vcfg"
    vid_path.write_text(video_txt, encoding="utf-8")
    conv_path.write_text(convars_txt, encoding="utf-8")

    def _files():
        return [
            {"found": True, "content": vid_path.read_text(encoding="utf-8"), "expanded_path": str(vid_path)},
            {"found": True, "content": conv_path.read_text(encoding="utf-8"), "expanded_path": str(conv_path)},
        ]

    via_profile = extract_key_settings(DOTA_GAME, _files())
    via_legacy = _parse_dota2(_files())
    assert via_profile == via_legacy
    assert via_profile["resolution"] == "1920x1080"
    assert via_profile["screen_mode"] == "Borderless Windowed"
    assert via_profile["vsync"] == "Off"
    assert via_profile["frame_limit"] == "120 FPS"

    results = write_settings(
        DOTA_GAME,
        _files(),
        {"resolution": "1600x900", "screen_mode": "Windowed", "vsync": "On", "frame_limit": "60 FPS"},
    )
    assert len(results) == 2
    assert all(r["status"] == "ok" for r in results)

    parsed_after = extract_key_settings(DOTA_GAME, _files())
    assert parsed_after["resolution"] == "1600x900"
    assert parsed_after["screen_mode"] == "Windowed"
    assert parsed_after["vsync"] == "On"
    assert parsed_after["frame_limit"] == "60 FPS"
