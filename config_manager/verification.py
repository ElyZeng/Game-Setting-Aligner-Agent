"""Verification rules, local cache management, and guarded config writes."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

import requests

from .package import ConfigPackage
from .process_guard import ProcessLister, running_processes_in
from . import anticheat, profile_dispatch, registry_io
from .safe_io import atomic_write_bytes, sha256_bytes
from .settings_parser import FORZA_PRESET_SIGNATURES, UPSCALING, extract_key_settings, setting_options_for_game
from .settings_writer import (
    FORZA_PRESET_V52_FIELDS, GTA_ENHANCED_WRITE_CODES, _detect_parser_type,
    _write_forza_xml, _write_gta_enhanced_settings, _write_gta_enhanced_xml,
    forza_auxiliary_paths,
)

logger = logging.getLogger(__name__)

MANIFEST_FORMAT_VERSION = 1
# Bump when DISCLAIMER.md changes in substance: users must accept it again
# before writes are re-enabled.
DISCLAIMER_VERSION = "2026-11-05"
STATUSES = frozenset({"candidate", "read_verified", "write_candidate", "write_verified", "deprecated"})
DEFAULT_RELEASE_API = "https://api.github.com/repos/ElyZeng/Game-Setting-Aligner-Agent/releases/latest"
OFFLINE_BUNDLE_FILES = frozenset({"verified-games.json", "verified-games.json.sha256"})
MAX_OFFLINE_MANIFEST_BYTES = 5 * 1024 * 1024
_BUILTIN_GAMES = (
    "Black Myth: Wukong",
    "Clair Obscur: Expedition 33",
    "Counter-Strike 2",
    "Street Fighter 6",
    "F1 25",
    "Forza Horizon",
)


class VerificationError(RuntimeError):
    """Raised when a verification policy prevents an operation."""


def app_data_dir() -> Path:
    """Return the per-user directory used for private Game Tuner data."""
    root = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~/.local/share")
    path = Path(root) / "GameTuner"
    path.mkdir(parents=True, exist_ok=True)
    return path


def configure_file_logging(data_dir: Path) -> Path:
    """Attach a file handler (once) so update failures can be diagnosed offline."""
    log_dir = data_dir / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "verification.log"
    already_attached = any(
        isinstance(handler, logging.FileHandler) and handler.baseFilename == str(log_path)
        for handler in logger.handlers
    )
    if not already_attached:
        handler = logging.FileHandler(log_path, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(handler)
        logger.setLevel(logging.DEBUG)
    return log_path


def _normalise_title(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", value.lower())


def version_at_least(current: str, minimum: str) -> bool:
    """Compare ordinary dotted client version strings without extra packages."""
    def parts(value: str) -> List[int]:
        return [int(part) for part in re.findall(r"\d+", value)] or [0]

    left, right = parts(current), parts(minimum)
    length = max(len(left), len(right))
    return (left + [0] * (length - len(left))) >= (right + [0] * (length - len(right)))


def _manifest_version_key(value: str) -> tuple[int, ...]:
    if value.startswith("builtin-"):
        return (0,)
    parts = [int(part) for part in re.findall(r"\d+", value)]
    if not parts:
        raise VerificationError("invalid_manifest_version")
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def structural_fingerprint(config_files: Iterable[Dict[str, Any]]) -> str:
    """Hash paths and setting keys, deliberately excluding user setting values."""
    parts: List[str] = []
    for config_file in config_files:
        content = config_file.get("content")
        if not isinstance(content, str):
            continue
        path = os.path.basename(str(config_file.get("expanded_path", ""))).lower()
        keys = sorted(set(re.findall(r"(?m)^\s*([A-Za-z][A-Za-z0-9_.-]*)\s*=", content)))
        xml_keys = sorted(set(re.findall(r"\b(?:name|id)=[\"']([^\"']+)", content)))
        json_keys = sorted(set(re.findall(r"[\"']([A-Za-z][A-Za-z0-9_.-]*)[\"']\s*:", content)))
        parts.append("|".join([path] + keys + xml_keys + json_keys))
    digest_input = "\n".join(sorted(parts)).encode("utf-8")
    return hashlib.sha256(digest_input).hexdigest()


def game_structural_fingerprint(
    game: str, config_files: Iterable[Dict[str, Any]]
) -> str:
    files = list(config_files)
    if "grand theft auto v enhanced" in game.casefold():
        signatures: List[str] = []
        for config_file in files:
            content = config_file.get("content")
            filename = Path(str(config_file.get("expanded_path", ""))).name.casefold()
            if filename != "settings.xml" or not isinstance(content, str):
                continue
            try:
                root = ET.fromstring(content)
            except (ET.ParseError, ValueError):
                signatures.append(f"{filename}:invalid:{content_hash(content)}")
                continue
            stack = [(root, "")]
            while stack:
                element, parent = stack.pop()
                path = f"{parent}/{element.tag}"
                signatures.append(f"{filename}:{path}:{','.join(sorted(element.attrib))}")
                stack.extend((child, path) for child in element)
        return hashlib.sha256(
            (structural_fingerprint(files) + "\n" + "\n".join(sorted(signatures))).encode("utf-8")
        ).hexdigest()
    if "black myth" in game.casefold() or "wukong" in game.casefold() or "hogwarts legacy" in game.casefold():
        files = [
            config_file for config_file in files
            if Path(str(config_file.get("expanded_path", ""))).name.casefold()
            == "gameusersettings.ini"
        ]
    elif "counter-strike 2" in game.casefold():
        scoped = [
            config_file for config_file in files
            if Path(str(config_file.get("expanded_path", ""))).name.casefold()
            == "cs2_video.txt"
        ]
        if scoped:
            files = scoped
    elif game.casefold() in {"dota 2", "dota2"}:
        scoped = [
            config_file for config_file in files
            if Path(str(config_file.get("expanded_path", ""))).name.casefold()
            == "video.txt"
        ]
        if scoped:
            files = scoped
    elif "doom: the dark ages" in game.casefold():
        scoped = [
            config_file for config_file in files
            if Path(str(config_file.get("expanded_path", ""))).name.casefold()
            == "doomthedarkagesconfig.local"
        ]
        if scoped:
            files = scoped
    elif "indiana jones" in game.casefold():
        scoped = [
            config_file for config_file in files
            if Path(str(config_file.get("expanded_path", ""))).name.casefold()
            == "thegreatcircleconfig.local"
        ]
        if scoped:
            files = scoped
    elif "horizon zero dawn" in game.casefold() or "death stranding 2" in game.casefold():
        scoped = [
            config_file for config_file in files
            if config_file.get("type") == "registry"
        ]
        if scoped:
            files = scoped
    return structural_fingerprint(files)


def content_hash(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def builtin_manifest(client_version: str) -> Dict[str, Any]:
    """Return the conservative offline baseline shipped with the application."""
    return {
        "format_version": MANIFEST_FORMAT_VERSION,
        "manifest_version": "builtin-1",
        "published_at": "2026-09-02T00:00:00Z",
        "generator_version": client_version,
        "minimum_client_version": "0.05.1",
        "games": [
            {
                "game": game,
                "platform": "*",
                "version": "unknown",
                "fingerprint": "*",
                "status": "read_verified",
                "config_patterns": [],
                "supported_settings": [],
                "reader_id": "existing-parser",
                "writer_id": None,
            }
            for game in _BUILTIN_GAMES
        ],
    }


def validate_manifest(manifest: Dict[str, Any], client_version: str) -> None:
    """Validate a downloaded manifest before it can replace a local cache."""
    if manifest.get("format_version") != MANIFEST_FORMAT_VERSION:
        raise VerificationError("unsupported_manifest_format")
    if not version_at_least(client_version, str(manifest.get("minimum_client_version", "0"))):
        raise VerificationError("client_update_required")
    games = manifest.get("games")
    if not isinstance(games, list):
        raise VerificationError("invalid_manifest_games")
    for rule in games:
        if not isinstance(rule, dict) or rule.get("status") not in STATUSES:
            raise VerificationError("invalid_manifest_rule")
        if not isinstance(rule.get("game"), str) or not isinstance(rule.get("platform"), str):
            raise VerificationError("invalid_manifest_rule")
        if (
            _normalise_title(rule["game"]) == "grandtheftautovenhanced"
            and rule["status"] in {"write_candidate", "write_verified"}
        ):
            supported = rule.get("supported_settings")
            values = rule.get("supported_values")
            if (
                rule["platform"] != "Steam"
                or not isinstance(rule.get("version"), str)
                or rule["version"] in {"", "unknown", "*"}
                or not isinstance(rule.get("fingerprint"), str)
                or re.fullmatch(r"[0-9a-f]{64}", rule["fingerprint"]) is None
                or rule.get("writer_id") != "gta-enhanced-xml-writer"
                or rule.get("config_patterns") != ["settings.xml"]
                or not isinstance(supported, list)
                or not supported
                or not all(isinstance(key, str) for key in supported)
                or len(supported) != len(set(supported))
                or set(supported) - set(GTA_ENHANCED_WRITE_CODES)
                or not isinstance(values, dict)
                or set(values) != set(supported)
                or any(
                    not isinstance(allowed, list)
                    or not allowed
                    or any(not isinstance(value, str) or value not in GTA_ENHANCED_WRITE_CODES[key] for value in allowed)
                    for key, allowed in values.items()
                )
            ):
                raise VerificationError("invalid_gta_write_rule")
        supported = rule.get("supported_settings")
        values = rule.get("supported_values")
        if (
            _normalise_title(rule["game"]) == "forzahorizon6"
            and rule["status"] in {"write_candidate", "write_verified"}
            and ((isinstance(supported, list) and "quick_preset" in supported)
                 or (isinstance(values, dict) and "quick_preset" in values))
        ):
            allowed = values.get("quick_preset") if isinstance(values, dict) else None
            if (
                rule["platform"] != "Steam"
                or rule.get("version") in (None, "", "unknown", "*")
                or not isinstance(rule.get("fingerprint"), str)
                or re.fullmatch(r"[0-9a-f]{64}", rule["fingerprint"]) is None
                or rule.get("writer_id") != "forza-xml-writer"
                or not isinstance(supported, list)
                or len(supported) != len(set(supported))
                or "quick_preset" not in supported
                or not isinstance(values, dict)
                or set(values) != {"quick_preset"}
                or not isinstance(allowed, list)
                or not allowed
                or len(allowed) != len(set(allowed))
                or any(not isinstance(value, str) or value not in FORZA_PRESET_SIGNATURES for value in allowed)
            ):
                raise VerificationError("invalid_forza_preset_rule")


def merge_with_builtin(manifest: Dict[str, Any], client_version: str) -> Dict[str, Any]:
    """Merge downloaded rules over the conservative built-in baseline."""
    baseline = builtin_manifest(client_version)
    merged = dict(manifest)
    remote_rules = manifest.get("games", [])
    remote_keys = {
        (_normalise_title(rule["game"]), rule["platform"].lower())
        for rule in remote_rules
    }
    merged["games"] = [
        rule for rule in baseline["games"]
        if (_normalise_title(rule["game"]), rule["platform"].lower()) not in remote_keys
    ] + list(remote_rules)
    return merged


# P1 handoff §4.3: a profile's verified[] entries describe per-setting
# confidence levels (see config_manager/profiles/loader.py's VerifiedEntry /
# _VALID_LEVELS), not the legacy rule file's single game-level "status". The
# mapping below is this migration's interpretation, chosen conservatively:
#   L0 - untested / no evidence              -> candidate (same as unlisted)
#   L1 - read confirmed only, write untried   -> read_verified
#   L2 - write exercised, limited validation  -> write_candidate
#   L3 - write + persist round-trip verified  -> write_verified
#   L4 - L3 plus exhaustive per-case coverage  -> write_verified (same ceiling
#        as L3 for gating purposes; L4 vs L3 is a provenance distinction for
#        maintainers, not a looser or stricter write policy)
_LEVEL_ORDER = {"L0": 0, "L1": 1, "L2": 2, "L3": 3, "L4": 4}
_LEVEL_TO_STATUS = {
    "L0": "candidate",
    "L1": "read_verified",
    "L2": "write_candidate",
    "L3": "write_verified",
    "L4": "write_verified",
}


def _status_from_profile(
    game: str, platform: str, game_version: str, fingerprint: str
) -> Optional[Dict[str, Any]]:
    """Profile-first half of "profile first, rule file fallback" (handoff §4.3).

    Returns ``None`` (never a status) whenever the profile doesn't have an
    opinion for this exact game/platform/version/fingerprint combination, so
    ``status_for`` can fall through to the untouched legacy rule-file logic
    below — this function never invents a downgraded status (e.g.
    "version_mismatch") the way the legacy matching loop does for a
    non-matching rule, since a profile with no matching ``verified[]`` entry
    simply has no basis to say anything at all, positive or negative, about
    an unseen version/platform combination.

    The game-level status reported is the WORST (lowest) per-setting level
    in the matched entry's ``levels`` dict, not the best — a single L2
    setting mixed in with eight L3s must not let the whole game report
    "write_verified". ``supported_settings`` is deliberately exactly
    ``levels.keys()`` (not "all settings this profile knows about"), so a
    setting the profile doesn't mention in ``verified[]`` is correctly
    treated as not write-approved by ``_check_write_rule``'s
    ``supported_settings`` filter.

    The synthesized "rule" dict's ``anticheat`` sub-dict is the profile's own
    ``anticheat`` field verbatim — its shape (``review``/``detected``/
    ``scope``) already matches what ``anticheat.check_write_allowed`` and
    ``apply_anticheat_policy`` expect from a legacy rule's ``rule["anticheat"]``,
    so neither of those two functions needs any change for this migration;
    they keep consuming whatever "rule" dict they're handed, profile-derived
    or legacy-derived, identically.

    ``writer_id``/``supported_values`` are likewise copied verbatim from the
    profile (both default to "nothing", i.e. ``None``/``{}``, for profiles
    that don't set them). These exist for games whose legacy write gate
    checks more than just "is this setting in supported_settings" — Forza
    Horizon 6's ``quick_preset`` write is additionally gated in
    ``_check_write_rule`` on ``rule["writer_id"] == "forza-xml-writer"`` and
    an exact ``rule["supported_values"]["quick_preset"]`` allow-list. Without
    this, a Forza profile with a matching ``verified[]`` entry would still
    short-circuit ``status_for`` away from the legacy rule file (which used
    to carry those two fields) and then fail every ``quick_preset`` write
    with ``write_not_allowed:exact_forza_preset_rule_required`` even though
    the profile's own ``levels`` say that setting is write_candidate —
    see GSAA_P1_handoff.md §4.2 follow-up discussion before this field existed.
    """
    profile = profile_dispatch.find_profile(game)
    if profile is None or not profile.verified:
        return None
    candidates = []
    for entry in profile.verified:
        if entry.platform.lower() not in ("*", platform.lower()):
            continue
        if profile.version_policy == "exact" and entry.version != game_version:
            continue
        if entry.fingerprint not in (None, "*", fingerprint):
            continue
        if not entry.levels:
            continue
        candidates.append(entry)
    if not candidates:
        return None
    # Prefer whichever candidate pins down an exact fingerprint over one
    # that matched via a wildcard/absent fingerprint — same tie-break
    # direction as the legacy matching loop's own sort below.
    candidates.sort(key=lambda e: e.fingerprint not in (None, "*"), reverse=True)
    entry = candidates[0]
    worst_level = min(entry.levels.values(), key=lambda level: _LEVEL_ORDER[level])
    status = _LEVEL_TO_STATUS[worst_level]
    rule = {
        "game": game,
        "platform": entry.platform,
        "version": entry.version,
        "fingerprint": entry.fingerprint or "*",
        "status": status,
        "supported_settings": sorted(entry.levels.keys()),
        "anticheat": dict(profile.anticheat) if profile.anticheat else {"review": "n/a"},
        "writer_id": profile.writer_id,
        "supported_values": dict(profile.supported_values) if profile.supported_values else {},
    }
    return {"status": status, "reason": "verified", "rule": rule}


class VerificationRegistry:
    """Load, update, and evaluate release-published verification rules."""

    def __init__(
        self,
        client_version: str,
        data_dir: Optional[Path] = None,
        release_api: str = DEFAULT_RELEASE_API,
        http_get: Callable[..., Any] = requests.get,
    ) -> None:
        self.client_version = client_version
        self.data_dir = data_dir or app_data_dir()
        self.release_api = release_api
        self.http_get = http_get
        self.current_path = self.data_dir / "verified-games.json"
        self.previous_path = self.data_dir / "verified-games.previous.json"
        self.test_write_consent_path = self.data_dir / "test-write-consent.json"
        self.game_consent_path = self.data_dir / "game-consent.json"
        self.log_path = configure_file_logging(self.data_dir)

    def _write_consent_record(self) -> Dict[str, Any]:
        try:
            with self.test_write_consent_path.open(encoding="utf-8") as handle:
                record = json.load(handle)
            return record if isinstance(record, dict) else {}
        except (OSError, ValueError):
            return {}

    def test_write_enabled(self) -> bool:
        """Writes are enabled and the user accepted the *current* disclaimer."""
        record = self._write_consent_record()
        return bool(record.get("enabled")) and record.get("disclaimer_version") == DISCLAIMER_VERSION

    def disclaimer_outdated(self) -> bool:
        """Writes were enabled under an older disclaimer and need re-acceptance."""
        record = self._write_consent_record()
        return bool(record.get("enabled")) and record.get("disclaimer_version") != DISCLAIMER_VERSION

    def enable_test_writes(self) -> None:
        """Persist the user's acceptance of the disclaimer and enable writes."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.test_write_consent_path.write_text(
            json.dumps({
                "enabled": True,
                "disclaimer_version": DISCLAIMER_VERSION,
                "acknowledged_at": datetime.now(timezone.utc).isoformat(),
            }),
            encoding="utf-8",
        )

    @staticmethod
    def _game_consent_key(game: str, platform: str, game_version: str) -> str:
        return f"{_normalise_title(game)}|{str(platform).casefold()}|{game_version}"

    def _game_consents(self) -> Dict[str, Any]:
        try:
            with self.game_consent_path.open(encoding="utf-8") as handle:
                data = json.load(handle)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def game_consent_granted(self, game: str, platform: str, game_version: str) -> bool:
        """The user agreed to writes for this exact game, platform and version."""
        entry = self._game_consents().get(self._game_consent_key(game, platform, game_version))
        return isinstance(entry, dict) and entry.get("disclaimer_version") == DISCLAIMER_VERSION

    def grant_game_consent(self, game: str, platform: str, game_version: str, status: str = "") -> None:
        data = self._game_consents()
        data[self._game_consent_key(game, platform, game_version)] = {
            "game": game, "platform": platform, "version": game_version, "status": status,
            "disclaimer_version": DISCLAIMER_VERSION,
            "accepted_at": datetime.now(timezone.utc).isoformat(),
        }
        self.data_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_bytes(self.game_consent_path, json.dumps(data, indent=2, ensure_ascii=False).encode("utf-8"))

    def revoke_game_consent(self, game: str, platform: str, game_version: str) -> None:
        data = self._game_consents()
        if data.pop(self._game_consent_key(game, platform, game_version), None) is not None:
            atomic_write_bytes(self.game_consent_path, json.dumps(data, indent=2, ensure_ascii=False).encode("utf-8"))

    def disable_test_writes(self) -> None:
        """Disable experimental writes without deleting verification data."""
        self.test_write_consent_path.unlink(missing_ok=True)

    def load(self) -> Dict[str, Any]:
        for path in (self.current_path, self.previous_path):
            try:
                with path.open(encoding="utf-8") as handle:
                    manifest = json.load(handle)
                validate_manifest(manifest, self.client_version)
                return merge_with_builtin(manifest, self.client_version)
            except (OSError, ValueError, VerificationError):
                continue
        return builtin_manifest(self.client_version)

    def update(self, timeout: int = 10) -> Dict[str, Any]:
        """Fetch and atomically install the latest valid GitHub Release manifest."""
        logger.debug("update: requesting latest release from %s", self.release_api)
        try:
            release = self.http_get(self.release_api, timeout=timeout)
            logger.debug("update: release API responded status=%s", getattr(release, "status_code", "unknown"))
            release.raise_for_status()
            assets = {asset["name"]: asset["browser_download_url"] for asset in release.json().get("assets", [])}
            logger.debug("update: release assets=%s", sorted(assets.keys()))
            manifest_url = assets.get("verified-games.json")
            checksum_url = assets.get("verified-games.json.sha256")
            if not manifest_url or not checksum_url:
                logger.warning("update: release_assets_missing (found=%s)", sorted(assets.keys()))
                raise VerificationError("release_assets_missing")
            logger.debug("update: downloading manifest_url=%s checksum_url=%s", manifest_url, checksum_url)
            manifest_response = self.http_get(manifest_url, timeout=timeout)
            checksum_response = self.http_get(checksum_url, timeout=timeout)
            manifest_response.raise_for_status()
            checksum_response.raise_for_status()
            raw = manifest_response.content
            expected = checksum_response.text.strip().split()[0].lower()
            actual = hashlib.sha256(raw).hexdigest()
            logger.debug("update: checksum expected=%s actual=%s", expected, actual)
            if actual != expected:
                logger.warning("update: manifest_checksum_mismatch expected=%s actual=%s", expected, actual)
                raise VerificationError("manifest_checksum_mismatch")
            manifest = json.loads(raw.decode("utf-8"))
            validate_manifest(manifest, self.client_version)
            self._replace_current(raw)
            logger.info("update: installed manifest_version=%s", manifest.get("manifest_version"))
            return {
                "updated": True,
                "manifest_version": manifest.get("manifest_version"),
                "error": None,
                "log_path": str(self.log_path),
            }
        except (requests.RequestException, ValueError, VerificationError, KeyError) as exc:
            logger.exception("update: failed")
            return {
                "updated": False,
                "manifest_version": self.load().get("manifest_version"),
                "error": str(exc),
                "log_path": str(self.log_path),
            }

    def _read_offline_bundle(self, bundle_path: Path) -> tuple[Dict[str, Any], bytes]:
        try:
            with zipfile.ZipFile(bundle_path) as archive:
                names = archive.namelist()
                if len(names) != len(set(names)) or set(names) != OFFLINE_BUNDLE_FILES:
                    raise VerificationError("invalid_offline_bundle_contents")
                manifest_info = archive.getinfo("verified-games.json")
                checksum_info = archive.getinfo("verified-games.json.sha256")
                if manifest_info.file_size > MAX_OFFLINE_MANIFEST_BYTES:
                    raise VerificationError("offline_manifest_too_large")
                if checksum_info.file_size > 1024:
                    raise VerificationError("invalid_offline_bundle_checksum")
                raw = archive.read("verified-games.json")
                checksum_text = archive.read("verified-games.json.sha256").decode("ascii")
        except VerificationError:
            raise
        except (OSError, UnicodeError, zipfile.BadZipFile, KeyError) as exc:
            raise VerificationError("invalid_offline_bundle") from exc

        expected = checksum_text.strip().split()[0].lower() if checksum_text.strip() else ""
        if not re.fullmatch(r"[0-9a-f]{64}", expected):
            raise VerificationError("invalid_offline_bundle_checksum")
        if hashlib.sha256(raw).hexdigest() != expected:
            raise VerificationError("manifest_checksum_mismatch")
        try:
            manifest = json.loads(raw.decode("utf-8"))
        except (UnicodeError, ValueError) as exc:
            raise VerificationError("invalid_offline_manifest") from exc
        if not isinstance(manifest, dict):
            raise VerificationError("invalid_offline_manifest")
        validate_manifest(manifest, self.client_version)
        if not isinstance(manifest.get("manifest_version"), str):
            raise VerificationError("invalid_manifest_version")
        if not isinstance(manifest.get("published_at"), str):
            raise VerificationError("invalid_manifest_published_at")
        return manifest, raw

    def preview_offline_bundle(self, bundle_path: Path) -> Dict[str, Any]:
        """Validate an offline bundle and return non-installing review metadata."""
        manifest, _ = self._read_offline_bundle(Path(bundle_path))
        current_version = str(self.load().get("manifest_version", "builtin-1"))
        incoming_version = str(manifest["manifest_version"])
        rollback = _manifest_version_key(incoming_version) < _manifest_version_key(current_version)
        return {
            "source": "offline_bundle",
            "manifest_version": incoming_version,
            "current_version": current_version,
            "published_at": manifest["published_at"],
            "minimum_client_version": manifest["minimum_client_version"],
            "rule_count": len(manifest["games"]),
            "integrity": "sha256_verified",
            "publisher_authenticated": False,
            "trusted_channel_required": True,
            "rollback": rollback,
        }

    def import_offline_bundle(
        self, bundle_path: Path, allow_rollback: bool = False
    ) -> Dict[str, Any]:
        """Validate and atomically install a trusted-channel offline rule bundle."""
        current_version = str(self.load().get("manifest_version", "builtin-1"))
        incoming_version = "unknown"
        try:
            manifest, raw = self._read_offline_bundle(Path(bundle_path))
            incoming_version = str(manifest["manifest_version"])
            rollback = _manifest_version_key(incoming_version) < _manifest_version_key(current_version)
            if rollback and not allow_rollback:
                raise VerificationError("offline_manifest_rollback_required")
            try:
                self._replace_current(raw)
            except OSError as exc:
                raise VerificationError("offline_bundle_install_failed") from exc
            logger.info(
                "import source=offline_bundle current_version=%s incoming_version=%s "
                "result=installed rollback=%s",
                current_version, incoming_version, rollback,
            )
            return {
                "installed": True,
                "source": "offline_bundle",
                "manifest_version": incoming_version,
                "previous_version": current_version,
                "rollback": rollback,
                "integrity": "sha256_verified",
                "publisher_authenticated": False,
                "trusted_channel_required": True,
                "log_path": str(self.log_path),
            }
        except (OSError, VerificationError) as exc:
            logger.error(
                "import source=offline_bundle current_version=%s incoming_version=%s "
                "result=rejected reason=%s",
                current_version, incoming_version, exc,
            )
            raise

    def _replace_current(self, raw: bytes) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=self.data_dir, delete=False) as handle:
            handle.write(raw)
            temporary_path = Path(handle.name)
        try:
            if self.current_path.exists():
                shutil.copy2(self.current_path, self.previous_path)
            os.replace(temporary_path, self.current_path)
        finally:
            if temporary_path.exists():
                temporary_path.unlink()

    def status_for(
        self,
        game: str,
        platform: str,
        game_version: str,
        fingerprint: str,
    ) -> Dict[str, Any]:
        """Return the safest status that matches known game facts."""
        profile_status = _status_from_profile(game, platform, game_version, fingerprint)
        if profile_status is not None:
            return profile_status
        matching = [
            rule for rule in self.load()["games"]
            if _normalise_title(rule["game"]) == _normalise_title(game)
            and rule["platform"].lower() in ("*", platform.lower())
        ]
        exact_platform = [
            rule for rule in matching if rule["platform"].lower() == platform.lower()
        ]
        if exact_platform:
            matching = exact_platform
        matching.sort(
            key=lambda rule: (
                rule["platform"].lower() != "*",
                rule.get("fingerprint") not in (None, "*"),
            ),
            reverse=True,
        )
        if not matching:
            return {"status": "candidate", "reason": "game_not_listed", "rule": None}
        for rule in matching:
            if rule.get("fingerprint") not in ("*", fingerprint):
                continue
            rule_version = str(rule.get("version", "unknown"))
            if rule_version == game_version:
                return {"status": rule["status"], "reason": "verified", "rule": rule}
            if rule["status"] == "write_verified":
                return {"status": "read_verified", "reason": "version_mismatch", "rule": rule}
            if rule["status"] == "write_candidate":
                return {"status": "candidate", "reason": "version_mismatch", "rule": rule}
            return {"status": rule["status"], "reason": "version_mismatch", "rule": rule}
        return {"status": "candidate", "reason": "fingerprint_mismatch", "rule": None}


