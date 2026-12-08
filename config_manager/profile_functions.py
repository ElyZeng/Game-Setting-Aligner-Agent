"""Registers the named functions that game profiles reference by name
(``parser_fn`` / ``writer_fn`` / ``map_fn`` / ``preset_fn``).

Importing this module has the side effect of populating
``config_manager.function_registry``. ``profiles.loader`` imports it before
validating any profile so a profile that names an unregistered function fails
fast (at load time, not at first use) — see the "profile 寫錯時要在啟動和測試時
就失敗" requirement in the P1 handoff.

P1 step 1 (Black Myth: Wukong migration): the profile does not yet decompose
Black Myth's fields into per-setting ``key``/``map`` entries — its resolution,
quality-level and upscaling-mode logic are too interdependent (see
``settings_parser._parse_black_myth`` / ``settings_writer._write_black_myth_ini``)
to safely split up in one pass. Instead the profile's ``parser_fn``/``writer_fn``
point at thin wrappers around those *existing* functions below, so behaviour
is guaranteed byte-identical to the pre-profile code (it IS the pre-profile
code) — only the profile's ``match``/``verified``/``anticheat``/``fingerprint``
metadata is new. Decomposing the Black Myth logic into pure declarative
fields is left for a follow-up pass once the loader/dispatch plumbing is
proven out.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from . import function_registry as _registry


def _black_myth_parse(content: str) -> Dict[str, Optional[str]]:
    from .settings_parser import _parse_black_myth

    return _parse_black_myth(content, benchmark=False)


def _black_myth_write(content: str, settings: Dict[str, Optional[str]]) -> str:
    from .settings_writer import _write_black_myth_ini

    return _write_black_myth_ini(content, settings, benchmark=False)


def _black_myth_benchmark_parse(content: str) -> Dict[str, Optional[str]]:
    from .settings_parser import _parse_black_myth

    return _parse_black_myth(content, benchmark=True)


def _black_myth_benchmark_write(content: str, settings: Dict[str, Optional[str]]) -> str:
    from .settings_writer import _write_black_myth_ini

    return _write_black_myth_ini(content, settings, benchmark=True)


def _f1_25_parse(content: str) -> Dict[str, Optional[str]]:
    from .settings_parser import _parse_f1_xml

    return _parse_f1_xml(content)


def _f1_25_write(content: str, settings: Dict[str, Optional[str]]) -> str:
    from .settings_writer import _write_f1_xml

    return _write_f1_xml(content, settings)


def _cs2_parse(config_files: Any) -> Dict[str, Optional[str]]:
    """Note: receives the *full* config-file list (``parse_mode:
    "multi_file"``), not a single file's content — CS2's settings are split
    across ``cs2_video.txt`` (resolution/vsync/upscaling) and a separate
    convars file (``fps_max`` for frame_limit), see
    ``settings_parser._parse_cs2`` and the CS2 profile's ``_parser_fn_note``.
    """
    from .settings_parser import _parse_cs2

    return _parse_cs2(config_files)


def _cs2_write(content: str, settings: Dict[str, Optional[str]]) -> str:
    from .settings_writer import _write_cs2_video

    return _write_cs2_video(content, settings)


def _dota2_parse(config_files: Any) -> Dict[str, Optional[str]]:
    from .settings_parser import _parse_dota2

    return _parse_dota2(config_files)


def _dota2_write(content: str, settings: Dict[str, Optional[str]]) -> str:
    from .settings_writer import _write_dota2_video

    return _write_dota2_video(content, settings)


def _source2_convars_sidecar(config_files: Any, settings: Dict[str, Optional[str]]) -> list:
    """When frame_limit is written on a Source 2 title (CS2 / Dota 2), patch
    ``fps_max`` in any machine_convars / user_convars files in *config_files*.
    """
    from .settings_parser import FRAME_LIMIT
    from .settings_writer import _replace_valve_kv_value, _safe_write

    val = settings.get(FRAME_LIMIT)
    if val is None:
        return []
    if val == "Unlimited":
        fps_str = "0.000000"
    else:
        try:
            fps_str = f"{float(val.replace(' FPS', '')):.6f}"
        except ValueError:
            return []

    results = []
    for cfg in config_files:
        path = str(cfg.get("expanded_path") or "")
        content = cfg.get("content")
        if not path or not isinstance(content, str):
            continue
        p_low = path.lower()
        if ("machine_convars" in p_low or "user_convars" in p_low) and '"fps_max"' in content:
            patched = _replace_valve_kv_value(content, "fps_max", fps_str)
            _safe_write(path, patched)
            results.append({"path": path, "status": "ok", "detail": "Source 2 convars fps_max written"})
    return results


def _doom_dark_ages_parse(content: str) -> Dict[str, Optional[str]]:
    from .settings_parser import _parse_doom_dark_ages

    return _parse_doom_dark_ages(content)


def _doom_dark_ages_write(content: str, settings: Dict[str, Optional[str]]) -> str:
    from .settings_writer import _write_doom_dark_ages

    return _write_doom_dark_ages(content, settings)


def _crimson_desert_parse(content: str) -> Dict[str, Optional[str]]:
    from .settings_parser import _parse_crimson_desert_xml

    return _parse_crimson_desert_xml(content)


def _crimson_desert_write(content: str, settings: Dict[str, Optional[str]]) -> str:
    from .settings_writer import _write_crimson_desert_xml

    return _write_crimson_desert_xml(content, settings)


def _forza_parse(content: str) -> Dict[str, Optional[str]]:
    from .settings_parser import _parse_forza_xml

    return _parse_forza_xml(content)


def _forza_write(content: str, settings: Dict[str, Optional[str]]) -> str:
    from .settings_writer import _write_forza_xml

    return _write_forza_xml(content, settings)


def _forza_fullscreen_sidecar(config_files: Any, settings: Dict[str, Optional[str]]) -> list:
    """Mirrors the legacy write_settings() 'forza_xml' branch's sidecar
    write: when screen_mode is part of what's being written, also persist a
    single raw byte (1=Fullscreen, else 0) to the sibling 'fullscreen_choice'
    file located via settings_writer.forza_auxiliary_paths. See
    forza-horizon-6.json's _write_side_effect_fn_note for the full rationale.
    """
    from .safe_io import atomic_write_bytes
    from .settings_parser import SCREEN_MODE
    from .settings_writer import forza_auxiliary_paths

    results = []
    if SCREEN_MODE in settings:
        fullscreen_value = bytes([1 if settings[SCREEN_MODE] == "Fullscreen" else 0])
        for auxiliary_path in forza_auxiliary_paths(config_files):
            atomic_write_bytes(auxiliary_path, fullscreen_value)
            results.append({"path": auxiliary_path, "status": "ok", "detail": "Forza fullscreen choice written"})
    return results


def _cyberpunk_parse(content: str) -> Dict[str, Optional[str]]:
    from .settings_parser import _parse_cyberpunk

    return _parse_cyberpunk(content)


def _cyberpunk_write(content: str, settings: Dict[str, Optional[str]]) -> str:
    from .settings_writer import _write_cyberpunk

    return _write_cyberpunk(content, settings)


def _gta_enhanced_parse(content: str) -> Dict[str, Optional[str]]:
    """Read-only: no _gta_enhanced_write wrapper exists on purpose. See
    grand-theft-auto-v-enhanced.json's _parser_fn_note for why this profile
    does not (and must not) declare a writer_fn.
    """
    from .settings_parser import _parse_gta_enhanced_xml

    return _parse_gta_enhanced_xml(content)


def _expedition_33_parse(content: str) -> Dict[str, Optional[str]]:
    from .settings_parser import _parse_expedition_33

    return _parse_expedition_33(content)


def _expedition_33_write(content: str, settings: Dict[str, Optional[str]]) -> str:
    from .settings_writer import _write_expedition_33_ini

    return _write_expedition_33_ini(content, settings)


def _hogwarts_legacy_parse(content: str) -> Dict[str, Optional[str]]:
    from .settings_parser import _parse_hogwarts_legacy

    return _parse_hogwarts_legacy(content)


def _hogwarts_legacy_write(content: str, settings: Dict[str, Optional[str]]) -> str:
    from .settings_writer import _write_hogwarts_legacy_ini

    return _write_hogwarts_legacy_ini(content, settings)


def _hogwarts_saved_user_options_sidecar(config_files: Any, settings: Dict[str, Optional[str]]) -> list:
    """Patches the embedded GameUserSettings.ini byte array inside each
    Saved\\SaveGames\\<uid>\\SavedUserOptions.sav file alongside GameUserSettings.ini,
    so Hogwarts Legacy does not overwrite GameUserSettings.ini with stale
    per-user saved options on startup.
    """
    from pathlib import Path
    from .safe_io import atomic_write_bytes
    from .settings_writer import hogwarts_auxiliary_paths, patch_hogwarts_saved_user_options_bytes

    results = []
    for sav_path_str in hogwarts_auxiliary_paths(config_files):
        sav_path = Path(sav_path_str)
        if not sav_path.is_file():
            continue
        patched = patch_hogwarts_saved_user_options_bytes(sav_path.read_bytes(), settings)
        if patched is not None:
            atomic_write_bytes(sav_path, patched)
            results.append({"path": sav_path_str, "status": "ok", "detail": "Hogwarts Legacy SavedUserOptions.sav written"})
    return results


def _sf6_parse(content: str) -> Dict[str, Optional[str]]:
    from .settings_parser import _parse_sf6

    return _parse_sf6(content)


def _sf6_write(content: str, settings: Dict[str, Optional[str]]) -> str:
    from .settings_writer import _write_sf6_ini

    return _write_sf6_ini(content, settings)


def _registry_parse(config_files: Any) -> Dict[str, Optional[str]]:
    """Shared multi_file parser_fn for the registry-based titles (Horizon Zero
    Dawn (TM) Remastered, Shadow of the Tomb Raider). Receives the *full*
    config-file list (``parse_mode: "multi_file"``, the CS2 mechanism) and
    filters it for the one entry with ``type == "registry"`` itself, mirroring
    _cs2_parse's established pattern - extract_key_settings()'s filename-based
    _content_for() helper has no registry-path-shaped candidate to match
    against, so this bypasses it entirely, same as CS2 does for its split
    files. Read-only: no writer wrapper exists on purpose - see
    horizon-zero-dawn-remastered.json / shadow-of-the-tomb-raider.json's
    _parser_fn_note for the full rationale (an unguarded ``cfg["expanded_path"]``
    bracket access in settings_writer.write_settings()'s profile-first write
    dispatch would KeyError against config_exporter._read_registry_key()-shaped
    production entries, which never set expanded_path at all).

    NOTE: does not pass a ``game_hint`` into _parse_registry_json (stays "",
    i.e. the shared/generic enum mappings) - see _death_stranding_2_registry_parse
    below for why Death Stranding 2 needs its own wrapper instead of reusing
    this one.
    """
    from .settings_parser import _empty_result, _parse_registry_json

    for cfg in config_files:
        if cfg.get("type") == "registry" and cfg.get("content"):
            return _parse_registry_json(cfg["content"])
    return _empty_result()


def _registry_write(content: str, settings: Dict[str, Optional[str]]) -> str:
    """Shared registry-JSON writer_fn wrapping settings_writer._write_registry_json."""
    from .settings_writer import _write_registry_json

    return _write_registry_json(content, settings)


def _death_stranding_2_registry_parse(config_files: Any) -> Dict[str, Optional[str]]:
    """Death Stranding 2's own multi_file parser_fn - same registry-JSON shape
    and dispatch logic as _registry_parse above, but passes
    ``game_hint="death stranding 2"`` into _parse_registry_json so its
    DS2-specific screen_mode/UpscaleMethod/UpscaleQuality overrides kick in
    (see _parse_registry_json's is_ds2 branch and validation-evidence/
    20 - Death Stranding 2/COLLECT.txt round 2/3 for the live in-game evidence
    that the shared HZD/SotTR enum mislabels this title's values). Kept as a
    separate function/registry id from _registry_parse rather than adding a
    game_hint parameter to the shared one, so HZD/SotTR's behavior (never
    live-validated for these same fields, per their own COLLECT.txt logs, so
    deliberately left untouched) cannot be affected by this change at all.
    """
    from .settings_parser import _empty_result, _parse_registry_json

    for cfg in config_files:
        if cfg.get("type") == "registry" and cfg.get("content"):
            return _parse_registry_json(cfg["content"], game_hint="death stranding 2")
    return _empty_result()


def register_all() -> None:
    _registry.register("parser_fn", "black_myth_parse", _black_myth_parse)
    _registry.register("writer_fn", "black_myth_write", _black_myth_write)
    _registry.register("parser_fn", "black_myth_benchmark_parse", _black_myth_benchmark_parse)
    _registry.register("writer_fn", "black_myth_benchmark_write", _black_myth_benchmark_write)
    _registry.register("parser_fn", "f1_25_parse", _f1_25_parse)
    _registry.register("writer_fn", "f1_25_write", _f1_25_write)
    _registry.register("parser_fn", "cs2_parse", _cs2_parse)
    _registry.register("writer_fn", "cs2_write", _cs2_write)
    _registry.register("parser_fn", "dota2_parse", _dota2_parse)
    _registry.register("writer_fn", "dota2_write", _dota2_write)
    _registry.register("write_side_effect_fn", "source2_convars_sidecar", _source2_convars_sidecar)
    _registry.register("parser_fn", "doom_dark_ages_parse", _doom_dark_ages_parse)
    _registry.register("writer_fn", "doom_dark_ages_write", _doom_dark_ages_write)
    _registry.register("parser_fn", "crimson_desert_parse", _crimson_desert_parse)
    _registry.register("writer_fn", "crimson_desert_write", _crimson_desert_write)
    _registry.register("parser_fn", "forza_parse", _forza_parse)
    _registry.register("writer_fn", "forza_write", _forza_write)
    _registry.register("write_side_effect_fn", "forza_fullscreen_sidecar", _forza_fullscreen_sidecar)
    _registry.register("parser_fn", "cyberpunk_parse", _cyberpunk_parse)
    _registry.register("writer_fn", "cyberpunk_write", _cyberpunk_write)
    _registry.register("parser_fn", "gta_enhanced_parse", _gta_enhanced_parse)
    _registry.register("parser_fn", "expedition_33_parse", _expedition_33_parse)
    _registry.register("writer_fn", "expedition_33_write", _expedition_33_write)
    _registry.register("parser_fn", "hogwarts_legacy_parse", _hogwarts_legacy_parse)
    _registry.register("writer_fn", "hogwarts_legacy_write", _hogwarts_legacy_write)
    _registry.register("write_side_effect_fn", "hogwarts_saved_user_options_sidecar", _hogwarts_saved_user_options_sidecar)
    _registry.register("parser_fn", "sf6_parse", _sf6_parse)
    _registry.register("writer_fn", "sf6_write", _sf6_write)
    _registry.register("parser_fn", "registry_parse", _registry_parse)
    _registry.register("writer_fn", "registry_write", _registry_write)
    _registry.register("parser_fn", "death_stranding_2_registry_parse", _death_stranding_2_registry_parse)


register_all()
