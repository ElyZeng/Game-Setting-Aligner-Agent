"""Unit tests for the Hogwarts Legacy profile, parser, and writer."""

from config_manager.settings_parser import (
    extract_key_settings,
    setting_options_for_game,
    _parse_hogwarts_legacy,
)
from config_manager.settings_writer import write_settings

GAME = "Hogwarts Legacy"


def _config(
    width="1920",
    height="1080",
    fullscreen="2",
    vsync="False",
    frame_limit="360.000000",
    uncapped="False",
    upscale_mode="Intel_XeSS_Performance",
    frame_gen="True",
    gcp="-1",
    quality="3",
):
    return (
        "[/Script/Phoenix.PhoenixGameSettings]\n"
        f"FrameRateLimit={frame_limit}\n"
        f"bUseVSync={vsync}\n"
        f"bFrameRateUncapped={uncapped}\n"
        "bIsUpscaleModeModified=True\n"
        f"UpscaleMode={upscale_mode}\n"
        f"NvidiaFrameGeneration={frame_gen}\n"
        f"GPUConfigPreset={gcp}\n"
        "bUseDynamicResolution=False\n"
        f"ResolutionSizeX={width}\n"
        f"ResolutionSizeY={height}\n"
        f"LastUserConfirmedResolutionSizeX={width}\n"
        f"LastUserConfirmedResolutionSizeY={height}\n"
        f"FullscreenMode={fullscreen}\n"
        f"LastConfirmedFullscreenMode={fullscreen}\n"
        f"DesiredScreenWidth={width}\n"
        f"DesiredScreenHeight={height}\n"
        f"LastUserConfirmedDesiredScreenWidth={width}\n"
        f"LastUserConfirmedDesiredScreenHeight={height}\n"
        "\n[ScalabilityGroups]\n"
        "sg.ResolutionQuality=100.000000\n"
        f"sg.ViewDistanceQuality={quality}\n"
        f"sg.AntiAliasingQuality={quality}\n"
        f"sg.ShadowQuality={quality}\n"
        f"sg.PostProcessQuality={quality}\n"
        f"sg.TextureQuality={quality}\n"
        f"sg.EffectsQuality={quality}\n"
        f"sg.FoliageQuality={quality}\n"
        f"sg.ShadingQuality={quality}\n"
        f"sg.VolumetricsQuality={quality}\n"
        f"sg.SkyQuality={quality}\n"
        f"sg.PopulationQuality={quality}\n"
        "sg.RaytracingQuality=3\n"
    )


def _files(content, path="GameUserSettings.ini"):
    return [{"found": True, "content": content, "expanded_path": path}]


def test_hogwarts_legacy_read_parity():
    content = _config()
    via_profile = extract_key_settings(GAME, _files(content))
    via_legacy = _parse_hogwarts_legacy(content)

    assert via_profile == via_legacy
    assert via_profile["resolution"] == "1920x1080"
    assert via_profile["screen_mode"] == "Windowed"
    assert via_profile["vsync"] == "Off"
    assert via_profile["frame_limit"] == "360 FPS"
    assert via_profile["dynamic_resolution"] == "Off"
    assert via_profile["upscaling"] == "XeSS"
    assert via_profile["upscaling_mode"] == "Performance"
    assert via_profile["frame_generation"] == "On"
    assert via_profile["quick_preset"] == "Ultra"


def test_hogwarts_legacy_uncapped_frame_limit_reads_unlimited():
    content = _config(frame_limit="60.000000", uncapped="True")
    parsed = extract_key_settings(GAME, _files(content))
    assert parsed["frame_limit"] == "Unlimited"


def test_hogwarts_legacy_write_round_trips_all_settings(tmp_path):
    content = _config()
    path = tmp_path / "GameUserSettings.ini"
    path.write_text(content, encoding="utf-8")

    for method in setting_options_for_game(GAME, "upscaling")[1:]:
        modes = setting_options_for_game(GAME, "upscaling_mode", upscaling_method=method)[1:] or ["N/A"]
        for mode in modes:
            payload = {"upscaling": method}
            if mode != "N/A":
                payload["upscaling_mode"] = mode
            res = write_settings(GAME, _files(path.read_text(encoding="utf-8"), str(path)), payload)
            assert res[0]["status"] == "ok"
            parsed = extract_key_settings(GAME, _files(path.read_text(encoding="utf-8"), str(path)))
            assert parsed["upscaling"] == method
            assert parsed["upscaling_mode"] == mode

    for preset in ("Low", "Medium", "High", "Ultra"):
        res = write_settings(GAME, _files(path.read_text(encoding="utf-8"), str(path)), {"quick_preset": preset})
        assert res[0]["status"] == "ok"
        parsed = extract_key_settings(GAME, _files(path.read_text(encoding="utf-8"), str(path)))
        assert parsed["quick_preset"] == preset


def test_hogwarts_legacy_cdo_default_omission_and_sidecar(tmp_path):
    """When UE's SaveConfig omits bUseVSync (default True) or FrameRateLimit
    (default 60), _parse_hogwarts_legacy still returns 'On' and '60 FPS', and
    _write_hogwarts_legacy_ini re-inserts them cleanly; also exercises
    SavedUserOptions.sav sidecar patching."""
    sav_dir = tmp_path / "Hogwarts Legacy" / "Saved" / "SaveGames" / "1071919511"
    cfg_dir = tmp_path / "Hogwarts Legacy" / "Saved" / "Config" / "WindowsNoEditor"
    sav_dir.mkdir(parents=True)
    cfg_dir.mkdir(parents=True)

    ini_body = (
        "[/Script/Phoenix.PhoenixGameSettings]\r\n"
        "bFrameRateUncapped=False\r\n"
        "UpscaleMode=Intel_XeSS_Quality\r\n"
        "bIsUpscaleModeModified=True\r\n"
        "ResolutionSizeX=1600\r\n"
        "ResolutionSizeY=900\r\n"
        "FullscreenMode=2\r\n"
        "[ScalabilityGroups]\r\n"
        "sg.ViewDistanceQuality=2\r\n"
    )
    ini_bytes = ini_body.encode("utf-8")
    n = len(ini_bytes)
    prefix = b"GVAS" + b"\x00" * 10 + (n + 4).to_bytes(8, "little") + b"\r\x00\x00\x00ByteProperty\x00\x00" + n.to_bytes(4, "little")
    suffix = b"\x05\x00\x00\x00None\x00\x00\x00\x00\x00"
    sav_path = sav_dir / "SavedUserOptions.sav"
    sav_path.write_bytes(prefix + ini_bytes + suffix)

    ini_path = cfg_dir / "GameUserSettings.ini"
    ini_path.write_bytes(ini_bytes)

    parsed_omitted = extract_key_settings(GAME, _files(ini_body, str(ini_path)))
    assert parsed_omitted["vsync"] == "On"
    assert parsed_omitted["frame_limit"] == "60 FPS"

    results = write_settings(
        GAME,
        _files(ini_body, str(ini_path)),
        {"vsync": "Off", "frame_limit": "120 FPS", "resolution": "2560x1440"},
    )
    assert len(results) == 2
    assert all(r["status"] == "ok" for r in results)

    parsed_after = extract_key_settings(GAME, _files(ini_path.read_text(encoding="utf-8"), str(ini_path)))
    assert parsed_after["vsync"] == "Off"
    assert parsed_after["frame_limit"] == "120 FPS"
    assert parsed_after["resolution"] == "2560x1440"
    assert b"ResolutionSizeX=2560" in sav_path.read_bytes()