def _option_text(value: Any) -> str:
    """Option value without GUI annotations such as ' (recommended ...)'."""
    return str(value).split(" (recommended", 1)[0].strip()


def check_values_allowed(
    game: str,
    config_files: List[Dict[str, Any]],
    settings: Dict[str, Any],
    rule: Optional[Dict[str, Any]] = None,
) -> None:
    """Every written value must be one the game itself offers (UI-equivalent).

    The allowed list comes from the rule's ``supported_values`` when present,
    otherwise from the same per-game option lists the GUI dropdowns use.
    Re-writing the value that is already in the file is always allowed.
    """
    rule = rule or {}
    supported_values = rule.get("supported_values")
    if not isinstance(supported_values, dict):
        supported_values = {}
    current = extract_key_settings(game, config_files) if config_files else {}
    method = settings.get(UPSCALING) or current.get(UPSCALING)
    for key, value in settings.items():
        if value is None:
            continue
        explicit = supported_values.get(key)
        if isinstance(explicit, list):
            allowed = list(explicit)
        else:
            allowed = setting_options_for_game(game, key, current.get(key), upscaling_method=method)
        allowed_text = {_option_text(option) for option in allowed if option not in (None, "—")}
        if current.get(key) not in (None, "", "N/A"):
            allowed_text.add(_option_text(current[key]))
        if _option_text(value) not in allowed_text:
            raise VerificationError(f"write_value_not_allowed:{key}={value}")


