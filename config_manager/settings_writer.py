"""Write modified key settings back to game config files.

Reverses the parsing done by ``settings_parser`` — takes a dict of the 9 key
settings and patches the original config file content in-place, then writes
it back to disk.
"""

from __future__ import annotations

import json
import os
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import registry_io
from .codecs import ini as codecs_ini
from .codecs import valve_kv as codecs_valve_kv
from .codecs import xml_attr as codecs_xml_attr
from .safe_io import atomic_write_bytes, atomic_write_text
from .settings_parser import (
    RESOLUTION,
    SCREEN_MODE,
    VSYNC,
    FRAME_LIMIT,
    DYNAMIC_RESOLUTION,
    UPSCALING,
    UPSCALING_MODE,
    FRAME_GENERATION,
    _parse_ini_kv,
    desktop_display_mode,
    BLACK_MYTH_SCALABILITY_KEYS,
    FORZA_PRESET_SIGNATURES,
    forza_refresh_rate,
    forza_v52_frame_rate_labels,
    F1_PRESET_SIGNATURES,
)
QUICK_PRESET = "quick_preset"


# ── Helpers ──────────────────────────────────────────────────────────

def _safe_write(path: str, content: str) -> None:
    """Atomically write *content* to *path*, keeping its newline/BOM style."""
    atomic_write_text(path, content)

def forza_auxiliary_paths(config_files: List[Dict[str, Any]]) -> List[str]:
    """Return Forza/Hogwarts auxiliary files that persist settings alongside the main config."""
    paths: List[str] = []
    for config_file in config_files:
        expanded = str(config_file.get("expanded_path", ""))
        config_path = Path(expanded)
        if (
            config_path.name == "UserConfigSelections"
            and config_path.parent.name == "ForzaUserConfigSelections"
        ):
            paths.append(str(config_path.parent.parent.parent / "fullscreen_choice"))
    paths.extend(hogwarts_auxiliary_paths(config_files))
    return paths


def hogwarts_auxiliary_paths(config_files: List[Dict[str, Any]]) -> List[str]:
    """Return Hogwarts Legacy SavedUserOptions.sav files that mirror GameUserSettings.ini."""
    paths: List[str] = []
    for config_file in config_files:
        expanded = str(config_file.get("expanded_path", ""))
        config_path = Path(expanded)
        if (
            config_path.name.casefold() == "gameusersettings.ini"
            and "hogwarts legacy" in expanded.casefold()
            and config_path.parent.parent.name.casefold() == "config"
        ):
            save_games = config_path.parent.parent.parent / "SaveGames"
            if save_games.is_dir():
                for sav in sorted(save_games.glob("*/SavedUserOptions.sav")):
                    if sav.is_file():
                        paths.append(str(sav))
    return paths


def patch_hogwarts_saved_user_options_bytes(
    data: bytes, settings: Dict[str, Optional[str]]
) -> Optional[bytes]:
    """Patch the embedded GameUserSettings.ini byte array inside a Hogwarts Legacy SavedUserOptions.sav GVAS file."""
    marker = b"[/Script/Phoenix.PhoenixGameSettings]"
    idx = data.find(marker)
    if idx < 30:
        return None
    n = int.from_bytes(data[idx - 4:idx], "little")
    total = int.from_bytes(data[idx - 30:idx - 22], "little")
    if total != n + 4 or idx + n > len(data):
        return None
    ini_text = data[idx:idx + n].decode("utf-8", errors="replace")
    patched_text = _write_hogwarts_legacy_ini(ini_text, settings)
    patched_bytes = patched_text.encode("utf-8")
    new_n = len(patched_bytes)
    header = bytearray(data[:idx])
    header[idx - 30:idx - 22] = (new_n + 4).to_bytes(8, "little")
    header[idx - 4:idx] = new_n.to_bytes(4, "little")
    return bytes(header) + patched_bytes + data[idx + n:]


def _replace_ini_value(content: str, key: str, new_value: str) -> str:
    """Replace the value of *key*=... in INI-style content.

    Thin re-export of the ``ini`` codec (``config_manager/codecs/ini.py``) —
    kept here under its historical name so existing call sites and tests
    don't need to change as part of the P1 profile migration.
    """
    return codecs_ini.patch(content, key, new_value)


def _replace_black_myth_ui_value(content: str, key: str, new_value: str) -> str:
    pattern = re.compile(
        rf'(\(\s*"{re.escape(key)}"\s*,\s*")[^"]*("\s*\))'
    )
    return pattern.sub(lambda match: f"{match.group(1)}{new_value}{match.group(2)}", content)


def _replace_valve_kv_value(content: str, key: str, new_value: str) -> str:
    """Replace a Valve KV ``"key" "value"`` entry. Re-export of the ``valve_kv`` codec."""
    return codecs_valve_kv.patch(content, key, new_value)


def _replace_xml_attr(content: str, tag: str, attr: str, new_value: str) -> str:
    """Replace an XML attribute ``<tag attr="old">`` → ``<tag attr="new">``.

    Re-export of the ``xml_attr`` codec.
    """
    return codecs_xml_attr.patch(content, (tag, attr), new_value)


def _replace_xml_option(content: str, option_id: str, new_value: str) -> str:
    """Replace ``<option id="..." value="old">`` → ``value="new"``. Re-export of the ``xml_attr`` codec."""
    return codecs_xml_attr.patch_option(content, option_id, new_value)


# ── Cyberpunk 2077 Writer ────────────────────────────────────────────

# Cyberpunk 2077 2.31 Quick Preset members, captured from the game itself (Settings > Graphics > Quick Preset,
# then reading UserSettings.json) on 2026-10-20 (Intel Arc, XeSS). The game resets QuickPresets to "Custom"
# on start when these do not match the chosen preset (#99). ResolutionScaling is left as the user set it.
CYBERPUNK_PRESET_VALUES = {"Path Tracing": "Ray Tracing Overdrive"}

# Index of the dynamic lists (no "values" array in the file); seen in UserSettings.json written by the game 2.31.
CYBERPUNK_DYNAMIC_INDEX: Dict[str, Dict[str, int]] = {
    "QuickPresets": {"Custom": 0, "Low": 1, "Medium": 2, "High": 3, "Ultra": 4, "Steam Deck": 5,
                     "Ray Tracing Low": 6, "Ray Tracing Medium": 7, "Ray Tracing Ultra": 8, "Ray Tracing Overdrive": 9},
    "XESS": {"Auto": 0, "Quality": 2, "Balanced": 3},
    "FSR2": {"Auto": 0, "Balanced": 2},
}


def _set_list_value(opt: Dict[str, Any], value: Any) -> None:
    """Set a Cyberpunk option value and keep its "index" in step (the game reads the index of list options)."""
    opt["value"] = value
    if "index" not in opt:
        return
    if isinstance(opt.get("values"), list) and value in opt["values"]:
        opt["index"] = opt["values"].index(value)
    elif str(value) in CYBERPUNK_DYNAMIC_INDEX.get(opt.get("name", ""), {}):
        opt["index"] = CYBERPUNK_DYNAMIC_INDEX[opt["name"]][str(value)]

