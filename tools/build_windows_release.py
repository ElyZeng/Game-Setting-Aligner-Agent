#!/usr/bin/env python3
"""Build a complete Windows release bundle.

This command is intentionally release-oriented: it builds the PyInstaller
bundle, creates a SHA-256 file, obtains the verification manifest assets, and
validates that all four deliverables exist before returning success.

Examples:
    python tools/build_windows_release.py --version 0.07.4
    python tools/build_windows_release.py --version 0.07.4 --rules-dir release-assets/verification-rules-v1.2.1
    python tools/build_windows_release.py --version 0.07.4 --rules-release verification-rules-v1.2.1

It does not create a GitHub Release. Upload the four files from the printed
output only after reviewing the generated bundle.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = REPO_ROOT / "release-output"
RULE_FILES = ("verified-games.json", "verified-games.json.sha256")
PRODUCT_NAME = "Game-Setting-Aligner-Agent"
ARCHIVE_NAME = f"{PRODUCT_NAME}-windows-x64"


def run(command: list[str], *, cwd: Path = REPO_ROOT) -> None:
    print("+", " ".join(str(part) for part in command))
    subprocess.run(command, cwd=cwd, check=True)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_app_version() -> str:
    main_text = (REPO_ROOT / "main.py").read_text(encoding="utf-8")
    marker = '__version__ = "'
    start = main_text.index(marker) + len(marker)
    return main_text[start:main_text.index('"', start)]


def synthesize_rules_from_profiles(output: Path, client_version: str) -> None:
    """Generate verified-games.json (+ .sha256) from built-in profiles and GTA candidate rule."""
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    from datetime import datetime, timezone
    from config_manager.profiles.loader import load_all
    from config_manager.verification import (
        MANIFEST_FORMAT_VERSION,
        _LEVEL_ORDER,
        _LEVEL_TO_STATUS,
        validate_manifest as _validate_manifest_schema,
    )

    games: list[dict] = []
    gta_candidate_path = REPO_ROOT / "release-review" / "gta-upscaling-correction-rule-candidate.json"
    gta_rules: list[dict] = []
    if gta_candidate_path.is_file():
        gta_rules = json.loads(gta_candidate_path.read_text(encoding="utf-8"))

    for profile in load_all().values():
        game_title = profile.match_names[0]
        if profile.id == "grand-theft-auto-v-enhanced" and gta_rules:
            games.extend(gta_rules)
            continue
        main_file = profile.files.get("main")
        pattern = Path(main_file.path).name if (main_file and main_file.codec != "registry") else ""
        config_patterns = [pattern] if pattern else []
        if not profile.verified:
            games.append({
                "game": game_title,
                "platform": "*",
                "version": "unknown",
                "fingerprint": "*",
                "status": "read_verified",
                "config_patterns": config_patterns,
                "supported_settings": [],
                "reader_id": profile.parser_fn or "existing-parser",
                "writer_id": None,
            })
            continue
        for entry in profile.verified:
            worst = min(entry.levels.values(), key=lambda lvl: _LEVEL_ORDER[lvl])
            status = _LEVEL_TO_STATUS[worst]
            rule: dict = {
                "game": game_title,
                "platform": entry.platform,
                "version": entry.version,
                "fingerprint": entry.fingerprint or "*",
                "status": status,
                "config_patterns": config_patterns,
                "supported_settings": sorted(entry.levels.keys()),
                "reader_id": profile.parser_fn or "existing-parser",
                "writer_id": profile.writer_id or profile.writer_fn or "profile-writer",
            }
            if profile.supported_values:
                rule["supported_values"] = dict(profile.supported_values)
            games.append(rule)

    manifest = {
        "format_version": MANIFEST_FORMAT_VERSION,
        "manifest_version": f"1.3.0",
        "published_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "generator_version": client_version,
        "minimum_client_version": "0.05.1",
        "games": games,
    }
    _validate_manifest_schema(manifest, client_version)
    manifest_path = output / RULE_FILES[0]
    checksum_path = output / RULE_FILES[1]
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    checksum_path.write_text(f"{sha256(manifest_path)}  {RULE_FILES[0]}\n", encoding="ascii")


def prepare_rules(output: Path, rules_dir: Path | None, rules_release: str | None, client_version: str = "1.0.0") -> None:
    if rules_dir and rules_release:
        raise ValueError("choose only one of --rules-dir or --rules-release")
    source_dir = rules_dir
    temporary_dir: Path | None = None
    try:
        if rules_release:
            gh = shutil.which("gh") or shutil.which("gh.exe")
            if not gh:
                raise RuntimeError("GitHub CLI is required for --rules-release")
            temporary_dir = Path(tempfile.mkdtemp(prefix="game-tuner-rules-"))
            run([gh, "release", "download", rules_release, "--repo", "ElyZeng/Game-Setting-Aligner-Agent", "--pattern", "verified-games.json", "--pattern", "verified-games.json.sha256", "--dir", str(temporary_dir), "--clobber"])
            source_dir = temporary_dir
        if source_dir is None:
            synthesize_rules_from_profiles(output, client_version)
            return
        for name in RULE_FILES:
            source = source_dir / name
            if not source.is_file():
                raise FileNotFoundError(f"missing verification asset: {source}")
            shutil.copy2(source, output / name)
    finally:
        if temporary_dir:
            shutil.rmtree(temporary_dir, ignore_errors=True)


def validate_manifest(output: Path) -> None:
    manifest_path = output / "verified-games.json"
    checksum_path = output / "verified-games.json.sha256"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    expected = checksum_path.read_text(encoding="ascii").split()[0].lower()
    actual = sha256(manifest_path)
    if expected != actual:
        raise ValueError(f"verification manifest checksum mismatch: expected {expected}, got {actual}")
    if not manifest.get("games"):
        raise ValueError("verification manifest has no games")


def build(args: argparse.Namespace) -> Path:
    version = args.version or read_app_version()
    output = args.output_dir.resolve()
    output.mkdir(parents=True, exist_ok=True)
    zip_path = output / f"{ARCHIVE_NAME}.zip"
    checksum_path = output / f"{ARCHIVE_NAME}.zip.sha256"
    build_dir = REPO_ROOT / "build"
    dist_dir = REPO_ROOT / "dist"

    run([sys.executable, "-m", "pytest", "-q"])
    run([
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean", "--windowed",
        "--name", PRODUCT_NAME,
        "--add-data", "cache;cache",
        "--add-data", "config_manager/profiles;config_manager/profiles",
        "main.py",
    ])
    if zip_path.exists():
        zip_path.unlink()
    shutil.make_archive(str(zip_path.with_suffix("")), "zip", root_dir=dist_dir, base_dir=PRODUCT_NAME)
    checksum_path.write_text(f"{sha256(zip_path)}  {zip_path.name}\n", encoding="ascii")
    prepare_rules(output, args.rules_dir, args.rules_release, version)
    validate_manifest(output)

    expected = [zip_path, checksum_path, output / RULE_FILES[0], output / RULE_FILES[1]]
    missing = [str(path) for path in expected if not path.is_file()]
    if missing:
        raise FileNotFoundError("release bundle incomplete: " + ", ".join(missing))
    print(f"Release version: {version}")
    print("Release assets:")
    for path in expected:
        print(f"  {path} ({path.stat().st_size} bytes)")
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", help="Version label for the build report; defaults to main.py __version__")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    rules = parser.add_mutually_exclusive_group(required=False)
    rules.add_argument("--rules-dir", type=Path)
    rules.add_argument("--rules-release", help="GitHub Release tag containing verification assets")
    args = parser.parse_args()
    build(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