def _check_write_rule(
    game: str,
    platform: str,
    game_version: str,
    fingerprint: str,
    config_files: List[Dict[str, Any]],
    settings: Dict[str, str],
    registry: VerificationRegistry,
) -> None:
    verification = registry.status_for(game, platform, game_version, fingerprint)
    if verification["status"] not in {"write_candidate", "write_verified"}:
        raise VerificationError(f"write_not_allowed:{verification['reason']}")
    rule = verification.get("rule") or {}
    supported_settings = rule.get("supported_settings")
    if isinstance(supported_settings, list):
        unsupported = sorted(set(settings) - set(supported_settings))
        if unsupported:
            raise VerificationError(f"write_setting_not_allowed:{','.join(unsupported)}")
    check_values_allowed(game, config_files, settings, rule)

    if game == "Forza Horizon 6" and "quick_preset" in settings:
        values = rule.get("supported_values")
        allowed = values.get("quick_preset") if isinstance(values, dict) else None
        if (
            verification.get("reason") != "verified"
            or platform != "Steam"
            or rule.get("platform") != platform
            or rule.get("version") != game_version
            or rule.get("fingerprint") != fingerprint
            or rule.get("writer_id") != "forza-xml-writer"
            or not isinstance(supported_settings, list)
            or "quick_preset" not in supported_settings
            or set(settings) != {"quick_preset"}
            or not isinstance(allowed, list)
            or not allowed
            or len(allowed) != len(set(allowed))
            or set(allowed) - set(FORZA_PRESET_SIGNATURES)
        ):
            raise VerificationError("write_not_allowed:exact_forza_preset_rule_required")
        if settings["quick_preset"] not in allowed:
            raise VerificationError("write_value_not_allowed:quick_preset")
        if (
            len(config_files) != 1
            or Path(str(config_files[0].get("expanded_path", ""))).name != "UserConfigSelections"
            or Path(str(config_files[0].get("expanded_path", ""))).parent.name != "ForzaUserConfigSelections"
            or not config_files[0].get("found")
            or config_files[0].get("error")
            or config_files[0].get("truncated")
            or not isinstance(config_files[0].get("content"), str)
            or len(forza_auxiliary_paths(config_files)) != 1
            or not Path(forza_auxiliary_paths(config_files)[0]).is_file()
        ):
            raise VerificationError("write_not_allowed:forza_preset_config_incomplete")
        try:
            root = ET.fromstring(config_files[0]["content"])
        except ET.ParseError as exc:
            raise VerificationError("write_not_allowed:forza_preset_config_incomplete") from exc
        if root.tag != "UserConfig" or root.get("Version") != "52" or any(
            len(root.findall(f'./selections/option[@id="{option_id}"]')) != 1
            for option_id in FORZA_PRESET_SIGNATURES[settings["quick_preset"]]
        ) or any(
            len(nodes := root.findall(f".//{tag}")) != 1 or attr not in nodes[0].attrib
            for tag, attr in FORZA_PRESET_V52_FIELDS
        ):
            raise VerificationError("write_not_allowed:forza_preset_config_incomplete")

    if "grand theft auto v enhanced" not in game.casefold():
        return
    if (
        verification.get("reason") != "verified"
        or platform != "Steam"
        or rule.get("platform") != platform
        or game_version in ("", "unknown")
        or rule.get("version") != game_version
        or rule.get("fingerprint") != fingerprint
        or rule.get("writer_id") != "gta-enhanced-xml-writer"
    ):
        raise VerificationError("write_not_allowed:exact_gta_rule_required")
    if (
        not isinstance(supported_settings, list)
        or not supported_settings
        or len(supported_settings) != len(set(supported_settings))
        or set(supported_settings) - set(GTA_ENHANCED_WRITE_CODES)
    ):
        raise VerificationError("write_not_allowed:gta_allowlist_required")
    values = rule.get("supported_values")
    if not isinstance(values, dict) or set(values) != set(supported_settings) or any(
        not isinstance(allowed, list) or not allowed
        or any(not isinstance(value, str) or value not in GTA_ENHANCED_WRITE_CODES[key] for value in allowed)
        for key, allowed in values.items()
    ):
        raise VerificationError("write_not_allowed:gta_values_required")
    for key, value in settings.items():
        if value not in values[key]:
            raise VerificationError(f"write_value_not_allowed:{key}")
    if (
        len(config_files) != 1
        or Path(str(config_files[0].get("expanded_path", ""))).name.casefold() != "settings.xml"
        or Path(str(config_files[0].get("expanded_path", ""))).parent.name.casefold() != "gtav enhanced"
        or not config_files[0].get("found")
        or not isinstance(config_files[0].get("content"), str)
    ):
        raise VerificationError("write_not_allowed:gta_config_not_unique")
    try:
        _write_gta_enhanced_xml(config_files[0]["content"], settings)
    except (ValueError, ET.ParseError) as exc:
        raise VerificationError("write_preflight_failed:gta_xml") from exc