CYBERPUNK_PRESET_MEMBERS: Dict[str, Dict[str, Any]] = {
    'High': {
        '/gameplay/performance/CrowdDensity': 'Medium',
        '/graphics/advanced/AmbientOcclusion': 'High',
        '/graphics/advanced/Anisotropy': 16,
        '/graphics/advanced/CascadedShadowsRange': 'High',
        '/graphics/advanced/CascadedShadowsResolution': 'High',
        '/graphics/advanced/ColorPrecision': 'High',
        '/graphics/advanced/DistantShadowsResolution': 'High',
        '/graphics/advanced/LODPreset': 'High',
        '/graphics/advanced/LocalShadowsQuality': 'High',
        '/graphics/advanced/MaxDynamicDecals': 'High',
        '/graphics/advanced/MirrorQuality': 'High',
        '/graphics/advanced/ScreenSpaceReflectionsQuality': 'High',
        '/graphics/advanced/ShadowMeshQuality': 'High',
        '/graphics/advanced/SubsurfaceScatteringQuality': 'High',
        '/graphics/advanced/VolumetricCloudsQuality': 'High',
        '/graphics/advanced/VolumetricFogResolution': 'High',
        '/graphics/basic/ChromaticAberration': False,
        '/graphics/basic/DepthOfField': True,
        '/graphics/basic/FilmGrain': True,
        '/graphics/basic/MotionBlur': 'High',
        '/graphics/performance/CrowdDensity': 'Medium',
        '/graphics/presets/FSR2': 'Auto',
        '/graphics/presets/TextureQuality': 'High',
        '/graphics/presets/XESS': 'Quality',
        '/graphics/raytracing/RayTracedLighting': 'Off',
        '/graphics/raytracing/RayTracedLocalShadows': False,
        '/graphics/raytracing/RayTracedPathTracing': False,
        '/graphics/raytracing/RayTracedPathTracingForPhotoMode': False,
        '/graphics/raytracing/RayTracedReflections': False,
        '/graphics/raytracing/RayTracedSunShadows': False,
        '/graphics/raytracing/RayTracing': False,
    },
    'Low': {
        '/gameplay/performance/CrowdDensity': 'Low',
        '/graphics/advanced/AmbientOcclusion': 'Low',
        '/graphics/advanced/Anisotropy': 4,
        '/graphics/advanced/CascadedShadowsRange': 'Medium',
        '/graphics/advanced/CascadedShadowsResolution': 'Medium',
        '/graphics/advanced/ColorPrecision': 'Medium',
        '/graphics/advanced/DistantShadowsResolution': 'Low',
        '/graphics/advanced/LODPreset': 'Low',
        '/graphics/advanced/LocalShadowsQuality': 'Low',
        '/graphics/advanced/MaxDynamicDecals': 'Low',
        '/graphics/advanced/MirrorQuality': 'Low',
        '/graphics/advanced/ScreenSpaceReflectionsQuality': 'Low',
        '/graphics/advanced/ShadowMeshQuality': 'Low',
        '/graphics/advanced/SubsurfaceScatteringQuality': 'Low',
        '/graphics/advanced/VolumetricCloudsQuality': 'Medium',
        '/graphics/advanced/VolumetricFogResolution': 'Low',
        '/graphics/basic/ChromaticAberration': False,
        '/graphics/basic/DepthOfField': False,
        '/graphics/basic/FilmGrain': False,
        '/graphics/basic/MotionBlur': 'Off',
        '/graphics/performance/CrowdDensity': 'Low',
        '/graphics/presets/FSR2': 'Auto',
        '/graphics/presets/TextureQuality': 'Low',
        '/graphics/presets/XESS': 'Auto',
        '/graphics/raytracing/RayTracedLighting': 'Off',
        '/graphics/raytracing/RayTracedLocalShadows': False,
        '/graphics/raytracing/RayTracedPathTracing': False,
        '/graphics/raytracing/RayTracedPathTracingForPhotoMode': False,
        '/graphics/raytracing/RayTracedReflections': False,
        '/graphics/raytracing/RayTracedSunShadows': False,
        '/graphics/raytracing/RayTracing': False,
    },
    'Medium': {
        '/gameplay/performance/CrowdDensity': 'Low',
        '/graphics/advanced/AmbientOcclusion': 'High',
        '/graphics/advanced/Anisotropy': 8,
        '/graphics/advanced/CascadedShadowsRange': 'Medium',
        '/graphics/advanced/CascadedShadowsResolution': 'Medium',
        '/graphics/advanced/ColorPrecision': 'Medium',
        '/graphics/advanced/DistantShadowsResolution': 'High',
        '/graphics/advanced/LODPreset': 'Medium',
        '/graphics/advanced/LocalShadowsQuality': 'Medium',
        '/graphics/advanced/MaxDynamicDecals': 'Medium',
        '/graphics/advanced/MirrorQuality': 'Medium',
        '/graphics/advanced/ScreenSpaceReflectionsQuality': 'Medium',
        '/graphics/advanced/ShadowMeshQuality': 'Medium',
        '/graphics/advanced/SubsurfaceScatteringQuality': 'Medium',
        '/graphics/advanced/VolumetricCloudsQuality': 'Medium',
        '/graphics/advanced/VolumetricFogResolution': 'High',
        '/graphics/basic/ChromaticAberration': False,
        '/graphics/basic/DepthOfField': False,
        '/graphics/basic/FilmGrain': False,
        '/graphics/basic/MotionBlur': 'Low',
        '/graphics/performance/CrowdDensity': 'Low',
        '/graphics/presets/FSR2': 'Auto',
        '/graphics/presets/TextureQuality': 'Medium',
        '/graphics/presets/XESS': 'Auto',
        '/graphics/raytracing/RayTracedLighting': 'Off',
        '/graphics/raytracing/RayTracedLocalShadows': False,
        '/graphics/raytracing/RayTracedPathTracing': False,
        '/graphics/raytracing/RayTracedPathTracingForPhotoMode': False,
        '/graphics/raytracing/RayTracedReflections': False,
        '/graphics/raytracing/RayTracedSunShadows': False,
        '/graphics/raytracing/RayTracing': False,
    },
    'Ray Tracing Low': {
        '/gameplay/performance/CrowdDensity': 'Medium',
        '/graphics/advanced/AmbientOcclusion': 'High',
        '/graphics/advanced/Anisotropy': 16,
        '/graphics/advanced/CascadedShadowsRange': 'High',
        '/graphics/advanced/CascadedShadowsResolution': 'High',
        '/graphics/advanced/ColorPrecision': 'High',
        '/graphics/advanced/DistantShadowsResolution': 'High',
        '/graphics/advanced/LODPreset': 'High',
        '/graphics/advanced/LocalShadowsQuality': 'High',
        '/graphics/advanced/MaxDynamicDecals': 'Ultra',
        '/graphics/advanced/MirrorQuality': 'High',
        '/graphics/advanced/ScreenSpaceReflectionsQuality': 'Ultra',
        '/graphics/advanced/ShadowMeshQuality': 'High',
        '/graphics/advanced/SubsurfaceScatteringQuality': 'High',
        '/graphics/advanced/VolumetricCloudsQuality': 'Ultra',
        '/graphics/advanced/VolumetricFogResolution': 'Ultra',
        '/graphics/basic/ChromaticAberration': True,
        '/graphics/basic/DepthOfField': True,
        '/graphics/basic/FilmGrain': True,
        '/graphics/basic/MotionBlur': 'High',
        '/graphics/performance/CrowdDensity': 'Medium',
        '/graphics/presets/FSR2': 'Auto',
        '/graphics/presets/TextureQuality': 'High',
        '/graphics/presets/XESS': 'Auto',
        '/graphics/raytracing/RayTracedLighting': 'Off',
        '/graphics/raytracing/RayTracedLocalShadows': True,
        '/graphics/raytracing/RayTracedPathTracing': False,
        '/graphics/raytracing/RayTracedPathTracingForPhotoMode': False,
        '/graphics/raytracing/RayTracedReflections': False,
        '/graphics/raytracing/RayTracedSunShadows': False,
        '/graphics/raytracing/RayTracing': True,
    },
    'Ray Tracing Medium': {
        '/gameplay/performance/CrowdDensity': 'Medium',
        '/graphics/advanced/AmbientOcclusion': 'High',
        '/graphics/advanced/Anisotropy': 16,
        '/graphics/advanced/CascadedShadowsRange': 'High',
        '/graphics/advanced/CascadedShadowsResolution': 'High',
        '/graphics/advanced/ColorPrecision': 'High',
        '/graphics/advanced/DistantShadowsResolution': 'High',
        '/graphics/advanced/LODPreset': 'High',
        '/graphics/advanced/LocalShadowsQuality': 'High',
        '/graphics/advanced/MaxDynamicDecals': 'Ultra',
        '/graphics/advanced/MirrorQuality': 'High',
        '/graphics/advanced/ScreenSpaceReflectionsQuality': 'Ultra',
        '/graphics/advanced/ShadowMeshQuality': 'High',
        '/graphics/advanced/SubsurfaceScatteringQuality': 'High',
        '/graphics/advanced/VolumetricCloudsQuality': 'Ultra',
        '/graphics/advanced/VolumetricFogResolution': 'Ultra',
        '/graphics/basic/ChromaticAberration': True,
        '/graphics/basic/DepthOfField': True,
        '/graphics/basic/FilmGrain': True,
        '/graphics/basic/MotionBlur': 'High',
        '/graphics/performance/CrowdDensity': 'Medium',
        '/graphics/presets/FSR2': 'Auto',
        '/graphics/presets/TextureQuality': 'High',
        '/graphics/presets/XESS': 'Auto',
        '/graphics/raytracing/RayTracedLighting': 'Medium',
        '/graphics/raytracing/RayTracedLocalShadows': True,
        '/graphics/raytracing/RayTracedPathTracing': False,
        '/graphics/raytracing/RayTracedPathTracingForPhotoMode': False,
        '/graphics/raytracing/RayTracedReflections': False,
        '/graphics/raytracing/RayTracedSunShadows': True,
        '/graphics/raytracing/RayTracing': True,
    },
    'Ray Tracing Overdrive': {
        '/gameplay/performance/CrowdDensity': 'High',
        '/graphics/advanced/AmbientOcclusion': 'High',
        '/graphics/advanced/Anisotropy': 16,
        '/graphics/advanced/CascadedShadowsRange': 'High',
        '/graphics/advanced/CascadedShadowsResolution': 'High',
        '/graphics/advanced/ColorPrecision': 'High',
        '/graphics/advanced/DistantShadowsResolution': 'High',
        '/graphics/advanced/LODPreset': 'High',
        '/graphics/advanced/LocalShadowsQuality': 'High',
        '/graphics/advanced/MaxDynamicDecals': 'Ultra',
        '/graphics/advanced/MirrorQuality': 'High',
        '/graphics/advanced/ScreenSpaceReflectionsQuality': 'Ultra',
        '/graphics/advanced/ShadowMeshQuality': 'High',
        '/graphics/advanced/SubsurfaceScatteringQuality': 'High',
        '/graphics/advanced/VolumetricCloudsQuality': 'Ultra',
        '/graphics/advanced/VolumetricFogResolution': 'Ultra',
        '/graphics/basic/ChromaticAberration': True,
        '/graphics/basic/DepthOfField': True,
        '/graphics/basic/FilmGrain': True,
        '/graphics/basic/MotionBlur': 'High',
        '/graphics/performance/CrowdDensity': 'High',
        '/graphics/presets/FSR2': 'Auto',
        '/graphics/presets/TextureQuality': 'High',
        '/graphics/presets/XESS': 'Auto',
        '/graphics/raytracing/RayTracedLighting': 'Ultra',
        '/graphics/raytracing/RayTracedLocalShadows': False,
        '/graphics/raytracing/RayTracedPathTracing': True,
        '/graphics/raytracing/RayTracedPathTracingForPhotoMode': True,
        '/graphics/raytracing/RayTracedReflections': False,
        '/graphics/raytracing/RayTracedSunShadows': True,
        '/graphics/raytracing/RayTracing': False,
    },
    'Ray Tracing Ultra': {
        '/gameplay/performance/CrowdDensity': 'High',
        '/graphics/advanced/AmbientOcclusion': 'High',
        '/graphics/advanced/Anisotropy': 16,
        '/graphics/advanced/CascadedShadowsRange': 'High',
        '/graphics/advanced/CascadedShadowsResolution': 'High',
        '/graphics/advanced/ColorPrecision': 'High',
        '/graphics/advanced/DistantShadowsResolution': 'High',
        '/graphics/advanced/LODPreset': 'High',
        '/graphics/advanced/LocalShadowsQuality': 'High',
        '/graphics/advanced/MaxDynamicDecals': 'Ultra',
        '/graphics/advanced/MirrorQuality': 'High',
        '/graphics/advanced/ScreenSpaceReflectionsQuality': 'Ultra',
        '/graphics/advanced/ShadowMeshQuality': 'High',
        '/graphics/advanced/SubsurfaceScatteringQuality': 'High',
        '/graphics/advanced/VolumetricCloudsQuality': 'Ultra',
        '/graphics/advanced/VolumetricFogResolution': 'Ultra',
        '/graphics/basic/ChromaticAberration': True,
        '/graphics/basic/DepthOfField': True,
        '/graphics/basic/FilmGrain': True,
        '/graphics/basic/MotionBlur': 'High',
        '/graphics/performance/CrowdDensity': 'High',
        '/graphics/presets/FSR2': 'Auto',
        '/graphics/presets/TextureQuality': 'High',
        '/graphics/presets/XESS': 'Auto',
        '/graphics/raytracing/RayTracedLighting': 'Ultra',
        '/graphics/raytracing/RayTracedLocalShadows': True,
        '/graphics/raytracing/RayTracedPathTracing': False,
        '/graphics/raytracing/RayTracedPathTracingForPhotoMode': False,
        '/graphics/raytracing/RayTracedReflections': True,
        '/graphics/raytracing/RayTracedSunShadows': True,
        '/graphics/raytracing/RayTracing': True,
    },
    'Ultra': {
        '/gameplay/performance/CrowdDensity': 'High',
        '/graphics/advanced/AmbientOcclusion': 'High',
        '/graphics/advanced/Anisotropy': 16,
        '/graphics/advanced/CascadedShadowsRange': 'High',
        '/graphics/advanced/CascadedShadowsResolution': 'High',
        '/graphics/advanced/ColorPrecision': 'High',
        '/graphics/advanced/DistantShadowsResolution': 'High',
        '/graphics/advanced/LODPreset': 'High',
        '/graphics/advanced/LocalShadowsQuality': 'High',
        '/graphics/advanced/MaxDynamicDecals': 'Ultra',
        '/graphics/advanced/MirrorQuality': 'High',
        '/graphics/advanced/ScreenSpaceReflectionsQuality': 'Ultra',
        '/graphics/advanced/ShadowMeshQuality': 'High',
        '/graphics/advanced/SubsurfaceScatteringQuality': 'High',
        '/graphics/advanced/VolumetricCloudsQuality': 'Ultra',
        '/graphics/advanced/VolumetricFogResolution': 'Ultra',
        '/graphics/basic/ChromaticAberration': True,
        '/graphics/basic/DepthOfField': True,
        '/graphics/basic/FilmGrain': True,
        '/graphics/basic/MotionBlur': 'High',
        '/graphics/performance/CrowdDensity': 'High',
        '/graphics/presets/FSR2': 'Auto',
        '/graphics/presets/TextureQuality': 'High',
        '/graphics/presets/XESS': 'Quality',
        '/graphics/raytracing/RayTracedLighting': 'Off',
        '/graphics/raytracing/RayTracedLocalShadows': False,
        '/graphics/raytracing/RayTracedPathTracing': False,
        '/graphics/raytracing/RayTracedPathTracingForPhotoMode': False,
        '/graphics/raytracing/RayTracedReflections': False,
        '/graphics/raytracing/RayTracedSunShadows': False,
        '/graphics/raytracing/RayTracing': False,
    },
}