def preflight_write(
    game: str,
    platform: str,
    game_version: str,
    config_files: List[Dict[str, Any]],
    settings: Dict[str, str],
    registry: VerificationRegistry,
) -> Dict[str, Any]:
    forza_preset = game == "Forza Horizon 6" and set(settings) == {"quick_preset"}
    if "grand theft auto v enhanced" not in game.casefold() and not forza_preset:
        raise VerificationError("preflight_not_supported")
    refreshed_files: List[Dict[str, Any]] = []
    for config_file in config_files:
        refreshed = dict(config_file)
        path = Path(str(config_file.get("expanded_path", "")))
        if path.is_file():
            try:
                refreshed["content"] = path.read_bytes().decode("utf-8")
                refreshed["found"] = True
            except (OSError, UnicodeError):
                refreshed["content"] = None
                refreshed["found"] = False
        else:
            refreshed["content"] = None
            refreshed["found"] = False
        refreshed_files.append(refreshed)
    fingerprint = game_structural_fingerprint(game, refreshed_files)
    _check_write_rule(game, platform, game_version, fingerprint, refreshed_files, settings, registry)
    content = refreshed_files[0]["content"]
    patched = _write_forza_xml(content, settings) if forza_preset else _write_gta_enhanced_xml(content, settings)
    if patched == content:
        raise VerificationError("write_no_change")
    parsed = extract_key_settings(game, [{**refreshed_files[0], "content": patched}])
    if any(parsed.get(key) != value for key, value in settings.items()):
        raise VerificationError("write_preflight_failed:readback")
    parser_type = "forza_xml" if forza_preset else "gta_enhanced_xml"
    if _detect_parser_type(game, refreshed_files) != parser_type:
        raise VerificationError(f"write_not_connected:{parser_type}")
    return {"status": "ok", "game": game, "settings": settings, "files_checked": 1}


def restore_gta_baseline_no_change(
    game: str,
    platform: str,
    game_version: str,
    config_files: List[Dict[str, Any]],
    package_path: Path,
    expected_package_sha256: str,
    registry: VerificationRegistry,
    confirm_no_change_restore: bool = False,
) -> Dict[str, Any]:
    if not confirm_no_change_restore:
        raise VerificationError("restore_consent_required")
    if game != "Grand Theft Auto V Enhanced" or platform != "Steam" or len(config_files) != 1:
        raise VerificationError("restore_scope_not_allowed")
    package_bytes = Path(package_path).read_bytes()
    if (
        re.fullmatch(r"[0-9a-fA-F]{64}", expected_package_sha256) is None
        or hashlib.sha256(package_bytes).hexdigest() != expected_package_sha256.lower()
    ):
        raise VerificationError("restore_package_hash_mismatch")
    try:
        package = json.loads(package_bytes.decode("utf-8"))
        games = package["games"]
        entries = games[game]["config_files"]
    except (UnicodeError, ValueError, KeyError, TypeError) as exc:
        raise VerificationError("restore_invalid_package") from exc
    if (
        package.get("version") != 2 or not isinstance(games, dict)
        or set(games) != {game} or not isinstance(entries, list) or len(entries) != 1
        or not isinstance(entries[0], dict)
    ):
        raise VerificationError("restore_invalid_package")
    entry = entries[0]
    detected = config_files[0]
    if (
        not entry.get("found") or entry.get("error") or entry.get("truncated")
        or entry.get("type") == "registry" or not isinstance(entry.get("content"), str)
        or not detected.get("found") or detected.get("error") or detected.get("truncated")
    ):
        raise VerificationError("restore_incomplete_config")
    try:
        target = Path(str(entry["expanded_path"])).resolve(strict=True)
        detected_path = Path(str(detected["expanded_path"])).resolve(strict=True)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise VerificationError("restore_invalid_target") from exc
    if (
        target != detected_path or target.name.casefold() != "settings.xml"
        or target.parent.name.casefold() != "gtav enhanced" or not target.is_file()
    ):
        raise VerificationError("restore_invalid_target")
    original = target.read_bytes()
    try:
        content = original.decode("utf-8")
        baseline = entry["content"].encode("utf-8")
    except UnicodeError as exc:
        raise VerificationError("restore_invalid_encoding") from exc
    if baseline != original:
        raise VerificationError("restore_not_no_change")
    refreshed = [{**detected, "expanded_path": str(target), "content": content}]
    parsed_before = extract_key_settings(game, refreshed)
    _check_write_rule(
        game, platform, game_version, game_structural_fingerprint(game, refreshed),
        refreshed, {key: parsed_before.get(key) for key in ("vsync", "frame_limit")}, registry,
    )

    backup_dir = registry.data_dir / "restore-backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=backup_dir, prefix="gta-", suffix=".bak", delete=False) as backup:
        backup.write(original)
        backup.flush()
        os.fsync(backup.fileno())
        backup_path = Path(backup.name)
    if backup_path.read_bytes() != original:
        raise VerificationError("restore_backup_mismatch")
    if target.read_bytes() != original:
        raise VerificationError("restore_file_changed_before_import")

    try:
        restored = ConfigPackage()._import_v2(package)
        after = target.read_bytes()
        parsed_after = extract_key_settings(game, [{**refreshed[0], "content": after.decode("utf-8")}])
        if restored != {game: [entry["expanded_path"]]} or after != original or parsed_after != parsed_before:
            raise VerificationError("restore_validation_failed")
    except Exception as exc:
        try:
            if target.read_bytes() != original:
                atomic_write_bytes(target, original)
            if target.read_bytes() != original:
                raise VerificationError("restore_rollback_failed")
        except OSError as rollback_error:
            raise VerificationError(f"restore_rollback_failed:backup_at:{backup_path}") from rollback_error
        raise VerificationError("restore_validation_failed_restored") from exc

    digest = hashlib.sha256(original).hexdigest()
    return {
        "status": "ok", "files_restored": 1, "sha256_before": digest,
        "sha256_after": hashlib.sha256(after).hexdigest(),
        "settings_before": parsed_before, "settings_after": parsed_after,
        "rescue_backup": str(backup_path),
    }