def _write_cyberpunk(
    content: str, settings: Dict[str, Optional[str]]
) -> str:
    """Patch Cyberpunk 2077 UserSettings.json with new settings."""
    try:
        data = json.loads(content)
    except (json.JSONDecodeError, ValueError):
        return content

    groups = data.get("data", [])

    def _find_option(opt_name: str, group_prefix: str = "") -> Optional[Dict[str, Any]]:
        for group in groups:
            gname = group.get("group_name", "")
            if group_prefix and not gname.startswith(group_prefix):
                continue
            for opt in group.get("options", []):
                if opt["name"] == opt_name:
                    return opt
        return None

    def _set_option(opt_name: str, value: Any, group_prefix: str = "") -> None:
        option = _find_option(opt_name, group_prefix)
        if option is not None:
            option["value"] = value

    # Resolution
    val = settings.get(RESOLUTION)
    if val and "x" in val:
        val = val.split(" (", 1)[0]
        resolution = _find_option("Resolution", "/video/display")
        _set_option("Resolution", val, "/video/display")
        resolution_indexes = {"1920x1080": 16, "2560x1440": 21}
        if resolution is not None and isinstance(resolution.get("value"), str) and val in resolution_indexes:
            resolution["index"] = resolution_indexes[val]

    # Screen Mode
    val = settings.get(SCREEN_MODE)
    if val is not None:
        window_mode = _find_option("WindowMode", "/video/display")
        if window_mode is not None and isinstance(window_mode.get("value"), str):
            mode_map = {
                "Fullscreen": "Fullscreen",
                "Borderless Windowed": "BorderlessWindowed",
                "Windowed": "Windowed",
            }
            index_map = {"Windowed": 0, "Borderless Windowed": 1, "Fullscreen": 2}
        else:
            mode_map = {"Fullscreen": 0, "Borderless Windowed": 1, "Windowed": 2}
            index_map = {}
        if val in mode_map:
            _set_option("WindowMode", mode_map[val], "/video/display")
            if window_mode is not None and val in index_map:
                window_mode["index"] = index_map[val]

    # VSync
    val = settings.get(VSYNC)
    if val is not None:
        vsync = _find_option("VSync", "/video/display")
        current_value = str(vsync.get("value", "")) if vsync is not None else ""
        current_index = vsync.get("index") if vsync is not None else None
        inferred_refresh = None
        if current_value.isdigit() and isinstance(current_index, int) and current_index > 0:
            inferred_refresh = int(current_value) * current_index
        _, detected_refresh = desktop_display_mode()
        if inferred_refresh and detected_refresh and abs(inferred_refresh - detected_refresh) < 4:
            refresh_rate = detected_refresh
        else:
            refresh_rate = inferred_refresh or detected_refresh
        vsync_values = [refresh_rate // divisor for divisor in range(1, 5)] if refresh_rate else []
        if val.isdigit() and int(val) in vsync_values:
            _set_option("VSync", val, "/video/display")
            if vsync is not None:
                vsync["index"] = vsync_values.index(int(val)) + 1
        elif val == "Off":
            _set_option("VSync", "UI-Settings-Video-QualitySetting-Off", "/video/display")
            if vsync is not None and "index" in vsync:
                vsync["index"] = 0

    # Frame Limit
    val = settings.get(FRAME_LIMIT)
    if val is not None:
        if val == "Unlimited" or val == "Off":
            _set_option("MaximumFPS_OnOff", False)
        else:
            _set_option("MaximumFPS_OnOff", True)
            try:
                fps = int(val.replace(" FPS", ""))
                if _find_option("MaximumFPS_Value") is not None:
                    _set_option("MaximumFPS_Value", fps)
                else:
                    _set_option("MaximumFPS", fps)
            except ValueError:
                pass

    # Dynamic Resolution
    val = settings.get(DYNAMIC_RESOLUTION)
    if val is not None:
        _set_option("DynamicResolutionScaling", val.startswith("On"))

    # Upscaling
    val = settings.get(UPSCALING)
    mode = settings.get(UPSCALING_MODE)
    if val is not None or mode is not None:
        resolution_scaling = _find_option("ResolutionScaling", "/graphics/presets")
        current_method = str(resolution_scaling.get("value", "Off")) if resolution_scaling else "Off"
        method_values = {
            "Off": ("Off", 0),
            "FSR 2.1": ("FSR2", 1),
            "FSR 3": ("FSR3", 2),
            "XeSS": ("XeSS", 3),
        }
        stored_method, scaling_index = method_values.get(val or "", (current_method, None))
        if val in method_values:
            _set_option("ResolutionScaling", stored_method, "/graphics/presets")
            if resolution_scaling is not None and "index" in resolution_scaling:
                resolution_scaling["index"] = scaling_index

        mode_values = {
            "FSR2": ["Auto", "Quality", "Balanced", "Performance", "UltraPerformance"],
            "FSR3": ["Auto", "NativeAA", "Quality", "Balanced", "Performance", "UltraPerformance", "Dynamic"],
            "XeSS": ["Auto", "Ultra Quality Plus", "Ultra Quality", "Quality", "Balanced", "Performance", "Dynamic"],
        }
        stored_mode = {
            "Native AA": "NativeAA",
            "Ultra Performance": "UltraPerformance",
        }.get(mode or "", mode)
        target_modes = mode_values.get(stored_method, [])
        if stored_mode in target_modes:
            option_name = "XESS" if stored_method == "XeSS" else stored_method
            mode_option = _find_option(option_name, "/graphics/presets")
            _set_option(option_name, stored_mode, "/graphics/presets")
            if mode_option is not None and "index" in mode_option:
                mode_option["index"] = target_modes.index(stored_mode)

    # Frame Generation
    val = settings.get(FRAME_GENERATION)
    if val is not None:
        if val == "Off":
            _set_option("FrameGeneration", False)
        else:
            _set_option("FrameGeneration", True)


    # Quick Preset ? write QuickPresets field under /graphics/presets
    val = settings.get(QUICK_PRESET)
    if val is not None and val not in ("N/A", "—"):
        game_value = CYBERPUNK_PRESET_VALUES.get(val, val)
        quick = _find_option("QuickPresets", "/graphics/presets")
        if quick is not None:
            _set_list_value(quick, game_value)
        # Write the preset's member settings too; otherwise the game resets QuickPresets to "Custom" (#99).
        for path, member_value in CYBERPUNK_PRESET_MEMBERS.get(game_value, {}).items():
            group_name, opt_name = path.rsplit("/", 1)
            for group in groups:
                if group.get("group_name") != group_name:
                    continue
                for opt in group.get("options", []):
                    if opt.get("name") == opt_name:
                        _set_list_value(opt, member_value)

    return json.dumps(data, indent=4, ensure_ascii=False)


# ── Unreal Engine INI Writer ────────────────────────────────────────

def _write_unreal_ini(
    content: str, settings: Dict[str, Optional[str]]
) -> str:
    """Patch Unreal Engine GameUserSettings.ini with new settings."""
    result = content

    # Resolution
    val = settings.get(RESOLUTION)
    if val and "x" in val:
        w, h = val.split("x", 1)
        result = _replace_ini_value(result, "ResolutionSizeX", w.strip())
        result = _replace_ini_value(result, "ResolutionSizeY", h.strip())
        result = _replace_ini_value(result, "LastUserConfirmedResolutionSizeX", w.strip())
        result = _replace_ini_value(result, "LastUserConfirmedResolutionSizeY", h.strip())

    # Screen Mode
    val = settings.get(SCREEN_MODE)
    if val is not None:
        mode_map = {"Fullscreen": "0", "Borderless Windowed": "1", "Windowed": "2"}
        m = mode_map.get(val, "0")
        result = _replace_ini_value(result, "FullscreenMode", m)
        result = _replace_ini_value(result, "LastConfirmedFullscreenMode", m)
        result = _replace_ini_value(result, "PreferredFullscreenMode", m)

    # VSync
    val = settings.get(VSYNC)
    if val is not None:
        result = _replace_ini_value(result, "bUseVSync", "True" if val == "On" else "False")

    # Frame Limit
    val = settings.get(FRAME_LIMIT)
    if val is not None:
        if val == "Unlimited":
            result = _replace_ini_value(result, "FrameRateLimit", "0.000000")
        else:
            try:
                fps = float(val.replace(" FPS", ""))
                result = _replace_ini_value(result, "FrameRateLimit", f"{fps:.6f}")
            except ValueError:
                pass

    # Dynamic Resolution
    val = settings.get(DYNAMIC_RESOLUTION)
    if val is not None:
        result = _replace_ini_value(
            result, "bUseDynamicResolution", "True" if val == "On" else "False"
        )

    # Upscaling
    val = settings.get(UPSCALING)
    mode = settings.get(UPSCALING_MODE)
    current_values = _parse_ini_kv(result)
    current_method = current_values.get("CurrentSelectedUpscaler") or current_values.get("ResolutionScalingMethod", "")
    target_method = val or current_method
    if val is not None:
        if val == "Off":
            result = _replace_ini_value(result, "ResolutionScalingMethod", "")
        elif "DLSS" in val:
            target_method = "DLSS"
            result = _replace_ini_value(result, "ResolutionScalingMethod", "DLSS")
        elif "FSR" in val:
            target_method = "FSR"
            result = _replace_ini_value(result, "ResolutionScalingMethod", "FSR")
        elif "XeSS" in val:
            target_method = "XeSS"
            result = _replace_ini_value(result, "ResolutionScalingMethod", "XeSS")
        if "CurrentSelectedUpscaler" in current_values and val != "Off":
            result = _replace_ini_value(result, "CurrentSelectedUpscaler", target_method)
    if mode is not None and target_method != "Off":
        mode_key = {"DLSS": "DLSSMode", "FSR": "FSRMode", "XeSS": "XeSSMode"}.get(target_method)
        if mode_key:
            result = _replace_ini_value(result, mode_key, mode)
        if "CurrentSelectedUpscalerQualityMode" in current_values:
            result = _replace_ini_value(result, "CurrentSelectedUpscalerQualityMode", mode)

    # Frame Generation
    val = settings.get(FRAME_GENERATION)
    if val is not None:
        if val == "Off":
            result = _replace_ini_value(result, "DLSSFrameGenerationMode", "Off")
            result = _replace_ini_value(result, "FSRFrameGenerationMode", "Off")
        elif "DLSS" in val:
            result = _replace_ini_value(result, "DLSSFrameGenerationMode", "On")
        elif "FSR" in val:
            result = _replace_ini_value(result, "FSRFrameGenerationMode", "On")

    # Quick Preset — GPUConfigPreset: -1=Custom, 0=Low, 1=Medium, 2=High, 3=Ultra
    val = settings.get(QUICK_PRESET)
    if val is not None and val not in ("N/A", "—"):
        preset_to_int = {"Low": "0", "Medium": "1", "High": "2", "Ultra": "3", "Custom": "-1"}
        gcp_val = preset_to_int.get(val, "-1")
        result = _replace_ini_value(result, "GPUConfigPreset", gcp_val)

    return result


def _write_hogwarts_legacy_ini(
    content: str, settings: Dict[str, Optional[str]]
) -> str:
    """Patch Hogwarts Legacy GameUserSettings.ini with new settings."""
    from .settings_parser import (
        HOGWARTS_SCALABILITY_KEYS,
        HOGWARTS_UPSCALE_MODES,
        _parse_hogwarts_legacy,
    )

    result = _write_unreal_ini(content, settings)
    kv = _parse_ini_kv(result)
    nl = "\r\n" if "\r\n" in result else "\n"

    # When UE's SaveConfig previously omitted CDO-default keys (bUseVSync=True or FrameRateLimit=60),
    # re-insert them under [/Script/Phoenix.PhoenixGameSettings] when written explicitly.
    val_vsync = settings.get(VSYNC)
    if val_vsync is not None and "bUseVSync" not in kv:
        vs_str = "True" if val_vsync == "On" else "False"
        result = re.sub(
            r"(\[/Script/Phoenix\.PhoenixGameSettings\]\r?\n)",
            rf"\1bUseVSync={vs_str}{nl}",
            result,
            count=1,
            flags=re.IGNORECASE,
        )
        kv["bUseVSync"] = vs_str

    val_fl = settings.get(FRAME_LIMIT)
    if val_fl is not None and "FrameRateLimit" not in kv:
        if val_fl == "Unlimited":
            fl_str = "0.000000"
        else:
            try:
                fl_str = f"{float(val_fl.replace(' FPS', '')):.6f}"
            except ValueError:
                fl_str = None
        if fl_str is not None:
            result = re.sub(
                r"(\[/Script/Phoenix\.PhoenixGameSettings\]\r?\n)",
                rf"\1FrameRateLimit={fl_str}{nl}",
                result,
                count=1,
                flags=re.IGNORECASE,
            )
            kv["FrameRateLimit"] = fl_str

    # Resolution — also update DesiredScreenWidth/Height if present
    val = settings.get(RESOLUTION)
    if val and "x" in val:
        w, h = val.split("x", 1)
        for k in ("DesiredScreenWidth", "LastUserConfirmedDesiredScreenWidth"):
            if k in kv:
                result = _replace_ini_value(result, k, w.strip())
        for k in ("DesiredScreenHeight", "LastUserConfirmedDesiredScreenHeight"):
            if k in kv:
                result = _replace_ini_value(result, k, h.strip())

    # Frame Limit — keep bFrameRateUncapped in sync with FrameRateLimit
    val = settings.get(FRAME_LIMIT)
    if val is not None and "bFrameRateUncapped" in kv:
        result = _replace_ini_value(
            result, "bFrameRateUncapped", "True" if val == "Unlimited" else "False"
        )

    # Upscaling & Upscaling Mode — UpscaleMode + bIsUpscaleModeModified
    val = settings.get(UPSCALING)
    mode = settings.get(UPSCALING_MODE)
    if (val is not None or mode is not None) and "UpscaleMode" in kv:
        parsed_now = _parse_hogwarts_legacy(content)
        target_method = val if val is not None else (parsed_now.get(UPSCALING) or "Off")
        target_mode = mode if mode is not None else (parsed_now.get(UPSCALING_MODE) or "Quality")
        if target_method == "Off":
            result = _replace_ini_value(result, "UpscaleMode", "None")
        else:
            reverse_map = {
                (m_name, q_name): token
                for token, (m_name, q_name) in HOGWARTS_UPSCALE_MODES.items()
                if m_name != "Off"
            }
            token = reverse_map.get((target_method, target_mode)) or reverse_map.get((target_method, "Quality"))
            if token:
                result = _replace_ini_value(result, "UpscaleMode", token)
        if "bIsUpscaleModeModified" in kv:
            result = _replace_ini_value(result, "bIsUpscaleModeModified", "True")

    # Frame Generation — NvidiaFrameGeneration
    val = settings.get(FRAME_GENERATION)
    if val is not None and "NvidiaFrameGeneration" in kv:
        result = _replace_ini_value(
            result, "NvidiaFrameGeneration", "True" if val == "On" else "False"
        )

    # Quick Preset — GPUConfigPreset + all 11 HOGWARTS_SCALABILITY_KEYS
    val = settings.get(QUICK_PRESET)
    if val is not None and val not in ("N/A", "—"):
        preset_to_int = {"Low": "0", "Medium": "1", "High": "2", "Ultra": "3"}
        if val in preset_to_int:
            lvl = preset_to_int[val]
            if "GPUConfigPreset" in kv:
                result = _replace_ini_value(result, "GPUConfigPreset", lvl)
            for key in HOGWARTS_SCALABILITY_KEYS:
                if key in kv:
                    result = _replace_ini_value(result, key, lvl)

    return result


def _write_expedition_33_ini(
    content: str, settings: Dict[str, Optional[str]]
) -> str:
    """Patch Clair Obscur: Expedition 33 GameUserSettings.ini with new settings."""
    result = _write_unreal_ini(content, settings)
    kv = _parse_ini_kv(result)

    # Upscaling — CurrentSelectedUpscaler & CurrentSelectedUpscalerQualityMode
    val = settings.get(UPSCALING)
    mode = settings.get(UPSCALING_MODE)
    if val is not None and "CurrentSelectedUpscaler" in kv:
        result = _replace_ini_value(result, "CurrentSelectedUpscaler", val)
    if mode is not None and "CurrentSelectedUpscalerQualityMode" in kv:
        result = _replace_ini_value(result, "CurrentSelectedUpscalerQualityMode", mode)

    # Frame Generation — CurrentSelectedFrameGenerationMode
    val = settings.get(FRAME_GENERATION)
    if val is not None and "CurrentSelectedFrameGenerationMode" in kv:
        fg_val = "0" if val == "Off" else "1"
        result = _replace_ini_value(result, "CurrentSelectedFrameGenerationMode", fg_val)

    # Quick Preset — sg.*Quality keys (excluding sg.ResolutionQuality)
    val = settings.get(QUICK_PRESET)
    if val is not None and val not in ("N/A", "—"):
        quality_to_int = {"Low": "0", "Medium": "1", "High": "2", "Epic": "3", "Cinematic": "4"}
        if val in quality_to_int:
            lvl = quality_to_int[val]
            for key in kv:
                if key.startswith("sg.") and key.endswith("Quality") and key != "sg.ResolutionQuality":
                    result = _replace_ini_value(result, key, lvl)

    return result


def _write_black_myth_ini(
    content: str, settings: Dict[str, Optional[str]], *, benchmark: bool = False
) -> str:
    result = _write_unreal_ini(content, settings)

    resolution = settings.get(RESOLUTION)

    screen_mode = settings.get(SCREEN_MODE)
    screen_mode_values = {
        "Fullscreen": "0",
        "Borderless Windowed": "1",
        "Windowed": "2",
    }
    if screen_mode in screen_mode_values:
        result = _replace_black_myth_ui_value(
            result, "ScreenMode", screen_mode_values[screen_mode]
        )

    vsync = settings.get(VSYNC)
    if vsync is not None:
        result = _replace_black_myth_ui_value(
            result, "Vsync", "1" if vsync == "On" else "0"
        )

    upscaling = settings.get(UPSCALING)
    upscaling_values = (
        {"FSR": "0", "XeSS": "1", "TSR": "3"}
        if benchmark else
        {"FSR3": "0", "XeSS": "1", "TSR": "3", "NXSR": "5"}
    )
    if upscaling in upscaling_values:
        result = _replace_black_myth_ui_value(
            result, "SuperResolutionSampling", upscaling_values[upscaling]
        )
        if not benchmark and upscaling != "XeSS":
            result = _replace_black_myth_ui_value(result, "InsertFrame", "0")

    upscaling_mode = settings.get(UPSCALING_MODE)
    render_percentage: Optional[int] = None
    update_desired_dimensions = True
    if upscaling_mode is not None:
        percentage_pattern = r"(?:^|\()(\d{1,3})%\)?\s*$" if benchmark else r"\((\d{1,3})%\)\s*$"
        percentage_match = re.search(percentage_pattern, upscaling_mode)
        if percentage_match:
            render_percentage = int(percentage_match.group(1))
            if (33 if benchmark else 1) <= render_percentage <= 100:
                result = _replace_ini_value(
                    result, "sg.ResolutionQuality", str(render_percentage)
                )
            else:
                render_percentage = None
    elif resolution is not None:
        current_percentage = _parse_ini_kv(result).get("sg.ResolutionQuality", "100")
        if current_percentage and current_percentage.isdigit():
            render_percentage = int(current_percentage)
            update_desired_dimensions = not benchmark

    if render_percentage is not None:
        ini_values = _parse_ini_kv(result)
        width = ini_values.get("ResolutionSizeX")
        height = ini_values.get("ResolutionSizeY")
        if width and width.isdigit() and height and height.isdigit():
            render_width = int(int(width) * render_percentage / 100)
            render_height = int(int(height) * render_percentage / 100)
            image_quality = round(int(height) * render_percentage / 100)
            if update_desired_dimensions:
                for key in ("DesiredScreenWidth", "LastUserConfirmedDesiredScreenWidth"):
                    result = _replace_ini_value(result, key, str(render_width))
                for key in ("DesiredScreenHeight", "LastUserConfirmedDesiredScreenHeight"):
                    result = _replace_ini_value(result, key, str(render_height))
            result = _replace_black_myth_ui_value(
                result, "ImageQuality", str(image_quality)
            )

    frame_generation = settings.get(FRAME_GENERATION)
    frame_generation_values = {"Off": "0", "Auto": "1", "On": "1"}
    current_upscaling = dict(
        re.findall(r'\("([^"]+)",\s*"([^"]*)"\)', result)
    ).get("SuperResolutionSampling")
    if frame_generation in frame_generation_values:
        stored_frame_generation = (
            frame_generation_values[frame_generation]
            if (benchmark and current_upscaling in {"0", "3"})
            or (not benchmark and current_upscaling == "1")
            else "0"
        )
        result = _replace_black_myth_ui_value(
            result, "InsertFrame", stored_frame_generation
        )

    quick_preset = settings.get(QUICK_PRESET)
    quick_preset_values = {
        "Custom": "6" if benchmark else "0",
        "Low": "1",
        "Medium": "2",
        "High": "3",
        "Very High": "4",
        "Cinematic": "5",
    }
    if quick_preset in quick_preset_values:
        result = _replace_black_myth_ui_value(
            result, "QualityLevel", quick_preset_values[quick_preset]
        )
        if quick_preset != "Custom":
            scalability_level = str(int(quick_preset_values[quick_preset]) - 1)
            for key in BLACK_MYTH_SCALABILITY_KEYS:
                result = _replace_ini_value(result, key, scalability_level)

    return result



FORZA_PRESET_V52_ORDER = ("Very Low", "Low", "Medium", "High", "Ultra", "Extreme")
FORZA_PRESET_V52_FIELDS = {
    ("CollidableShadows", "value"): ("0", "0", "1", "1", "1", "1"),
    ("CarSpecularCubemapResolution", "dynamicValue"): ("Low", "Low", "Medium", "High", "High", "High"),
    ("GlobalSpecularCubemapResolution", "value"): ("128", "128", "256", "512", "512", "512"),
    ("CubemapDrawDistanceScalar", "value"): ("1.000000", "1.000000", "1.000000", "3.000000", "3.000000", "3.000000"),
    ("CubemapMeshSizeThresholdScalar", "value"): ("1.000000", "1.000000", "1.000000", "0.143000", "0.143000", "0.143000"),
    ("EnvMapFrequencyScale", "dynamicValue"): ("Off", "Low", "Medium", "High", "High", "Ultra"),
    ("CarReflectionLOD", "dynamicValue"): ("VeryLow", "Low", "Medium", "High", "High", "Ultra"),
    ("CollidablesInMirror", "value"): ("0", "0", "0", "0", "0", "1"),
    ("MaxCarsInMirror", "value"): ("3", "3", "7", "7", "7", "16"),
    ("LOD3CarsInMirror", "value"): ("0", "0", "0", "1", "1", "1"),
    ("HalfRateMirror", "value"): ("1", "1", "0", "0", "0", "0"),
    ("ParticlesInMirror", "value"): ("0", "0", "0", "0", "0", "1"),
    ("CarFocusLODMinMax", "dynamicValue"): ("VeryLow", "VeryLow", "Low", "High", "Ultra", "Ultra"),
    ("CarNonFocusLODMinMax", "min"): ("3", "3", "2", "1", "1", "1"),
    ("EnableWindshieldReflections", "value"): ("0", "0", "1", "1", "1", "1"),
    ("WindshieldReflectionResolution", "value"): ("1", "1", "256", "512", "512", "512"),
    ("MirrorResolution", "value"): ("160", "160", "160", "320", "320", "320"),
    ("MirrorFarDistance", "value"): ("500", "500", "500", "2000", "2000", "2000"),
    ("UIHUDGlassCaptureEnabled", "value"): ("0", "1", "1", "1", "1", "1"),
    ("ScreenAreaTestsMain", "MainScene"): ("70.000000", "120.000000", "180.000000", "200.000000", "200.000000", "200.000000"),
    ("ScreenAreaTestsMain", "Depth"): ("10.000000", "25.000000", "50.000000", "60.000000", "60.000000", "60.000000"),
    ("ScreenAreaTestsMain", "Cinematic"): ("50.000000", "80.000000", "100.000000", "130.000000", "130.000000", "130.000000"),
    ("ScreenAreaTestsShadow", "value"): ("0.000000", "40.000000", "100.000000", "100.000000", "100.000000", "100.000000"),
    ("ScreenAreaTestsCubemap", "value"): ("0.000000", "25.000000", "70.000000", "70.000000", "70.000000", "100.000000"),
    ("ScreenAreaTestsMirror", "value"): ("3.000000", "3.000000", "5.000000", "5.000000", "5.000000", "5.000000"),
    ("FWDPlusQuality", "dynamicValue"): ("VeryLow", "Low", "Low", "High", "High", "High"),
    ("UseLowQualityAIDrivers", "value"): ("1", "1", "0", "0", "0", "0"),
}


def _write_forza_xml(
    content: str, settings: Dict[str, Optional[str]]
) -> str:
    """Patch Forza Horizon XML config with new settings."""
    result = content

    # Resolution
    val = settings.get(RESOLUTION)
    if val and "x" in val:
        w, h = val.split("x", 1)
        result = _replace_xml_attr(result, "ResolutionWidth", "value", w.strip())
        result = _replace_xml_attr(result, "ResolutionHeight", "value", h.strip())

    # Overall preset writes the captured base-game quality signature. RT variants
    # remain read-only because their ray-tracing level is a separate dimension.
    preset = settings.get(QUICK_PRESET)
    if preset is not None and preset not in FORZA_PRESET_SIGNATURES:
        raise ValueError("Unsupported Forza preset")
    if preset in FORZA_PRESET_SIGNATURES:
        for option_id, option_value in FORZA_PRESET_SIGNATURES[preset].items():
            result = _replace_xml_option(result, option_id, option_value)
        if re.search(r'<UserConfig\b[^>]*\bVersion="52"', content):
            index = FORZA_PRESET_V52_ORDER.index(preset)
            for (tag, attr), values in FORZA_PRESET_V52_FIELDS.items():
                result = _replace_xml_attr(result, tag, attr, values[index])

    # Screen Mode
    val = settings.get(SCREEN_MODE)
    if val is not None:
        if val == "Borderless Windowed" and re.search(r'<UserConfig\b[^>]*\bVersion="52"', content):
            return result
        result = _replace_xml_attr(
            result, "Fullscreen", "value", "1" if val == "Fullscreen" else "0"
        )

    # VSync
    val = settings.get(VSYNC)
    if val is not None:
        result = _replace_xml_option(result, "VSync", "1" if val == "On" else "0")
        result = _replace_xml_attr(result, "PresentInterval", "value", "1" if val == "On" else "0")

    # Frame Limit
    version_52 = re.search(r'<UserConfig\b[^>]*\bVersion="52"', content) is not None
    val = settings.get(FRAME_LIMIT)
    if val is not None:
        if version_52:
            # FH6: FrameRate is refresh / 4, 3, 2, 1 (0..3) or 4 = Unlocked; the refresh is in the file.
            labels = forza_v52_frame_rate_labels(forza_refresh_rate(content))
            if val not in labels:
                raise ValueError(f"Unsupported Forza frame rate {val!r} (offered: {', '.join(labels)})")
            if val == "Unlimited":
                # The game offers "Unlocked (variable)" only with VSync Off.
                if settings.get(VSYNC) == "On":
                    raise ValueError("Forza Unlimited frame rate requires VSync Off")
                result = _replace_xml_option(result, "VSync", "0")
            fv = str(labels.index(val))
        else:
            fr_map = {"30 FPS": "0", "40 FPS": "1", "60 FPS": "2", "120 FPS": "3", "Unlimited": "4"}
            fv = fr_map.get(val, "4")
        result = _replace_xml_option(result, "FrameRate", fv)
    elif version_52 and settings.get(VSYNC) == "On" and re.search(r'<option\s+id="FrameRate"\s+value="4"', result):
        # Turning VSync On in the game changes "Unlocked" to the refresh rate (enum 3).
        result = _replace_xml_option(result, "FrameRate", "3")

    # Dynamic Resolution
    val = settings.get(DYNAMIC_RESOLUTION)
    if val is not None:
        result = _replace_xml_option(
            result, "UseDynamicOptimization", "1" if val == "On" else "0"
        )

    # Upscaling
    val = settings.get(UPSCALING)
    mode = settings.get(UPSCALING_MODE)
    if val and mode is None:
        if val.startswith("XeSS "):
            val, mode = "XeSS", val.removeprefix("XeSS ")
        elif val.startswith("FSR "):
            val, mode = "FSR", val.removeprefix("FSR ")
    current_options = dict(re.findall(r'<option\s+id="([^"]+)"\s+value="([^"]*)"', result))
    if val is not None or mode is not None:
        if val == "Off":
            result = _replace_xml_option(result, "XeSSMode", "0")
            result = _replace_xml_option(result, "DLSSMode", "0")
            result = _replace_xml_option(result, "FSR3Mode", "0")
        else:
            current_method = next((method for method, key in (("XeSS", "XeSSMode"), ("DLSS", "DLSSMode"), ("FSR", "FSR3Mode")) if current_options.get(key, "0") != "0"), "")
            target_method = val or current_method
            mode_maps = {
                "XeSS": {"Ultra Quality Plus": "1", "Ultra Quality": "2", "Quality": "3", "Balanced": "4", "Performance": "5", "Ultra Performance": "6"},
                "DLSS": {"Preset 1": "1"},
                "FSR": {"Quality": "1", "Balance": "2", "Balanced": "2", "Performance": "3", "Ultra Performance": "4"},
            }
            option_keys = {"XeSS": "XeSSMode", "DLSS": "DLSSMode", "FSR": "FSR3Mode"}
            option_key = option_keys.get(target_method)
            if option_key:
                current_value = current_options.get(option_key, "0")
                target_value = mode_maps[target_method].get(mode or "", current_value if current_value != "0" else "1")
                result = _replace_xml_option(result, option_key, target_value)
            if val == "XeSS":
                result = _replace_xml_option(result, "DLSSMode", "0")
                result = _replace_xml_option(result, "FSR3Mode", "0")
            elif val == "DLSS":
                result = _replace_xml_option(result, "XeSSMode", "0")
                result = _replace_xml_option(result, "FSR3Mode", "0")
            elif val == "FSR":
                result = _replace_xml_option(result, "XeSSMode", "0")
                result = _replace_xml_option(result, "DLSSMode", "0")

    # Frame Generation
    val = settings.get(FRAME_GENERATION)
    if val is not None:
        if val == "Off":
            result = _replace_xml_option(result, "DLSSGMode", "0")
        else:
            result = _replace_xml_option(result, "DLSSGMode", "1")

    return result


def _write_f1_xml(content: str, settings: Dict[str, Optional[str]]) -> str:
    """Patch F1 25 hardware settings XML without changing unrelated nodes."""
    result = content

    preset = settings.get(QUICK_PRESET)
    if preset in F1_PRESET_SIGNATURES:
        for field, value in F1_PRESET_SIGNATURES[preset].items():
            node_name, attribute = field.split(".", 1)
            result = _replace_xml_attr(result, node_name, attribute, value)

    resolution = settings.get(RESOLUTION)
    if resolution and "x" in resolution:
        width, height = resolution.split("x", 1)
        result = _replace_xml_attr(result, "resolution", "width", width.strip())
        result = _replace_xml_attr(result, "resolution", "height", height.strip())

    screen_mode = settings.get(SCREEN_MODE)
    if screen_mode is not None:
        mode_map = {"Windowed": "0", "Fullscreen": "1", "Borderless Windowed": "2"}
        if screen_mode in mode_map:
            result = _replace_xml_attr(result, "resolution", "displayMode", mode_map[screen_mode])

    vsync = settings.get(VSYNC)
    if vsync is not None:
        result = _replace_xml_attr(result, "resolution", "vsync", "true" if vsync == "On" else "false")

    frame_limit = settings.get(FRAME_LIMIT)
    if frame_limit is not None:
        if frame_limit == "Unlimited":
            result = _replace_xml_attr(result, "resolution", "frameRateLimiterEnabled", "false")
        else:
            try:
                fps = int(frame_limit.replace(" FPS", ""))
            except ValueError:
                fps = None
            if fps is not None:
                result = _replace_xml_attr(result, "resolution", "frameRateLimiterEnabled", "true")
                result = _replace_xml_attr(result, "resolution", "frameRateLimiterValue", str(fps))

    upscaling = settings.get(UPSCALING)
    upscaling_mode = settings.get(UPSCALING_MODE)
    if upscaling is not None or upscaling_mode is not None:
        quality = upscaling_mode or (upscaling.rsplit("(", 1)[-1].rstrip(") ") if upscaling and "(" in upscaling else "")
        quality_map = {"Quality": "0", "Balanced": "1", "Performance": "2", "Ultra Quality": "4", "Ultra Performance": "3"}
        quality_value = quality_map.get(quality)
        if upscaling and "FSR" in upscaling:
            result = _replace_xml_attr(result, "antialiasing", "dlss", "false")
            result = _replace_xml_attr(result, "antialiasing", "fsr3", "1")
            result = _replace_xml_attr(result, "antialiasing", "xess", "false")
        elif upscaling and "XeSS" in upscaling:
            result = _replace_xml_attr(result, "antialiasing", "dlss", "false")
            result = _replace_xml_attr(result, "antialiasing", "fsr3", "0")
            result = _replace_xml_attr(result, "antialiasing", "xess", "true")
        elif upscaling == "DLSS":
            result = _replace_xml_attr(result, "antialiasing", "dlss", "true")
            result = _replace_xml_attr(result, "antialiasing", "fsr3", "0")
            result = _replace_xml_attr(result, "antialiasing", "xess", "false")
        elif upscaling == "Off":
            result = _replace_xml_attr(result, "antialiasing", "dlss", "false")
            result = _replace_xml_attr(result, "antialiasing", "fsr3", "0")
            result = _replace_xml_attr(result, "antialiasing", "xess", "false")
        if quality_value is not None:
            result = _replace_xml_attr(result, "aa_quality", "value", quality_value)

    frame_generation = settings.get(FRAME_GENERATION)
    if frame_generation is not None:
        frame_generation_map = {"Off": "0", "On": "4", "AMD FSR3": "3", "XeFG": "4"}
        if frame_generation in frame_generation_map:
            result = _replace_xml_attr(
                result, "frame_gen", "mode", frame_generation_map[frame_generation]
            )

    return result


# ── Grand Theft Auto V Enhanced XML Writer ──────────────────────────

GTA_ENHANCED_SCALING_MODES = {
    "1": ("SamplingMode", {
        "1/2": "0", "2/3": "1", "3/4": "2", "5/6": "3", "5/4": "4",
        "3/2": "5", "7/4": "6", "2/1": "7", "5/2": "8",
    }),
    "2": ("fsrQuality", {"Ultra Quality": "1", "Quality": "2", "Balanced": "3", "Performance": "4"}),
    "3": ("fsr3Quality", {"Performance": "0", "Balanced": "1", "Quality": "2", "Native AA": "3"}),
}

GTA_ENHANCED_PRESET_ORDER = (
    "Lowest", "High", "High with Ray Tracing", "Very High",
    "Very High with Ray Tracing", "Maximum with Ray Tracing",
)
GTA_ENHANCED_PRESET_FIELDS = {
    ("graphics", "Tessellation", "value"): ("0", "2", "3", "3", "3", "3"),
    ("graphics", "LodScale", "value"): ("0.000000", "0.000000", "1.000000", "1.000000", "1.000000", "1.000000"),
    ("graphics", "ShadowQuality", "value"): ("1", "2", "2", "3", "3", "3"),
    ("graphics", "ReflectionQuality", "value"): ("1", "2", "1", "3", "2", "3"),
    ("graphics", "SSAOType", "value"): ("1", "2", "2", "2", "2", "2"),
    ("graphics", "AnisotropicFiltering", "value"): ("4", "4", "4", "16", "16", "16"),
    ("graphics", "TextureQuality", "value"): ("0", "2", "2", "2", "2", "2"),
    ("graphics", "ParticleQuality", "value"): ("0", "3", "3", "3", "3", "3"),
    ("graphics", "WaterQuality", "value"): ("0", "2", "3", "3", "3", "3"),
    ("graphics", "GrassQuality", "value"): ("0", "2", "2", "3", "3", "3"),
    ("graphics", "ShaderQuality", "value"): ("0", "2", "2", "2", "2", "2"),
    ("graphics", "Shadow_SoftShadows", "value"): ("1", "2", "2", "3", "3", "3"),
    ("graphics", "UltraShadows_Enabled", "value"): ("false", "false", "false", "true", "false", "false"),
    ("graphics", "Shadow_LongShadows", "value"): ("false", "false", "false", "false", "false", "true"),
    ("graphics", "Lighting_FogVolumes", "value"): ("false", "false", "true", "true", "true", "true"),
    ("graphics", "CityDensity", "value"): ("0.000000", "0.900000", "1.000000", "1.000000", "1.000000", "1.000000"),
    ("graphics", "PedVarietyMultiplier", "value"): ("0.800000", "0.900000", "1.000000", "1.000000", "1.000000", "1.000000"),
    ("graphics", "VehicleVarietyMultiplier", "value"): ("0.800000", "0.900000", "1.000000", "1.000000", "1.000000", "1.000000"),
    ("graphics", "PostFX", "value"): ("0", "2", "3", "3", "3", "3"),
    ("graphics", "DoF", "value"): ("0", "1", "2", "2", "2", "2"),
    ("graphics", "HdStreamingInFlight", "value"): ("false", "true", "true", "true", "true", "true"),
    ("graphics", "MaxLodScale", "value"): ("0.000000", "0.000000", "0.000000", "0.000000", "0.000000", "1.000000"),
    ("graphics", "LensFlare_HalfRes", "value"): ("true", "false", "false", "false", "false", "false"),
    ("graphics", "LensArtefacts_HalfRes", "value"): ("true", "false", "false", "false", "false", "false"),
    ("graphics", "Raytracing_Enabled", "value"): ("false", "false", "true", "false", "true", "true"),
    ("graphics", "Raytracing_StaticBvhRadius", "value"): ("256.000000", "256.000000", "256.000000", "256.000000", "512.000000", "512.000000"),
    ("graphics", "Raytracing_StaticBvhAngularThreshold", "value"): ("0.750000", "0.750000", "0.750000", "0.750000", "0.500000", "0.500000"),
    ("graphics", "Raytracing_DynamicBvhRadius", "value"): ("64.000000", "64.000000", "64.000000", "64.000000", "128.000000", "128.000000"),
    ("graphics", "Raytracing_DynamicBvhAngularThreshold", "value"): ("1.500000", "1.500000", "1.500000", "1.500000", "1.000000", "1.000000"),
    ("graphics", "Raytracing_VehicleBvhRadius", "value"): ("256.000000", "256.000000", "256.000000", "256.000000", "512.000000", "512.000000"),
    ("graphics", "Raytracing_TreeBvhRadius", "value"): ("256.000000", "256.000000", "256.000000", "256.000000", "512.000000", "512.000000"),
    ("graphics", "Raytracing_GrassBvhEnabled", "value"): ("false", "false", "false", "false", "true", "true"),
    ("graphics", "DeferredReflectionsEnabled", "value"): ("false", "true", "false", "true", "true", "true"),
    ("graphics", "DeferredCubeReflectionsEnabled", "value"): ("false", "true", "false", "true", "true", "true"),
    ("graphics", "DeferredWaterReflectionsEnabled", "value"): ("false", "true", "false", "true", "true", "true"),
    ("graphics", "DeferredMirrorReflectionsEnabled", "value"): ("false", "true", "false", "true", "true", "true"),
    ("graphics", "DeferredCubeReflectionsComputeEnabled", "value"): ("false", "true", "false", "true", "true", "true"),
    ("graphics", "DeferredWaterReflectionsComputeEnabled", "value"): ("false", "true", "false", "true", "true", "true"),
    ("graphics", "DeferredMirrorReflectionsComputeEnabled", "value"): ("false", "true", "false", "true", "true", "true"),
    ("graphics", "RTShadows_Enabled", "value"): ("false", "false", "true", "false", "true", "true"),
    ("graphics", "RTShadows_Quality", "value"): ("0", "0", "1", "0", "2", "3"),
    ("graphics", "RTAmbientOcclusion_Enabled", "value"): ("false", "false", "false", "false", "true", "true"),
    ("graphics", "RTAmbientOcclusion_Quality", "value"): ("0", "0", "0", "0", "2", "3"),
    ("graphics", "RTReflection_Enabled", "value"): ("false", "false", "true", "false", "true", "true"),
    ("graphics", "RTReflection_Quality", "value"): ("0", "0", "1", "0", "2", "3"),
    ("graphics", "RTIndirectDiffuse_Enabled", "value"): ("false", "false", "false", "false", "true", "true"),
    ("graphics", "RTIndirectDiffuse_Quality", "value"): ("0", "0", "0", "0", "2", "3"),
    ("graphics", "RTCharacterShadow_Enabled", "value"): ("false", "false", "false", "false", "true", "true"),
    ("graphics", "RTApplyAOToFillLights", "value"): ("false", "false", "false", "false", "true", "true"),
    ("graphics", "RTReflection_FullRes_Enabled", "value"): ("false", "false", "false", "false", "false", "true"),
    ("graphics", "PlayerHeadlightShadowsQuality", "value"): ("0", "0", "1", "2", "2", "3"),
    ("graphics", "NetPlayerHeadlightsCastShadows", "value"): ("false", "false", "false", "true", "true", "true"),
    ("graphics", "AllVehicleHeadlightShadowsQuality", "value"): ("0", "0", "0", "2", "2", "3"),
    ("Presets", "PresetLevel", "value"): ("1", "2", "3", "4", "5", "6"),
    ("Presets", "BVHQuality", "value"): ("0", "0", "0", "0", "1", "1"),
    ("Presets", "RTShadowQuality", "value"): ("0", "0", "1", "0", "2", "3"),
    ("Presets", "RTReflectionQuality", "value"): ("0", "0", "1", "0", "2", "3"),
    ("Presets", "RTDynamicQuality", "value"): ("0", "0", "0", "0", "1", "1"),
    ("Presets", "RTStaticQuality", "value"): ("0", "0", "0", "0", "1", "1"),
    ("Presets", "RTVehicleQuality", "value"): ("0", "0", "0", "0", "1", "1"),
    ("Presets", "RTTreeQuality", "value"): ("0", "0", "0", "0", "1", "1"),
    ("Presets", "RTGrassQuality", "value"): ("0", "0", "0", "0", "1", "1"),
    ("Presets", "RTAOQuality", "value"): ("0", "0", "0", "0", "2", "3"),
    ("Presets", "RTGIQuality", "value"): ("0", "0", "0", "0", "2", "3"),
    ("Presets", "LightingQuality", "value"): ("0", "0", "1", "2", "2", "3"),
    ("Presets", "PostFXQuality", "value"): ("0", "2", "3", "3", "3", "3"),
    ("Presets", "ReflectionQuality", "value"): ("1", "2", "1", "3", "2", "3"),
}

GTA_ENHANCED_WRITE_CODES = {
    RESOLUTION: {"1920x1080": ("1920", "1080"), "1600x900": ("1600", "900")},
    SCREEN_MODE: {"Fullscreen": "0", "Borderless Windowed": "2", "Borderless Fullscreen": "3"},
    VSYNC: {"Off": "0", "On": "1"},
    FRAME_LIMIT: {"Unlimited": "0", **{f"{fps} FPS": str(fps) for fps in (30, 40, 45, 60, 72, 75, 90, 105, 120)}},
    UPSCALING: {"Off": "0", "Sampling": "1", "FSR 1": "2", "FSR 3": "3"},
    FRAME_GENERATION: {"Off": "0", "AMD FSR 3": "2"},
    UPSCALING_MODE: {
        value: value for _, codes in GTA_ENHANCED_SCALING_MODES.values() for value in codes
    },
    QUICK_PRESET: {value: str(index + 1) for index, value in enumerate(GTA_ENHANCED_PRESET_ORDER)},
}


def _write_gta_enhanced_preset_xml(content: str, root: ET.Element, preset: str) -> str:
    scaling = root.find("./graphics/ResScalingType")
    sampling = root.find("./graphics/SamplingMode")
    frame_generation = root.find("./graphics/FrameGenType")
    if (
        scaling is None or scaling.get("value") not in ("0", "1", "2", "3")
        or sampling is None or sampling.get("value") != "8"
        or frame_generation is None or frame_generation.get("value") != "0"
    ):
        raise ValueError("GTA V Enhanced preset requires observed Sampling 5/2 and frame generation Off")

    current_values = {}
    for section, tag, attribute in GTA_ENHANCED_PRESET_FIELDS:
        nodes = root.findall(f"./{section}/{tag}")
        if len(nodes) != 1 or nodes[0].get(attribute) is None:
            raise ValueError("Incomplete GTA V Enhanced source preset")
        current_values[(section, tag, attribute)] = nodes[0].get(attribute)
    sources = [
        index for index in range(len(GTA_ENHANCED_PRESET_ORDER))
        if all(current_values[field] == values[index] for field, values in GTA_ENHANCED_PRESET_FIELDS.items())
    ]
    if len(sources) != 1:
        raise ValueError("Unsupported GTA V Enhanced source preset")
    target = GTA_ENHANCED_PRESET_ORDER.index(preset)
    if target == sources[0]:
        raise ValueError("GTA V Enhanced preset already selected")

    for section in ("graphics", "Presets"):
        sections = list(re.finditer(rf"<{section}\b[^>]*>(.*?)</{section}>", content, re.DOTALL))
        if len(sections) != 1:
            raise ValueError("Unpatchable GTA V Enhanced preset section")
        match = sections[0]
        body = match.group(1)
        for (parent, tag, attribute), values in GTA_ENHANCED_PRESET_FIELDS.items():
            if parent != section:
                continue
            fields = list(re.finditer(rf'(<{tag}\b[^>]*\b{attribute}=")([^"]*)(")', body))
            if len(fields) != 1 or fields[0].group(2) != current_values[(parent, tag, attribute)]:
                raise ValueError("Unpatchable GTA V Enhanced preset field")
            field = fields[0]
            body = body[:field.start(2)] + values[target] + body[field.end(2):]
        content = content[:match.start(1)] + body + content[match.end(1):]
    return content


def _write_gta_enhanced_xml(content: str, settings: Dict[str, Optional[str]]) -> str:
    if not settings or set(settings) - set(GTA_ENHANCED_WRITE_CODES) or any(
        value not in GTA_ENHANCED_WRITE_CODES[key] for key, value in settings.items()
    ):
        raise ValueError("Unsupported GTA V Enhanced write settings")

    root = ET.fromstring(content)
    if root.tag != "Settings":
        raise ValueError("Unexpected GTA V Enhanced XML root")

    if QUICK_PRESET in settings:
        if set(settings) != {QUICK_PRESET}:
            raise ValueError("GTA V Enhanced preset change must be atomic")
        return _write_gta_enhanced_preset_xml(content, root, settings[QUICK_PRESET])

    if RESOLUTION in settings:
        mode = root.find("./video/Windowed")
        if set(settings) != {RESOLUTION} or mode is None or mode.get("value") != "2":
            raise ValueError("GTA V Enhanced resolution requires Borderless Windowed")
    if SCREEN_MODE in settings:
        width = root.find("./video/ScreenWidth")
        height = root.find("./video/ScreenHeight")
        if (
            set(settings) != {SCREEN_MODE}
            or width is None or width.get("value") != "1920"
            or height is None or height.get("value") != "1080"
        ):
            raise ValueError("GTA V Enhanced screen mode requires 1920x1080")

    if UPSCALING in settings:
        if set(settings) not in ({UPSCALING}, {UPSCALING, UPSCALING_MODE}):
            raise ValueError("GTA V Enhanced method change must be atomic")
        frame_generation = root.find("./graphics/FrameGenType")
        if frame_generation is None or frame_generation.get("value") != "0":
            raise ValueError("GTA V Enhanced method change requires frame generation Off")
        current_method = root.find("./graphics/ResScalingType")
        current_spec = GTA_ENHANCED_SCALING_MODES.get(current_method.get("value")) if current_method is not None else None
        if current_spec is not None:
            current_mode = root.find(f"./graphics/{current_spec[0]}")
            if current_mode is None or current_mode.get("value") not in current_spec[1].values():
                raise ValueError("GTA V Enhanced source method has unknown quality or scale")
        method = GTA_ENHANCED_WRITE_CODES[UPSCALING][settings[UPSCALING]]
        if method != "0":
            mode_spec = GTA_ENHANCED_SCALING_MODES[method]
            mode_node = root.find(f"./graphics/{mode_spec[0]}")
            if mode_node is None or mode_node.get("value") not in mode_spec[1].values():
                raise ValueError("GTA V Enhanced target method has unknown quality or scale")
    mode_tag = None
    mode_codes = None
    if UPSCALING_MODE in settings:
        scaling = root.find("./graphics/ResScalingType")
        target_method = (
            GTA_ENHANCED_WRITE_CODES[UPSCALING][settings[UPSCALING]]
            if UPSCALING in settings else scaling.get("value") if scaling is not None else None
        )
        mode_spec = GTA_ENHANCED_SCALING_MODES.get(target_method)
        if mode_spec is None or settings[UPSCALING_MODE] not in mode_spec[1]:
            raise ValueError("Unsupported GTA V Enhanced upscaling mode for current method")
        frame_generation = root.find("./graphics/FrameGenType")
        if frame_generation is not None and frame_generation.get("value") != "0":
            raise ValueError("GTA V Enhanced scaling mode change requires frame generation Off")
        if target_method == "3" and frame_generation is None:
            raise ValueError("GTA V Enhanced FSR 3 quality change requires frame generation Off")
        mode_tag, mode_codes = mode_spec

    if FRAME_GENERATION in settings:
        scaling = root.find("./graphics/ResScalingType")
        quality = root.find("./graphics/fsr3Quality")
        frame_gen_mode = root.find("./graphics/fsr3FrameGenMode")
        sampling = root.find("./graphics/SamplingMode")
        if (
            set(settings) != {FRAME_GENERATION}
            or scaling is None or scaling.get("value") != "3"
            or quality is None or quality.get("value") != "2"
            or frame_gen_mode is None or frame_gen_mode.get("value") != "1"
            or sampling is None or sampling.get("value") != "0"
        ):
            raise ValueError("GTA V Enhanced frame generation requires FSR 3 Quality and inactive Sampling 1/2")

    patches = [
        (RESOLUTION, "video", "ScreenWidth", 0), (RESOLUTION, "video", "ScreenHeight", 1),
        (SCREEN_MODE, "video", "Windowed", None),
        (VSYNC, "video", "VSync", None), (FRAME_LIMIT, "video", "FrameLimit", None),
        (UPSCALING, "graphics", "ResScalingType", None),
        (FRAME_GENERATION, "graphics", "FrameGenType", None),
    ]
    if mode_tag is not None:
        patches.append((UPSCALING_MODE, "graphics", mode_tag, None))
    for key, parent, tag, component in patches:
        if key not in settings:
            continue
        node = root.find(f"./{parent}/{tag}")
        if node is None or len(root.findall(f".//{tag}")) != 1:
            raise ValueError(f"Missing or ambiguous GTA V Enhanced {tag} node")
        codes = mode_codes if key == UPSCALING_MODE else GTA_ENHANCED_WRITE_CODES[key]
        known = (code[component] for code in codes.values()) if component is not None else codes.values()
        if node.get("value") not in known:
            raise ValueError(f"Unsupported GTA V Enhanced {tag} value")
        matches = list(re.finditer(rf'(<{tag}\b[^>]*\bvalue=")([^"]*)(")', content))
        if len(matches) != 1 or matches[0].group(2) != node.get("value"):
            raise ValueError(f"Unpatchable GTA V Enhanced {tag} node")
        match = matches[0]
        replacement = codes[settings[key]]
        content = content[:match.start(2)] + (replacement[component] if component is not None else replacement) + content[match.end(2):]
    return content


def _write_gta_enhanced_settings(
    config_files: List[Dict[str, Any]], settings: Dict[str, str]
) -> List[Dict[str, str]]:
    config_file = config_files[0]
    path = Path(config_file["expanded_path"])
    try:
        original = path.read_bytes()
        content = original.decode("utf-8")
        if content != config_file["content"]:
            raise ValueError("GTA V Enhanced config changed since validation")
        patched = _write_gta_enhanced_xml(content, settings)
        if patched == content:
            raise ValueError("GTA V Enhanced write would not change config")
        atomic_write_bytes(path, patched.encode("utf-8"))
        return [{"path": str(path), "status": "ok", "detail": "GTA V Enhanced settings written"}]
    except (OSError, UnicodeError, ValueError, ET.ParseError) as exc:
        return [{"path": str(path), "status": "error", "detail": str(exc)}]


# ── Registry JSON Writer ────────────────────────────────────────────

def _write_registry_json(
    content: str, settings: Dict[str, Optional[str]]
) -> str:
    """Patch registry-based JSON config (HZD, Shadow of TR)."""
    try:
        data = json.loads(content)
    except (json.JSONDecodeError, ValueError):
        return content

    gfx = data.get("Graphics", data)

    # Resolution
    val = settings.get(RESOLUTION)
    if val and "x" in val:
        w, h = val.split("x", 1)
        for k in ("FullscreenWidth", "ResolutionWidth", "WindowWidth", "UserWindowWidth"):
            if k in gfx:
                gfx[k] = int(w.strip())
        for k in ("FullscreenHeight", "ResolutionHeight", "WindowHeight", "UserWindowHeight"):
            if k in gfx:
                gfx[k] = int(h.strip())

    # Screen Mode
    val = settings.get(SCREEN_MODE)
    if val is not None and "Fullscreen" in gfx:
        if val == "Windowed":
            gfx["Fullscreen"] = 0
            if "ExclusiveFullscreen" in gfx:
                gfx["ExclusiveFullscreen"] = 0
        else:
            gfx["Fullscreen"] = 1
            if "ExclusiveFullscreen" in gfx:
                gfx["ExclusiveFullscreen"] = 1 if val == "Exclusive Fullscreen" else 0

    # VSync
    val = settings.get(VSYNC)
    if val is not None and "VSync" in gfx:
        gfx["VSync"] = 1 if val == "On" else 0

    # Frame Limit
    val = settings.get(FRAME_LIMIT)
    if val is not None and "DynamicResolutionTargetFPS" in gfx:
        if val == "Unlimited":
            gfx["DynamicResolutionTargetFPS"] = 0
        else:
            try:
                gfx["DynamicResolutionTargetFPS"] = int(val.replace(" FPS", ""))
            except ValueError:
                pass
    elif val is not None and "ForceHalfRefreshRate" in gfx:
        gfx["ForceHalfRefreshRate"] = 1 if val == "Half Refresh Rate" else 0
    elif val is not None and "VSyncInterval" in gfx:
        gfx["VSyncInterval"] = 2 if val == "Half Refresh Rate" else 1

    # Dynamic Resolution
    val = settings.get(DYNAMIC_RESOLUTION)
    if val is not None and "DynamicResolutionTargetFPS" in gfx:
        if val == "Off":
            gfx["DynamicResolutionTargetFPS"] = 0
        elif val == "On":
            gfx["DynamicResolutionTargetFPS"] = 60
        else:
            m_dr = re.search(r"(\d+)\s*FPS", val)
            if m_dr:
                gfx["DynamicResolutionTargetFPS"] = int(m_dr.group(1))

    # Upscaling
    val = settings.get(UPSCALING)
    mode = settings.get(UPSCALING_MODE)
    if "UpscaleMethod" in gfx or "UpscaleQuality" in gfx:
        if val is not None and "UpscaleMethod" in gfx:
            method_map = {"Off": 0, "DLSS": 1, "PICO": 1, "FSR": 2, "CAS": 3, "XeSS": 4}
            for k, v in method_map.items():
                if k in val:
                    gfx["UpscaleMethod"] = v
                    break
        if mode is not None and "UpscaleQuality" in gfx:
            quality_map = {"Ultra Performance": 0, "Performance": 1, "Balanced": 2, "Quality": 3, "Dynamic": 3, "Ultra Quality": 4}
            if mode in quality_map:
                gfx["UpscaleQuality"] = quality_map[mode]
    elif "SSAAMethod" in gfx:
        # Glacier 2 (007 First Light): SSAAMethod (0=Off, 1=DLSS, 2=FSR, 3=XeSS)
        glacier_methods = {"Off": 0, "DLSS": 1, "FSR": 2, "XeSS": 3}
        glacier_dlss_q = {"Quality": 0, "Balanced": 1, "Performance": 2, "Ultra Performance": 3, "DLAA": 4}
        glacier_fsr_q = {"Native AA": 0, "Quality": 1, "Balanced": 2, "Performance": 3, "Ultra Performance": 4}
        cur_m = {0: "Off", 1: "DLSS", 2: "FSR", 3: "XeSS"}.get(gfx.get("SSAAMethod", 0), "Off")
        target_m = val if val is not None else cur_m
        if target_m in glacier_methods:
            gfx["SSAAMethod"] = glacier_methods[target_m]
        if target_m == "DLSS" and "DLSSQuality" in gfx and mode in glacier_dlss_q:
            gfx["DLSSQuality"] = glacier_dlss_q[mode]
        elif target_m == "FSR" and "FSRResolution" in gfx and mode in glacier_fsr_q:
            gfx["FSRResolution"] = glacier_fsr_q[mode]
    elif any(k in gfx for k in ("XESS", "DLSS", "CAS")):
        xess_mode_map = {"Performance": 1, "Balanced": 2, "Quality": 3, "Ultra Quality": 4}
        dlss_mode_map = {"Performance": 1, "Balanced": 2, "Quality": 3, "Ultra Performance": 4}
        if gfx.get("XESS", 0) != 0:
            current_method = "XeSS"
        elif gfx.get("DLSS", 0) != 0:
            current_method = "DLSS"
        elif gfx.get("CAS", 0) != 0:
            current_method = "CAS"
        else:
            current_method = "Off"
        target_method = val if val is not None else current_method
        if target_method == "Off":
            for k in ("XESS", "DLSS", "CAS"):
                if k in gfx:
                    gfx[k] = 0
        elif "XeSS" in target_method:
            if "DLSS" in gfx:
                gfx["DLSS"] = 0
            if "CAS" in gfx:
                gfx["CAS"] = 0
            if "XESS" in gfx:
                if mode in xess_mode_map:
                    gfx["XESS"] = xess_mode_map[mode]
                elif gfx["XESS"] == 0:
                    gfx["XESS"] = 3
        elif "DLSS" in target_method:
            if "XESS" in gfx:
                gfx["XESS"] = 0
            if "CAS" in gfx:
                gfx["CAS"] = 0
            if "DLSS" in gfx:
                if mode in dlss_mode_map:
                    gfx["DLSS"] = dlss_mode_map[mode]
                elif gfx["DLSS"] == 0:
                    gfx["DLSS"] = 3
        elif "CAS" in target_method:
            if "XESS" in gfx:
                gfx["XESS"] = 0
            if "DLSS" in gfx:
                gfx["DLSS"] = 0
            if "CAS" in gfx:
                gfx["CAS"] = 1

    # Frame Generation
    val = settings.get(FRAME_GENERATION)
    if val is not None:
        if "DLSSFrameGen" in gfx or "FSRFrameGen" in gfx:
            if val == "FSR Frame Gen":
                if "FSRFrameGen" in gfx:
                    gfx["FSRFrameGen"] = 1
                if "DLSSFrameGen" in gfx:
                    gfx["DLSSFrameGen"] = 0
            elif val == "DLSS Frame Gen":
                if "DLSSFrameGen" in gfx:
                    gfx["DLSSFrameGen"] = 1
                if "FSRFrameGen" in gfx:
                    gfx["FSRFrameGen"] = 0
            else:
                if "DLSSFrameGen" in gfx:
                    gfx["DLSSFrameGen"] = 0
                if "FSRFrameGen" in gfx:
                    gfx["FSRFrameGen"] = 0
        else:
            if "FrameGen" in gfx:
                gfx["FrameGen"] = 0 if val == "Off" else 1
            if "DLSSG" in gfx and "FrameGen" not in gfx:
                gfx["DLSSG"] = 0 if val == "Off" else 1
            elif "DLSSG" in gfx and val == "Off":
                gfx["DLSSG"] = 0

    # Quick Preset
    val = settings.get(QUICK_PRESET)
    if val is not None and "QualityProfile" in gfx:
        qp_map = {"Minimum": 0, "Low": 1, "Medium": 2, "High": 3, "Ultra": 4}
        if val in qp_map:
            gfx["QualityProfile"] = qp_map[val]

    return json.dumps(data, indent=2, ensure_ascii=False)


# ── CS2 Writer ──────────────────────────────────────────────────────

def _write_cs2_video(
    content: str, settings: Dict[str, Optional[str]]
) -> str:
    """Patch CS2 cs2_video.txt with new settings."""
    result = content

    # Resolution
    val = settings.get(RESOLUTION)
    if val and "x" in val:
        w, h = val.split("x", 1)
        result = _replace_valve_kv_value(result, "setting.defaultres", w.strip())
        result = _replace_valve_kv_value(result, "setting.defaultresheight", h.strip())

    # Screen Mode
    val = settings.get(SCREEN_MODE)
    if val is not None:
        if val == "Fullscreen":
            result = _replace_valve_kv_value(result, "setting.fullscreen", "1")
            result = _replace_valve_kv_value(result, "setting.nowindowborder", "0")
        elif val == "Borderless Windowed":
            result = _replace_valve_kv_value(result, "setting.fullscreen", "0")
            result = _replace_valve_kv_value(result, "setting.nowindowborder", "1")
        else:
            result = _replace_valve_kv_value(result, "setting.fullscreen", "0")
            result = _replace_valve_kv_value(result, "setting.nowindowborder", "0")

    # VSync
    val = settings.get(VSYNC)
    if val is not None:
        vs_val = "1" if val == "On" else "0"
        result = _replace_valve_kv_value(result, "setting.mat_vsync", vs_val)
        result = _replace_valve_kv_value(result, "setting.mat_vsync_mode", vs_val)

    # Upscaling
    method = settings.get(UPSCALING)
    mode = settings.get(UPSCALING_MODE)
    mode_map = {"Ultra Quality": "1", "Quality": "2", "Balanced": "3", "Performance": "4"}
    if method == "Off":
        result = _replace_valve_kv_value(result, "setting.videocfg_fsr_detail", "0")
    elif method == "FSR" or mode is not None:
        result = _replace_valve_kv_value(
            result,
            "setting.videocfg_fsr_detail",
            mode_map.get(mode or "", "1"),
        )

    return result


def _write_dota2_video(
    content: str, settings: Dict[str, Optional[str]]
) -> str:
    """Patch Dota 2 video.txt with new settings."""
    return _write_cs2_video(content, settings)


def _set_idtech_cvar(content: str, key: str, value: str) -> str:
    nl = "\r\n" if "\r\n" in content else "\n"
    pattern = re.compile(rf'(?m)^(\s*{re.escape(key)}\s+)(?:"[^"]*"|\S+)')
    if pattern.search(content):
        return pattern.sub(lambda m: f'{m.group(1)}"{value}"', content)
    suffix = "" if content.endswith(("\n", "\r")) else nl
    return f'{content}{suffix}{key} "{value}"{nl}'


def _write_doom_dark_ages(
    content: str, settings: Dict[str, Optional[str]]
) -> str:
    """Patch DOOM: The Dark Ages DOOMTheDarkAgesConfig.local with new settings."""
    from .settings_parser import (
        DOOM_DLSS_MODES,
        DOOM_FSR_MODES,
        DOOM_XESS_MODES,
        _parse_doom_dark_ages,
    )

    result = content

    val = settings.get(RESOLUTION)
    if val and "x" in val:
        w, h = val.split("x", 1)
        result = _set_idtech_cvar(result, "r_windowWidth", w.strip())
        result = _set_idtech_cvar(result, "r_windowHeight", h.strip())
        result = _set_idtech_cvar(result, "r_initialModeWidth", w.strip())
        result = _set_idtech_cvar(result, "r_initialModeHeight", h.strip())

    val = settings.get(SCREEN_MODE)
    if val is not None:
        fs_map = {"Windowed": "0", "Fullscreen": "1", "Borderless Windowed": "2"}
        if val in fs_map:
            result = _set_idtech_cvar(result, "r_fullscreen", fs_map[val])

    val = settings.get(VSYNC)
    if val is not None:
        si_map = {"Off": "0", "On": "1", "Triple Buffered": "2", "Adaptive": "-1"}
        if val in si_map:
            result = _set_idtech_cvar(result, "r_swapInterval", si_map[val])

    val = settings.get(FRAME_LIMIT)
    if val is not None:
        if val == "Unlimited":
            result = _set_idtech_cvar(result, "com_adaptiveTickMaxHz", "1000")
        else:
            try:
                hz = int(float(val.replace(" FPS", "")))
                result = _set_idtech_cvar(result, "com_adaptiveTickMaxHz", str(hz))
            except ValueError:
                pass

    val = settings.get(DYNAMIC_RESOLUTION)
    if val is not None:
        result = _set_idtech_cvar(result, "rs_enable", "1" if val == "On" else "0")

    val = settings.get(UPSCALING)
    mode = settings.get(UPSCALING_MODE)
    if val is not None or mode is not None:
        parsed_now = _parse_doom_dark_ages(content)
        target_method = val if val is not None else (parsed_now.get(UPSCALING) or "TAA")
        target_mode = mode if mode is not None else (parsed_now.get(UPSCALING_MODE) or "Quality")
        if target_method == "XeSS":
            rev_xess = {v: k for k, v in DOOM_XESS_MODES.items()}
            result = _set_idtech_cvar(result, "r_xessEnabled", "1")
            result = _set_idtech_cvar(result, "r_streamlineDLSS", "0")
            result = _set_idtech_cvar(result, "r_upscaler", "XeSS")
            result = _set_idtech_cvar(result, "r_xessQuality", rev_xess.get(target_mode, "5"))
        elif target_method == "DLSS":
            rev_dlss = {v: k for k, v in DOOM_DLSS_MODES.items()}
            result = _set_idtech_cvar(result, "r_xessEnabled", "0")
            result = _set_idtech_cvar(result, "r_streamlineDLSS", "1")
            result = _set_idtech_cvar(result, "r_upscaler", "DLSS")
            result = _set_idtech_cvar(result, "r_dlssQuality", rev_dlss.get(target_mode, "2"))
        elif target_method == "FSR":
            rev_fsr = {v: k for k, v in DOOM_FSR_MODES.items()}
            result = _set_idtech_cvar(result, "r_xessEnabled", "0")
            result = _set_idtech_cvar(result, "r_streamlineDLSS", "0")
            result = _set_idtech_cvar(result, "r_upscaler", "FSR")
            result = _set_idtech_cvar(result, "r_amdfsrQuality", rev_fsr.get(target_mode, "1"))
        else:
            result = _set_idtech_cvar(result, "r_xessEnabled", "0")
            result = _set_idtech_cvar(result, "r_streamlineDLSS", "0")
            result = _set_idtech_cvar(result, "r_upscaler", "TAA")

    val = settings.get(FRAME_GENERATION)
    if val is not None:
        if val == "FSR Frame Gen":
            result = _set_idtech_cvar(result, "r_amdffxFGMode", "1")
            result = _set_idtech_cvar(result, "r_streamlineDLSSGMode", "0")
        elif val == "DLSS Frame Gen":
            result = _set_idtech_cvar(result, "r_amdffxFGMode", "0")
            result = _set_idtech_cvar(result, "r_streamlineDLSSGMode", "1")
        else:
            result = _set_idtech_cvar(result, "r_amdffxFGMode", "0")
            result = _set_idtech_cvar(result, "r_streamlineDLSSGMode", "0")

    return result


def _write_crimson_desert_xml(
    content: str, settings: Dict[str, Optional[str]]
) -> str:
    """Patch Crimson Desert user_engine_option_save.xml with new settings."""
    result = content

    val = settings.get(RESOLUTION)
    if val and "x" in val:
        w, h = val.split("x", 1)
        for k in ("ResolutionWidth", "width"):
            result = _replace_xml_option(result, k, w.strip())
            result = _replace_xml_attr(result, "resolution", k, w.strip())
            result = _replace_xml_attr(result, "EngineOption", k, w.strip())
        for k in ("ResolutionHeight", "height"):
            result = _replace_xml_option(result, k, h.strip())
            result = _replace_xml_attr(result, "resolution", k, h.strip())
            result = _replace_xml_attr(result, "EngineOption", k, h.strip())

    val = settings.get(SCREEN_MODE)
    if val is not None:
        for k in ("ScreenMode", "screenMode", "windowMode"):
            result = _replace_xml_option(result, k, val)
            result = _replace_xml_attr(result, "EngineOption", k, val)

    val = settings.get(VSYNC)
    if val is not None:
        for k in ("VSync", "vsync"):
            result = _replace_xml_option(result, k, "1" if val == "On" else "0")
            result = _replace_xml_attr(result, "EngineOption", k, "1" if val == "On" else "0")

    val = settings.get(UPSCALING)
    if val is not None:
        for k in ("Upscaling", "upscaler"):
            result = _replace_xml_option(result, k, val)
            result = _replace_xml_attr(result, "EngineOption", k, val)

    mode = settings.get(UPSCALING_MODE)
    if mode is not None:
        for k in ("UpscalingMode", "upscaleQuality"):
            result = _replace_xml_option(result, k, mode)
            result = _replace_xml_attr(result, "EngineOption", k, mode)

    val = settings.get(FRAME_GENERATION)
    if val is not None:
        for k in ("FrameGeneration", "frameGen"):
            result = _replace_xml_option(result, k, "1" if val == "On" else "0")
            result = _replace_xml_attr(result, "EngineOption", k, "1" if val == "On" else "0")

    val = settings.get(QUICK_PRESET)
    if val is not None:
        for k in ("QuickPreset", "preset", "GraphicPreset"):
            result = _replace_xml_option(result, k, val)
            result = _replace_xml_attr(result, "EngineOption", k, val)

    return result


# ── Street Fighter 6 INI Writer ─────────────────────────────────────

def _write_sf6_ini(
    content: str, settings: Dict[str, Optional[str]]
) -> str:
    """Patch Street Fighter 6 RE Engine config.ini with new settings."""
    result = content
    kv = _parse_ini_kv(result)

    # Resolution — match against DisplayModeN_Width / DisplayModeN_Height if available,
    # or update the active FullScreenDisplayMode's dimensions when not in the table.
    val = settings.get(RESOLUTION)
    if val and "x" in val:
        w, h = [part.strip() for part in val.split("x", 1)]
        matched_idx: Optional[str] = None
        for key, k_val in kv.items():
            m = re.match(r"^DisplayMode(\d+)_Width$", key)
            if m and k_val == w:
                idx = m.group(1)
                if kv.get(f"DisplayMode{idx}_Height") == h:
                    matched_idx = idx
        if matched_idx is not None:
            result = _replace_ini_value(result, "FullScreenDisplayMode", matched_idx)
        else:
            cur_idx = kv.get("FullScreenDisplayMode", "0")
            result = _replace_ini_value(result, f"DisplayMode{cur_idx}_Width", w)
            result = _replace_ini_value(result, f"DisplayMode{cur_idx}_Height", h)

    # Screen Mode
    val = settings.get(SCREEN_MODE)
    if val is not None:
        if val == "Fullscreen":
            result = _replace_ini_value(result, "FullScreenMode", "true")
            result = _replace_ini_value(result, "WindowMode", "Normal")
        elif val == "Borderless Windowed":
            result = _replace_ini_value(result, "FullScreenMode", "false")
            result = _replace_ini_value(result, "WindowMode", "Borderless")
        elif val == "Windowed":
            result = _replace_ini_value(result, "FullScreenMode", "false")
            result = _replace_ini_value(result, "WindowMode", "Normal")

    # VSync
    val = settings.get(VSYNC)
    if val is not None:
        result = _replace_ini_value(result, "VSync", "True" if val == "On" else "False")

    # Frame Limit
    val = settings.get(FRAME_LIMIT)
    if val is not None:
        if val == "Unlimited":
            result = _replace_ini_value(result, "MaxFramerate", "0")
        else:
            try:
                fps = int(float(val.replace(" FPS", "")))
                result = _replace_ini_value(result, "MaxFramerate", str(fps))
            except ValueError:
                pass

    # Upscaling
    val = settings.get(UPSCALING)
    if val is not None:
        result = _replace_ini_value(
            result, "UpscaleType", "None" if val in ("Off", "None") else val
        )

    # Quick Preset
    val = settings.get(QUICK_PRESET)
    if val is not None and val not in ("N/A", "—"):
        result = _replace_ini_value(result, "GlobalSettings", val)

    return result


# ── Main Dispatcher ─────────────────────────────────────────────────

def _detect_parser_type(game_name: str, config_files: List[Dict[str, Any]]) -> str:
    """Detect which parser type a game uses, returning a type string.

    Returns one of: ``"cyberpunk"``, ``"black_myth"``, ``"unreal_ini"``,
    ``"forza_xml"``, ``"gta_enhanced_xml"``, ``"registry_json"``, ``"cs2"``, ``"unknown"``.
    """
    name_lower = game_name.lower()

    if "grand theft auto v enhanced" in name_lower:
        return "gta_enhanced_xml"
    if "cyberpunk" in name_lower:
        return "cyberpunk"
    if "black myth" in name_lower or "wukong" in name_lower:
        return "black_myth_benchmark" if "benchmark" in name_lower else "black_myth"
    if "counter-strike" in name_lower or "cs2" in name_lower:
        return "cs2"
    if "forza" in name_lower:
        return "forza_xml"
    if "f1" in name_lower and "25" in name_lower:
        return "f1_xml"
    if "street fighter 6" in name_lower:
        # Read-only: SF6 has a dedicated parser but no writer; its INI is not
        # an Unreal GameUserSettings file.
        return "unknown"
    if "clair obscur" in name_lower or "expedition 33" in name_lower:
        # Read-only: Expedition 33's GameUserSettings.ini genuinely does
        # contain ResolutionSizeX/FullscreenMode, so without this explicit
        # guard it would fall through to the generic "unreal_ini" sniff below
        # and _write_unreal_ini() would actually be invoked on it. That would
        # be unsafe: _parse_expedition_33() reads quick_preset from the
        # sg.*Quality keys, but _write_unreal_ini() only ever patches
        # GPUConfigPreset for quick_preset writes - a pre-existing read/write
        # field mismatch that was never exercised because nothing called this
        # path for this title before. Treat it the same as SF6 until a real,
        # verified writer for this format is built.
        return "unknown"

    readable = [c for c in config_files if c.get("content") and c.get("found")]

    for cfg in readable:
        if cfg.get("type") == "registry":
            return "registry_json"

    for cfg in readable:
        content = cfg.get("content", "")
        if "ResolutionSizeX" in content or "FullscreenMode" in content:
            return "unreal_ini"

    # No guessing from file extensions: a wrong writer (e.g. any ``.xml`` sent
    # to the Forza writer, any ``.ini`` to the Unreal writer) could corrupt a
    # file it does not understand.  Unknown formats are simply not written.
    return "unknown"


def write_settings(
    game_name: str,
    config_files: List[Dict[str, Any]],
    settings: Dict[str, Optional[str]],
) -> List[Dict[str, str]]:
    """Write modified settings back to config files on disk.

    Parameters
    ----------
    game_name:
        The name of the game.
    config_files:
        The list of config file dicts (with ``expanded_path``, ``content``,
        ``found``, etc.) — same format as what the exporter produces.
    settings:
        Dict of the 9 key settings with their new values.
        Only settings with non-None values will be written.

    Returns
    -------
    list
        A list of dicts ``{"path": ..., "status": "ok"|"skipped"|"error", "detail": ...}``
        reporting what was written.
    """
    # Filter out None values — only write explicitly-set settings
    to_write = {k: v for k, v in settings.items() if v is not None}
    if not to_write:
        return []

    results: List[Dict[str, str]] = []
    readable = [c for c in config_files if c.get("content") and c.get("found")]

    # P1: profile-first dispatch (GSAA_P1_handoff.md §4.2) — try a migrated
    # game's profile.writer_fn before falling back to the legacy dispatch
    # below. find_profile() does an exact (case-insensitive) title match so a
    # profile can never accidentally hijack a different, not-yet-migrated
    # variant (e.g. "... Benchmark Tool").
    from . import profile_dispatch

    profile = profile_dispatch.find_profile(game_name)
    if profile is not None and profile.writer_fn:
        main_file = profile.files.get("main")
        if main_file is not None:
            main_is_registry = main_file.codec == "registry"
            main_name = Path(main_file.path).name.casefold()
            for cfg in readable:
                cfg_is_registry = cfg.get("type") == "registry"
                if cfg_is_registry:
                    # Registry-type config_files entries (see
                    # config_exporter._read_registry_key) never carry an
                    # "expanded_path" key — only type/registry_path/found/
                    # content/error. Match against the profile's declared
                    # registry path instead of a filesystem name, and only
                    # when the profile's main file is itself registry-backed.
                    if not main_is_registry:
                        continue
                    reg_path = cfg.get("registry_path") or ""
                    if reg_path.replace("/", "\\").rstrip("\\").casefold() != str(main_file.path).replace("/", "\\").rstrip("\\").casefold():
                        continue
                    path = reg_path
                else:
                    expanded_path = cfg.get("expanded_path")
                    if not expanded_path or Path(expanded_path).name.casefold() != main_name:
                        continue
                    path = expanded_path
                try:
                    new_content = profile.write(cfg["content"], to_write)
                    if cfg_is_registry:
                        # Route to the guarded registry writer (registry_io)
                        # instead of _safe_write(), which is a plain filesystem
                        # write and would corrupt/no-op on a registry path.
                        changes = registry_io.diff_changes(cfg["content"], new_content)
                        written = registry_io.write_changes(path, changes, registry_io.default_backend())
                        detail = profile.write_detail or f"{profile.id} registry settings written ({len(written)} value(s))"
                    else:
                        _safe_write(path, new_content)
                        detail = profile.write_detail or f"{profile.id} settings written"
                    results.append({"path": path, "status": "ok", "detail": detail})
                    results.extend(profile.write_side_effects(config_files, to_write))
                except Exception as e:
                    results.append({"path": path, "status": "error", "detail": str(e)})
                return results
            results.append({"path": "", "status": "skipped", "detail": f"No {main_name} found"})
            return results

    parser_type = _detect_parser_type(game_name, config_files)

    if parser_type == "cyberpunk":
        for cfg in readable:
            path = cfg["expanded_path"]
            if "UserSettings" in path:
                try:
                    new_content = _write_cyberpunk(cfg["content"], to_write)
                    _safe_write(path, new_content)
                    results.append({"path": path, "status": "ok", "detail": "Cyberpunk settings written"})
                except Exception as e:
                    results.append({"path": path, "status": "error", "detail": str(e)})
                break
        else:
            results.append({"path": "", "status": "skipped", "detail": "No UserSettings.json found"})

    elif parser_type == "gta_enhanced_xml":
        results.append({"path": "", "status": "skipped", "detail": "GTA V Enhanced requires guarded Apply"})

    elif parser_type in {"black_myth", "black_myth_benchmark"}:
        for cfg in readable:
            path = cfg["expanded_path"]
            if Path(path).name.casefold() == "gameusersettings.ini":
                try:
                    new_content = _write_black_myth_ini(
                        cfg["content"], to_write,
                        benchmark=parser_type == "black_myth_benchmark",
                    )
                    _safe_write(path, new_content)
                    results.append({"path": path, "status": "ok", "detail": "Black Myth settings written"})
                except Exception as e:
                    results.append({"path": path, "status": "error", "detail": str(e)})
                break
        else:
            results.append({"path": "", "status": "skipped", "detail": "No GameUserSettings.ini found"})

    elif parser_type == "unreal_ini":
        for cfg in readable:
            path = cfg["expanded_path"]
            content = cfg["content"]
            if "ResolutionSizeX" in content or "FullscreenMode" in content or "GameUserSettings" in path:
                try:
                    new_content = _write_unreal_ini(content, to_write)
                    _safe_write(path, new_content)
                    results.append({"path": path, "status": "ok", "detail": "Unreal INI settings written"})
                except Exception as e:
                    results.append({"path": path, "status": "error", "detail": str(e)})
                break
        else:
            results.append({"path": "", "status": "skipped", "detail": "No GameUserSettings.ini found"})

    elif parser_type == "forza_xml":
        for cfg in readable:
            path = cfg["expanded_path"]
            if "UserConfigSelections" in path or "ConfigSelections" in path or path.endswith(".xml"):
                try:
                    new_content = _write_forza_xml(cfg["content"], to_write)
                    _safe_write(path, new_content)
                    results.append({"path": path, "status": "ok", "detail": "Forza XML settings written"})
                    if SCREEN_MODE in to_write:
                        fullscreen_value = bytes([1 if to_write[SCREEN_MODE] == "Fullscreen" else 0])
                        for auxiliary_path in forza_auxiliary_paths(config_files):
                            atomic_write_bytes(auxiliary_path, fullscreen_value)
                            results.append({"path": auxiliary_path, "status": "ok", "detail": "Forza fullscreen choice written"})
                except Exception as e:
                    results.append({"path": path, "status": "error", "detail": str(e)})
                break

    elif parser_type == "f1_xml":
        for cfg in readable:
            path = cfg["expanded_path"]
            if path.endswith(".xml") or "hardware_settings_config" in path:
                try:
                    new_content = _write_f1_xml(cfg["content"], to_write)
                    _safe_write(path, new_content)
                    results.append({"path": path, "status": "ok", "detail": "F1 25 XML settings written"})
                except Exception as e:
                    results.append({"path": path, "status": "error", "detail": str(e)})
                break
        else:
            results.append({"path": "", "status": "skipped", "detail": "No F1 hardware settings XML found"})

    elif parser_type == "registry_json":
        for cfg in readable:
            if cfg.get("type") == "registry":
                path = cfg.get("registry_path") or cfg.get("expanded_path", "")
                try:
                    new_content = _write_registry_json(cfg["content"], to_write)
                    changes = registry_io.diff_changes(cfg["content"], new_content)
                    written = registry_io.write_changes(path, changes, registry_io.default_backend())
                    results.append({
                        "path": path, "status": "ok",
                        "detail": f"Registry settings written ({len(written)} value(s))",
                    })
                except Exception as e:
                    results.append({"path": path, "status": "error", "detail": str(e)})
                break

    elif parser_type == "cs2":
        for cfg in readable:
            path = cfg["expanded_path"]
            if "cs2_video" in path.lower():
                try:
                    new_content = _write_cs2_video(cfg["content"], to_write)
                    _safe_write(path, new_content)
                    results.append({"path": path, "status": "ok", "detail": "CS2 video settings written"})
                except Exception as e:
                    results.append({"path": path, "status": "error", "detail": str(e)})
                break

    else:
        results.append({"path": "", "status": "skipped", "detail": f"Unknown parser type for '{game_name}'"})

    return results