_ERROR_MESSAGES = {
    "test_write_consent_required": "Writes are disabled. Enable writes and accept the disclaimer first.",
    "game_consent_required": "Confirm writes for this game and version first.",
    "process_check_failed": "Could not check whether the game is running, so nothing was written.",
    "config_changed_during_write": "The config file changed while preparing the write (is the game or its launcher open?). Nothing was written.",
    "backup_copy_mismatch": "The backup copy could not be verified, so nothing was written.",
    "write_validation_failed_restored": "The game did not accept the new values; the original files were restored.",
    "pristine_backup_not_found": "No original backup exists for this game yet (Game Tuner has not written to it).",
    "anticheat_check_failed": "Could not check the game folder for anti-cheat software, so nothing was written.",
}


def describe_verification_error(exc: BaseException) -> str:
    """Readable text for a ``VerificationError`` reason code (code kept in brackets)."""
    reason = str(exc)
    code, _, detail = reason.partition(":")
    if code == "game_running":
        return f"Close the game first - still running: {detail}. Nothing was written. [{reason}]"
    if code == "write_rollback_failed":
        return (
            "Writing failed and the original files could not be fully restored. "
            f"A verified copy of the originals is kept at: {detail.removeprefix('backup_at:')} [{code}]"
        )
    if code == "anticheat_not_reviewed":
        return (
            f"Anti-cheat software detected ({detail}). Writing is disabled for this game until it has been "
            f"reviewed and approved by the maintainers; reading still works. [{reason}]"
        )
    if code == "anticheat_changed_since_review":
        return (
            f"The game's anti-cheat components changed since it was reviewed ({detail}). Writing is disabled "
            f"until it is reviewed again. [{reason}]"
        )
    if code == "anticheat_scope":
        return f"These settings are not approved for this anti-cheat game: {detail}. [{reason}]"
    if code == "write_value_not_allowed":
        return f"This value is not one the game offers in its own menu: {detail}. Nothing was written. [{reason}]"
    message = _ERROR_MESSAGES.get(code)
    return f"{message} [{reason}]" if message else reason


def ensure_anticheat_reviewed(
    install_path: Optional[str],
    rule: Optional[Dict[str, Any]],
    settings: Dict[str, Any],
    detector: Optional[Callable[[str], Iterable[str]]] = None,
) -> None:
    """Refuse writes to games with anti-cheat unless the rule records an approved review."""
    if not install_path:
        return
    try:
        detected = list((detector or anticheat.detect_anticheat)(install_path))
    except OSError as exc:
        raise VerificationError("anticheat_check_failed") from exc
    reason = anticheat.check_write_allowed(
        detected, rule, [key for key, value in settings.items() if value is not None]
    )
    if reason:
        raise VerificationError(reason)


def apply_anticheat_policy(
    verification: Dict[str, Any],
    install_path: Optional[str],
    detector: Optional[Callable[[str], Iterable[str]]] = None,
) -> Dict[str, Any]:
    """Status shown to the user, with the anti-cheat policy applied.

    A writable status becomes ``read_verified`` when anti-cheat is detected
    without a matching approved review; with a review, the writable settings
    are limited to the reviewed scope.  Detection errors also downgrade.
    """
    if verification.get("status") not in {"write_candidate", "write_verified"} or not install_path:
        return verification
    try:
        detected = list((detector or anticheat.detect_anticheat)(install_path))
    except OSError:
        return {**verification, "status": "read_verified", "reason": "anticheat_check_failed"}
    if not detected:
        return verification
    rule = dict(verification.get("rule") or {})
    reason = anticheat.check_write_allowed(detected, rule, [])
    if reason:
        return {**verification, "status": "read_verified", "reason": reason, "anticheat": detected}
    scope = set(rule.get("anticheat", {}).get("scope") or [])
    supported = rule.get("supported_settings")
    if isinstance(supported, list):
        rule["supported_settings"] = [key for key in supported if key in scope]
    return {**verification, "rule": rule, "anticheat": detected}


def ensure_game_not_running(
    install_path: Optional[str],
    process_lister: Optional[ProcessLister] = None,
    game: Optional[str] = None,
) -> None:
    """Raise ``game_running:<exe,...>`` if the game is running; fail closed.

    When *game* is given and matches a profile with a non-empty
    ``process_ignore`` list (e.g. Black Myth: Wukong's Epic build launching
    ``EpicWebHelper.exe`` from inside the install folder), those executable
    names are additionally ignored on top of whatever this check already
    ignores — games with no profile, or a profile with an empty/absent
    ``process_ignore``, behave exactly as before.
    """
    if not install_path:
        return
    ignore: List[str] = []
    if game:
        from . import profile_dispatch

        profile = profile_dispatch.find_profile(game)
        if profile is not None and profile.process_ignore:
            ignore = list(profile.process_ignore)
    try:
        running = running_processes_in(install_path, process_lister, ignore=ignore)
    except OSError as exc:
        raise VerificationError("process_check_failed") from exc
    if running:
        names = ",".join(sorted({Path(path).name for path in running}))
        raise VerificationError(f"game_running:{names}")


BACKUP_MANIFEST_NAME = "backup-manifest.json"
PRISTINE_SUFFIX = ".pristine"
BACKUP_HISTORY_DIR = "history"
BACKUP_HISTORY_KEEP = 5


def _registry_path(config_file: Dict[str, Any]) -> str:
    return str(config_file.get("registry_path") or config_file.get("expanded_path") or "")


def _backup_slug(game: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", game)


def _text_view(value: Any, exact: bool = False) -> str:
    """Text as the config readers see it, used only to detect concurrent edits."""
    if isinstance(value, bytes):
        value = value.decode("utf-8", errors="replace")
    text = str(value)
    if exact:
        return text
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _ensure_pristine_backup(backup_root: Path, staging: Path) -> None:
    """Keep the very first pre-Game-Tuner copy of a game's config forever.

    Created once, from the first write's staging copy, and never overwritten,
    so the user can always return to the state before Game Tuner touched it.
    """
    pristine = backup_root.with_name(backup_root.name + PRISTINE_SUFFIX)
    if pristine.exists():
        return
    temp = pristine.with_name(pristine.name + ".new")
    shutil.rmtree(temp, ignore_errors=True)
    shutil.copytree(staging, temp)
    temp.replace(pristine)


def _rotate_backup(backup_root: Path) -> None:
    """Move the previous rolling backup into history, keeping the newest few."""
    if not backup_root.exists():
        return
    history = backup_root.parent / BACKUP_HISTORY_DIR / backup_root.name
    history.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    backup_root.replace(history / stamp)
    snapshots = sorted(p for p in history.iterdir() if p.is_dir())
    for old in snapshots[:-BACKUP_HISTORY_KEEP]:
        shutil.rmtree(old, ignore_errors=True)


def pristine_backup_dir(game: str, registry: "VerificationRegistry") -> Path:
    return registry.data_dir / "backups" / (_backup_slug(game) + PRISTINE_SUFFIX)


def restore_pristine_backup(
    game: str,
    registry: "VerificationRegistry",
    install_path: Optional[str] = None,
    process_lister: Optional[ProcessLister] = None,
    registry_backend: Any = None,
) -> Dict[str, Any]:
    """Restore the config files saved before Game Tuner's first write.

    Every file is written back byte-for-byte and checked by SHA-256.  Files
    that did not exist before the first write (``file: null``) are removed.
    Refused while the game is running when *install_path* is given.
    """
    ensure_game_not_running(install_path, process_lister, game=game)
    pristine = pristine_backup_dir(game, registry)
    manifest_path = pristine / BACKUP_MANIFEST_NAME
    if not manifest_path.is_file():
        raise VerificationError("pristine_backup_not_found")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    entries = list(manifest.get("files", []))
    # Verify every backup file before touching anything on disk.
    payloads: Dict[str, bytes] = {}
    for entry in entries:
        if entry.get("file") is None:
            continue
        if entry.get("registry"):
            raw = (pristine / str(entry["file"])).read_bytes()
            if sha256_bytes(raw) != entry.get("sha256"):
                raise VerificationError(f"pristine_backup_corrupt:{entry['file']}")
            payloads[str(entry["file"])] = raw
            continue
        data = (pristine / str(entry["file"])).read_bytes()
        if sha256_bytes(data) != entry.get("sha256"):
            raise VerificationError(f"pristine_backup_corrupt:{entry['file']}")
        payloads[str(entry["file"])] = data
    restored: List[Dict[str, Any]] = []
    for entry in entries:
        if entry.get("registry"):
            snap = json.loads(payloads[str(entry["file"])].decode("utf-8"))
            left = registry_io.restore_snapshot(snap, registry_backend or registry_io.default_backend())
            if left:
                raise VerificationError(f"pristine_restore_mismatch:{entry['registry']}")
            restored.append({"path": entry["registry"], "status": "restored"})
            continue
        target = Path(str(entry["path"]))
        if entry.get("file") is None:
            target.unlink(missing_ok=True)
            restored.append({"path": str(target), "status": "removed"})
            continue
        atomic_write_bytes(target, payloads[str(entry["file"])])
        if sha256_bytes(target.read_bytes()) != entry["sha256"]:
            raise VerificationError(f"pristine_restore_mismatch:{target}")
        restored.append({"path": str(target), "status": "restored", "sha256": entry["sha256"]})
    return {"status": "ok", "game": game, "backup": str(pristine), "files": restored}


def backup_and_write(
    game: str,
    platform: str,
    game_version: str,
    config_files: List[Dict[str, Any]],
    settings: Dict[str, str],
    write: Callable[[str, List[Dict[str, Any]], Dict[str, str]], List[Dict[str, Any]]],
    registry: VerificationRegistry,
    install_path: Optional[str] = None,
    process_lister: Optional[ProcessLister] = None,
    registry_backend: Any = None,
    anticheat_detector: Optional[Callable[[str], Iterable[str]]] = None,
) -> List[Dict[str, Any]]:
    """Write only verified configs, restoring the backup if validation fails.

    When *install_path* is given, the write is refused while any process from
    that folder is running (the game would overwrite the change on exit).
    """
    if not registry.test_write_enabled():
        raise VerificationError("test_write_consent_required")
    ensure_game_not_running(install_path, process_lister, game=game)
    gta = "grand theft auto v enhanced" in game.casefold()
    refreshed_files: List[Dict[str, Any]] = []
    for config_file in config_files:
        refreshed = dict(config_file)
        path = Path(str(config_file.get("expanded_path", "")))
        if config_file.get("type") == "registry":
            if config_file.get("found"):
                reg_path = _registry_path(config_file)
                try:
                    fresh = registry_io.read_key_as_json(reg_path, registry_backend or registry_io.default_backend())
                except (OSError, registry_io.RegistryWriteError) as exc:
                    raise VerificationError("registry_read_failed") from exc
                refreshed.update({"content": fresh["content"], "found": fresh["found"], "registry_path": reg_path})
        else:
            if path.is_file():
                try:
                    refreshed["content"] = (
                        path.read_bytes().decode("utf-8") if gta
                        else path.read_text(encoding="utf-8", errors="replace")
                    )
                    refreshed["found"] = True
                except (OSError, UnicodeError):
                    refreshed["content"] = None
                    refreshed["found"] = False
            else:
                refreshed["content"] = None
                refreshed["found"] = False
        refreshed_files.append(refreshed)
    config_files = refreshed_files
    fingerprint = game_structural_fingerprint(game, config_files)
    _check_write_rule(game, platform, game_version, fingerprint, config_files, settings, registry)
    game_consent = getattr(registry, "game_consent_granted", None)
    if callable(game_consent) and not game_consent(game, platform, game_version):
        raise VerificationError("game_consent_required")
    ensure_anticheat_reviewed(
        install_path, (registry.status_for(game, platform, game_version, fingerprint) or {}).get("rule"),
        settings, anticheat_detector,
    )
    if gta or (game.casefold() == "forza horizon 6" and set(settings) == {"quick_preset"}):
        preflight_write(game, platform, game_version, config_files, settings, registry)
    if (
        "forza" in game.lower()
        and settings.get("vsync") == "On"
        and settings.get("frame_limit") == "Unlimited"
    ):
        raise VerificationError("forza_incompatible_settings:vsync_on_unlimited")
    if (
        "f1" in game.lower()
        and "25" in game.lower()
        and settings.get("frame_generation") not in (None, "", "Off", "N/A")
        and settings.get("screen_mode") == "Fullscreen"
    ):
        raise VerificationError("f1_incompatible_settings:frame_generation_fullscreen")

    backup_root = registry.data_dir / "backups" / _backup_slug(game)
    staging = backup_root.with_name(backup_root.name + ".new")
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True, exist_ok=True)
    # Exact on-disk bytes of every file we may touch.  Rollback always writes
    # these bytes back; it never re-encodes the decoded text view.
    originals: List[tuple[Path, bytes]] = []
    backup_entries: List[Dict[str, Any]] = []
    for index, config_file in enumerate(config_files):
        path = Path(str(config_file.get("expanded_path", "")))
        content = config_file.get("content")
        if path.is_file() and isinstance(content, str):
            data = path.read_bytes()
            if _text_view(data, exact=gta) != _text_view(content, exact=gta):
                shutil.rmtree(staging, ignore_errors=True)
                raise VerificationError("config_changed_during_write")
            backup_file = staging / f"{index}-{path.name}"
            shutil.copy2(path, backup_file)
            if backup_file.read_bytes() != data:
                shutil.rmtree(staging, ignore_errors=True)
                raise VerificationError("backup_copy_mismatch")
            originals.append((path, data))
            backup_entries.append({"file": backup_file.name, "path": str(path), "sha256": sha256_bytes(data)})

    auxiliary_originals: List[tuple[Path, Optional[bytes]]] = []
    for index, auxiliary_path_text in enumerate(forza_auxiliary_paths(config_files)):
        auxiliary_path = Path(auxiliary_path_text)
        if auxiliary_path.is_file():
            backup_file = staging / f"auxiliary-{index}-{auxiliary_path.name}"
            shutil.copy2(auxiliary_path, backup_file)
            data = auxiliary_path.read_bytes()
            auxiliary_originals.append((auxiliary_path, data))
            backup_entries.append({"file": backup_file.name, "path": str(auxiliary_path), "sha256": sha256_bytes(data)})
        else:
            auxiliary_originals.append((auxiliary_path, None))
            backup_entries.append({"file": None, "path": str(auxiliary_path), "sha256": None})

    registry_snapshots: List[Dict[str, Any]] = []
    for index, config_file in enumerate(config_files):
        if config_file.get("type") != "registry" or not config_file.get("found"):
            continue
        reg_path = _registry_path(config_file)
        try:
            snap = registry_io.snapshot(reg_path, registry_backend or registry_io.default_backend())
        except (OSError, registry_io.RegistryWriteError) as exc:
            shutil.rmtree(staging, ignore_errors=True)
            raise VerificationError("registry_snapshot_failed") from exc
        snap_name = f"registry-{index}.json"
        (staging / snap_name).write_text(json.dumps(snap, indent=2), encoding="utf-8")
        registry_snapshots.append(snap)
        backup_entries.append({"registry": reg_path, "file": snap_name, "sha256": sha256_bytes((staging / snap_name).read_bytes())})

    backup_manifest = {
        "format_version": 1,
        "game": game,
        "platform": platform,
        "game_version": game_version,
        "client_version": getattr(registry, "client_version", None),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "files": backup_entries,
    }
    (staging / BACKUP_MANIFEST_NAME).write_text(json.dumps(backup_manifest, indent=2), encoding="utf-8")
    _ensure_pristine_backup(backup_root, staging)

    def _rollback() -> None:
        failures: List[str] = []
        for path, data in originals:
            try:
                if not path.is_file() or path.read_bytes() != data:
                    atomic_write_bytes(path, data)
                if path.read_bytes() != data:
                    failures.append(str(path))
            except OSError:
                failures.append(str(path))
        for path, data in auxiliary_originals:
            try:
                if data is None:
                    path.unlink(missing_ok=True)
                elif not path.is_file() or path.read_bytes() != data:
                    atomic_write_bytes(path, data)
                    if path.read_bytes() != data:
                        failures.append(str(path))
            except OSError:
                failures.append(str(path))
        for snap in registry_snapshots:
            try:
                left = registry_io.restore_snapshot(snap, registry_backend or registry_io.default_backend())
            except (OSError, registry_io.RegistryWriteError):
                left = ["restore_error"]
            if left:
                failures.append(f"{snap['path']}:{','.join(left)}")
        if failures:
            # Keep the staging copy: it is now the only safe copy of the originals.
            raise VerificationError(f"write_rollback_failed:backup_at:{staging}")
        shutil.rmtree(staging, ignore_errors=True)

    try:
        result = _write_gta_enhanced_settings(config_files, settings) if gta else write(game, config_files, settings)
    except BaseException:
        _rollback()
        raise
    expected = {key: value for key, value in settings.items() if value is not None}
    reread = []
    for path, _ in originals:
        try:
            content = path.read_bytes().decode("utf-8") if gta else path.read_text(encoding="utf-8")
            reread.append({"expanded_path": str(path), "found": True, "content": content})
        except (OSError, UnicodeError):
            pass
    for snap in registry_snapshots:
        try:
            reread.append(registry_io.read_key_as_json(snap["path"], registry_backend or registry_io.default_backend()))
        except (OSError, registry_io.RegistryWriteError):
            pass
    parsed = extract_key_settings(game, reread)
    def _setting_matches(key: str, expected_value: Any) -> bool:
        actual_value = str(parsed.get(key))
        expected_text = str(expected_value)
        if key == "resolution":
            expected_text = expected_text.split(" (", 1)[0]
        if key == "frame_limit" and "cyberpunk" in game.lower():
            return actual_value.removesuffix(" FPS") == expected_text.removesuffix(" FPS")
        if key == "upscaling" and "cyberpunk" in game.lower():
            aliases = {"FSR2": "FSR 2.1", "FSR3": "FSR 3"}
            return aliases.get(actual_value, actual_value).casefold() == aliases.get(expected_text, expected_text).casefold()
        if key == "quick_preset" and game.lower().find("f1") >= 0 and game.lower().find("25") >= 0:
            return actual_value in {expected_text, f"Custom ({expected_text})"}
        return actual_value == expected_text

    valid = all(_setting_matches(key, value) for key, value in expected.items())
    if gta:
        valid = (
            valid and len(result) == 1 and result[0].get("status") == "ok"
            and Path(result[0]["path"]) == originals[0][0]
            and originals[0][0].read_bytes() != originals[0][1]
        )
    if not valid:
        _rollback()
        raise VerificationError("write_validation_failed_restored")

    _rotate_backup(backup_root)
    staging.replace(backup_root)
    return result
