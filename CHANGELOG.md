# Changelog

# v1.0.0 (2026-12-08)

### Added
- **Global Settings `Quick Preset` & Unmapped Game Reporting** (`gui/app.py`, `config_manager/settings_parser.py`): enabled `Quick Preset` selection (`GLOBAL_QUICK_PRESET_OPTIONS`) in the Global Settings panel and updated Global Apply (`_classify_global_apply_rows`) to list both applicable games and installed games that cannot be mapped (with specific reasons and each game's supported options).
- **007 First Light** (`config_manager/profiles/007-first-light.json`): new Glacier 2 Registry-backed profile (`HKCU\Software\IO Interactive\007 First Light`), extending `_parse_registry_json` and `_write_registry_json` to support `ResolutionWidth/Height`, `VSyncInterval` (`Unlimited` / `Half Refresh Rate`), `SuperSampling`, `SSAAMethod` (`Off`/`DLSS`/`FSR`/`XeSS`), `DLSSQuality`, `FSRResolution`, `DLSSFrameGen`/`FSRFrameGen`, and `QualityProfile` (`Minimum`/`Low`/`Medium`/`High`/`Ultra`). Installed and live-verified on `.9` (exe version `1.3.2.0`, fingerprint `cc07bfae...`): 22/22 Round A cases PASS + Round B live launch/window-size/persistence check (`L3` for resolution/screen_mode/vsync/frame_limit/quick_preset, `L2` for upscaling/upscaling_mode/frame_generation).
- **Indiana Jones and the Great Circle** (`config_manager/profiles/indiana-jones-and-the-great-circle.json`): new Motor / idTech profile for `%USERPROFILE%\Saved Games\MachineGames\TheGreatCircle\base\TheGreatCircleConfig.local` (matching both `"Indiana Jones and the Great Circle"` and `"Indiana Jones and The Great Circle"`), reusing idTech `.local` cvar parser/writer (`doom_dark_ages_parse`/`doom_dark_ages_write`) + unit tests.
- **Crimson Desert** (`config_manager/profiles/crimson-desert.json`): new BlackSpace Engine XML profile for `%LOCALAPPDATA%\Pearl Abyss\CD\save\user_engine_option_save.xml` (`_parse_crimson_desert_xml`/`_write_crimson_desert_xml`) + unit tests.
- **Death Stranding 2: On the Beach** (`config_manager/profiles/death-stranding-2.json`): extended `_write_registry_json` (`PICO`/`Dynamic`, `DynamicResolutionTargetFPS` target-FPS strings, `FrameGen`) and added `verified[]` (`L3` / `write_verified` for version `1.10.89.0`, fingerprint `aba50dc2...`) after passing 23/23 Round A cases + Round B live launch/window/persistence check on `.9`.
- **Horizon Zero Dawn™ Remastered** (`config_manager/profiles/horizon-zero-dawn-remastered.json`): populated `HKCU\Software\Guerrilla Games\Horizon Zero Dawn Remastered\Graphics` on `.9` via first launch, added `required_keys` and `verified[]` (`L3` / `write_verified` for version `1.5.89.0`, fingerprint `e3ca7b74...`) after passing 43/43 Round A cases + Round B live launch/process-guard/persistence check on `.9`.
- **Street Fighter 6** (`config_manager/profiles/street-fighter-6.json`): added dedicated RE Engine INI writer (`_write_sf6_ini` / `sf6_write`) mapping `resolution` to `DisplayModeN_Width/Height` (`FullScreenDisplayMode`), `screen_mode` to `FullScreenMode`/`WindowMode`, `vsync` to `VSync`, `frame_limit` to `MaxFramerate`, `upscaling` to `UpscaleType`, and `quick_preset` to `GlobalSettings`. Added `verified[]` (`L3` / `write_verified` for version `1.0.0.34`, fingerprint `26b2a3a8...`) after passing 26/26 Round A cases + Round B live launch/window-size/persistence check on `.9`.

# Unreleased (feature/hogwarts-sottr-expedition33-support)

### Added
- **Hogwarts Legacy** (`config_manager/profiles/hogwarts-legacy.json`): new declarative profile, dedicated parser (`_parse_hogwarts_legacy`), writer (`_write_hogwarts_legacy_ini`), and sidecar (`hogwarts_saved_user_options_sidecar` for `Saved\SaveGames\<uid>\SavedUserOptions.sav`) supporting `UpscaleMode` (`EUpscaleMode` enum for XeSS, FSR 1/2/3, DLSS, NIS, Off) + `bIsUpscaleModeModified`, `NvidiaFrameGeneration`, `bFrameRateUncapped` + `FrameRateLimit` (including UE CDO default omission handling), `DesiredScreenWidth/Height`, and `quick_preset` across `GPUConfigPreset` + all 11 `ScalabilityGroups` `sg.*Quality` keys. Scoped `game_structural_fingerprint` and diagnostic package selection to `GameUserSettings.ini`. Verified 22/22 Round A cases + Round B live launch/persistence (`L3` / `write_verified`) on `.9` (Steam builds 26175237 & 26707981).
- **Shadow of the Tomb Raider** (`config_manager/profiles/shadow-of-the-tomb-raider.json`): extended `_parse_registry_json` and `_write_registry_json` to support SOTTR's `XESS` (`1..4` = Performance/Balanced/Quality/Ultra Quality), `DLSS` (`1..4` = Performance/Balanced/Quality/Ultra Performance), `CAS` (`0..1`), `ForceHalfRefreshRate` (`Unlimited` / `Half Refresh Rate`), and `UserWindowWidth/Height`. Added `verified[]` (`L3` / `write_verified` for version `1.0`, fingerprint `db59e22d...`) after passing 17/17 Round A cases + Round B live Win32 Setup dialog verification and persistence check on `.9`.
- **Clair Obscur: Expedition 33** (`config_manager/profiles/clair-obscur-expedition-33.json`): added dedicated writer (`_write_expedition_33_ini` / `expedition_33_write`) patching `sg.*Quality` keys for `quick_preset`, `CurrentSelectedUpscaler` + `CurrentSelectedUpscalerQualityMode`, and `CurrentSelectedFrameGenerationMode`. Verified 20/20 Round A cases + Round B live launch/exit persistence on `.9` (Steam build 23765773; `L3` for resolution/screen_mode/dynamic_resolution/upscaling/upscaling_mode/frame_generation, `L2` for vsync/frame_limit/quick_preset which the game syncs from `SharedGameUserSettings.sav`).
- **DOOM: The Dark Ages** (`config_manager/profiles/doom-the-dark-ages.json`): new idTech 8 profile, parser (`_parse_doom_dark_ages`) and writer (`_write_doom_dark_ages`) for `DOOMTheDarkAgesConfig.local` (added `.local` to `_CONFIG_EXTENSIONS`), supporting `r_windowWidth/Height`, `r_fullscreen`, `r_swapInterval`, `com_adaptiveTickMaxHz`, `rs_enable`, `r_xessEnabled` + `r_xessQuality`, `r_streamlineDLSS` + `r_dlssQuality`, `r_amdfsrQuality`, and `r_amdffxFGMode` / `r_streamlineDLSSGMode`. Verified 22/22 Round A cases + Round B live launch/window-size/persistence (`L3` / `write_verified`) on `.9` (version `1, 0, 0, 1`).
- **Dota 2** (`config_manager/profiles/dota-2.json`): new Source 2 multi-file profile (`Dota 2` / `DOTA2`), parser (`_parse_dota2`), writer (`_write_dota2_video`), and convars sidecar (`source2_convars_sidecar` for `fps_max`), plus updated `wiki_cache.json` paths for `userdata\<uid>\570\local\cfg\video.txt`. Verified 11/11 Round A cases + Round B live launch/window-size/persistence (`L3` / `write_verified`) on `.9` (Steam build 27219811).
- **Counter-Strike 2** (`config_manager/profiles/cs2.json`): fixed legacy `setting.mat_vsync` / `setting.mat_vsync_mode` write mismatch, wired `source2_convars_sidecar` for `frame_limit` (`fps_max`), scoped structural fingerprint to `cs2_video.txt`, and verified 15/15 Round A cases + Round B live launch/window-size/persistence (`L3` / `write_verified`) on `.9` (Steam build 26879581).
- **F1® 25** (`config_manager/profiles/f1-25.json`): added `verified[]` entry for version `1,0,145,2472` and `EA Javelin` anti-cheat review after passing 19/19 Round A cases + pristine restore on `.9` (`L2` / `write_candidate`).

# Unreleased (feature/game-profiles)

### Added
- A declarative, JSON-based game profile system (`config_manager/profiles/*.json`, loaded and schema-validated at startup by `config_manager/profiles/loader.py`) replaces the need to hand-edit several hardcoded per-game `if "game name" in name` dispatch sites every time a new game is added. A profile declares its name-matching rule, config file layout, parser/writer function names, optional `verified[]` per-setting confidence levels, anti-cheat review status, and (for games with extra write-time requirements) a `parse_mode`, `write_side_effect_fn`, `writer_id` and `supported_values` allow-list.
- Profile-first dispatch: settings read (`extract_key_settings`), settings write (`write_settings`) and verification status (`VerificationRegistry.status_for`) all try a matching profile first; if no profile's name-matching rule matches exactly, they fall back to the original rule/dispatch logic unchanged.
- 11 games migrated to profiles: Black Myth: Wukong (retail + Benchmark Tool, separate profiles), F1® 25, Counter-Strike 2, Forza Horizon 6, Cyberpunk 2077, Grand Theft Auto V Enhanced, Street Fighter 6, Clair Obscur: Expedition 33, Horizon Zero Dawn™ Remastered, Shadow of the Tomb Raider.
- Five of the eleven (Grand Theft Auto V Enhanced, Street Fighter 6, Clair Obscur: Expedition 33, Horizon Zero Dawn™ Remastered, Shadow of the Tomb Raider) are **intentionally read-only profiles** (`writer_fn: null`): each already had a guarded or non-existent write path before this migration (GTA routes writes through its own `backup_and_write`-level guarded writer entirely outside `write_settings()`; the other four never had a working writer at all, confirmed by direct code reading rather than assumed from prior docs, since two of them — Street Fighter 6 and Expedition 33 — turned out to have a stale/misleading "read-only" assumption in earlier internal notes that didn't match what the dispatch code actually did). Declaring these as profiles with no `writer_fn` reproduces the exact pre-migration write behavior (verified by dedicated regression tests), without opening any new write path. **These five count as fully migrated** — "migrated" means the profile correctly and declaratively reproduces the game's actual (possibly read-only) read/write behavior, not that every game must gain new write capability.
- `process_ignore`: a profile may list auxiliary process names (e.g. Black Myth's `EpicWebHelper.exe`) that should not be treated as "the game is running" by the write-guard in `config_manager/process_guard.py`/`verification.ensure_game_not_running()`.
- Registry-backed profiles (Horizon Zero Dawn™ Remastered, Shadow of the Tomb Raider) are read via `registry_parse`; the profile-first write-dispatch branch in `write_settings()` now correctly routes registry-shaped `config_files` entries (as produced by `config_manager/config_exporter.py`) to `registry_io`, instead of indexing a `expanded_path` key those entries never have.

### Changed / architecture note
- The original plan for this migration (see internal P1 handoff notes) called for deleting the legacy per-game name-matching dispatch once every game had a profile. **That plan has been revised**: the legacy dispatch in `settings_parser.py`/`settings_writer.py` is being kept permanently, because it is not solely "pre-migration leftover code" — it is also the active fallback for game-name variants that were deliberately excluded from any profile's exact match list for lack of real-machine verification evidence (e.g. `"Forza Horizon 5"` / bare `"Forza"`, `"F1 25"` without the ® mark, `"CS2"` as opposed to the full `"Counter-Strike 2"`). Removing that fallback would silently drop support for those variants. The legacy dispatch therefore remains as a documented, permanent safety net for unverified name variants; it is not considered unfinished or dead code. Extending a profile's match list to absorb a specific variant (once that variant has real-machine evidence) remains a valid, separate follow-up per game.
- Adding a new game going forward should be done by authoring a profile JSON file (see "Adding a new game" in README.md), not by adding new branches to the legacy dispatch functions.

# Unreleased (fix/write-safety)

### Security / Safety
- Config writes are atomic: data goes to a temporary file in the same folder, is flushed to disk and then replaces the original, so a crash or power loss can no longer leave a half-written file. Existing line endings (LF/CRLF) and UTF-8 BOM are kept.
- Rollback after a failed or unverifiable write restores the exact original bytes (previously the decoded text was written back, which could alter non-UTF-8 bytes and line endings). A writer exception now also triggers rollback, and a failed rollback keeps the verified copy and reports where it is.
- Writes are refused if the config file changed between reading and backing it up (`config_changed_during_write`).
- The copy taken before Game Tuner's first write to a game is kept permanently (`backups/<game>.pristine`); the previous five rolling backups are kept under `backups/history/`. New "Restore Original" button and `restore-original` CLI command restore it byte-for-byte with SHA-256 checks.
- Writes and restores are refused while any process from the game's install folder is running (`game_running:<exe>`); if the process list cannot be read the write is refused (`process_check_failed`).
- External HTTP API: `/apply` now uses the same guarded write as the GUI/CLI (consent, rules, running check, backup, rollback) and ignores caller-supplied `config_files`; `/apply`, `/import` and `/export` require the `X-GameTuner-Token` header; CORS headers removed, non-loopback `Host` headers and bind addresses refused; `/export` writes only into the Game Tuner exports folder; `/import` blocks GTA packages like the CLI.
- The GUI no longer falls back to an unguarded write when no guarded write path is available.
- Added DISCLAIMER.md and a README notice.
- Writes need the current disclaimer to be accepted (`DISCLAIMER_VERSION`; older acceptances are asked again) and a per-game consent for the exact game, platform and version (`game-consent.json`). The GUI asks once per game/version; `apply --confirm-test-write` records it for the named game.
- Every written value must be one the game itself offers: the rule's `supported_values` when present, otherwise the same per-game option lists the GUI uses (`write_value_not_allowed`).
- Games with anti-cheat components in their install folder (EasyAntiCheat, BattlEye, EA Javelin, GameGuard, XIGNCODE3, Anti-Cheat Expert, PunkBuster, mhyprot) are read-only unless the rule carries an approved review whose recorded components match exactly; writes are then limited to the reviewed scope.
- Registry writes: only changed values are written, each keeps its existing type, only DWORD/QWORD/SZ/EXPAND_SZ values that already exist can be written; keys are snapshotted, read back and restored on failure, and included in the pristine backup. Registry entries now use their `registry_path` (previously the writer failed on a missing `expanded_path`).
- The writer is no longer guessed from a file extension (any `.xml` used to go to the Forza writer, any `.ini` to the Unreal writer); Street Fighter 6 stays read-only.
- Config package imports back up every file they overwrite (`backups/imports/<time>/`) and use atomic writes.

---

# v0.08.23 (2026-10-15)


### Added
- Black Myth: Wukong Benchmark Tool now has dedicated parser and writer mappings separate from the retail game.
- Benchmark writes support the verified resolution, screen mode, V-Sync, frame limit, upscaling method, frame generation, and fixed quick-preset values.

### Fixed
- Benchmark TSR, FSR, and XeSS values now use their observed stored enums, including method-specific Frame Generation availability.
- Super Sampling Clarity is read as its exact stored percentage, and Custom quality level `6` is parsed correctly.

### Validation
- Steam build 15365379 (fingerprint 3bb9659a…) passed a 21-case remote matrix: guarded write, parser read-back, byte-exact restore of all 29 snapshot files, and launch-and-exit persistence of every written value.
- In-game menu check: Windowed, 1280x720, 1600x900, V-Sync Off, Unlimited/30/60 FPS, upscaling/frame-generation combinations and four quick presets match the menu. Resolutions above the 1920x1080 desktop mode and 144/240 FPS persist in the file but the menu shows 1920x1080 and 120; these values need confirmation before a write rule allows them.

---

# v0.08.22 (2026-10-05)

### Fixed
- GTA V Enhanced can apply Upscaling Method and its selected Mode together; the mode is checked against the target method without relaxing frame-generation or unrelated-setting guards.
- AMD FSR 1 now offers all four game-observed modes: Ultra Quality, Quality, Balanced, and Performance. The reader and guarded writer use the corresponding saved XML values.

### Validation
- Verification rules v1.2.25 replace only the exact GTA Steam rule to allow Ultra Quality. The rule remains `write_candidate` and requires the exact game version and structural fingerprint plus explicit test-write consent.
- A real-file Ultra Quality write passed preflight, backup, parser read-back, and byte-exact independent restoration to the original FSR 1 Balanced state. Writer-origin in-game restart persistence has not been tested.

---

# v0.08.21 (2026-10-05)

### Added
- Grand Theft Auto V Enhanced Steam build 1.0.1158.16 exposes Upscaling Method, dependent Upscaling Mode, and six observed Quick Preset values through guarded writes. Preset writes update the complete 67-field game-saved signature instead of only the preset label.
- Verification rules v1.2.24 retain the existing GTA controls and all other v1.2.23 rules, adding these three options only for the exact Steam version and structural fingerprint. The rule remains `write_candidate` and requires explicit test-write consent.

### Validation
- All six presets passed real-file preflight, Apply, parser read-back, backup, and exact independent High restoration. Very High and Very High with Ray Tracing also matched the game UI after restart; the other four values have not each been tested for writer-origin restart persistence.
- Upscaling Method and Mode writes remain restricted to their observed values and valid method-specific dependencies.

---

# v0.08.18 (2026-10-04)

### Added
- Forza Horizon 6 Steam build 6.440.853.0 can preflight and test-write six sampled Version 52 graphics presets (Very Low, Low, Medium, High, Ultra, Extreme) under its exact structural fingerprint.
- Preset writes synchronize 27 coupled graphics attributes and verify the resulting preset signature on read-back. The 1.2.21 rule replaces only the matching Forza entry in the checksum-verified 1.2.20 manifest and requires client v0.08.18 or newer.

### Safety
- Forza remains `write_candidate`, not write-verified. Writes require explicit test-write consent, an exact rule and allowed value, a complete Version 52 XML file and `fullscreen_choice` sidecar, and a successful preflight before backup or modification.
- Validation covered disposable-file transitions for all six presets and a representative Ultra first-load/restart in game; the original High configuration was restored and checked. Steam may show a cloud synchronization warning after local changes.

---

# v0.08.17 (2026-10-01)

### Added
- Grand Theft Auto V Enhanced Steam build 1.0.1158.16 can read sampled graphics settings and preflight V-Sync and frame-limit writes under an exact structural fingerprint.
- A `write_candidate` rule limits test writes to individually sampled V-Sync and frame-limit values; it does not mark the game as write-verified.

### Safety
- GTA writes require an exact published rule, a per-value allowlist, and explicit test-write consent. A separate guarded baseline command checks byte-exact no-change restoration.
- Real-file Apply and in-game persistence have not yet been validated; other GTA settings remain read-only.

---

# v0.08.16 (2026-09-23)

### Fixed
- Black Myth: Wukong Quick Preset now leaves Ray Tracing quality independent, matching the game's observed Medium preset signature.
- Quick Preset read-back validates the ten preset-owned scalability groups while preserving the separate render percentage and ray-tracing level.

---

# v0.08.15 (2026-09-22)

### Fixed
- Black Myth: Wukong Quick Preset now synchronizes all game-consumed scalability groups instead of changing only the preset label.
- Guarded read-back reports `Custom` when the preset label disagrees with the underlying scalability values, preventing false-positive writes.
- Upscaling render percentage remains independent when applying a Quick Preset.

---

# v0.08.14 (2026-09-22)

### Fixed
- Black Myth: Wukong retail Upscaling Method now exposes the observed TSR, NXSR, FSR3, and XeSS options with their correct stored values.
- Frame Generation can be enabled only with XeSS; selecting another method forces it Off.
- Upscaling Mode now synchronizes both `sg.ResolutionQuality` and `UISettingData.ImageQuality`, preventing the game from restoring the previous render ratio.

---

# v0.08.13 (2026-09-22)

### Fixed
- Black Myth: Wukong verification now fingerprints only its writable `GameUserSettings.ini` structure.
- Unrelated keys created in `Engine.ini` no longer disable guarded writes; all detected files remain covered by backup and non-target safety checks.

---

# v0.08.12 (2026-09-22)

### Fixed
- Black Myth: Wukong now reports Dynamic Resolution as `N/A`; the retail game does not expose this as a supported graphics setting.
- Dynamic Resolution has been removed from Black Myth's write allowlist and GUI choices.

---

# v0.08.11 (2026-09-22)

### Added
- Black Myth: Wukong now reads and writes its percentage-based upscaling mode through `sg.ResolutionQuality`.
- Upscaling modes are displayed as a familiar quality tier plus the exact render ratio, such as `Performance (50%)` and `Balanced (66%)`.
- The Black Myth retail writer now covers Frame Limit, Upscaling Method/Mode, Frame Generation, and Quick Preset in addition to the three previously verified settings.

### Safety
- Black Myth returns to `write_candidate` while the five newly exposed settings complete live validation; both known structural fingerprints remain guarded.

---

# Verification Rules v1.2.12 (2026-09-22)

### Verified
- Black Myth: Wukong Resolution, Screen Mode, and V-Sync passed guarded Apply, in-game persistence, parser read-back, and restoration on Steam build 21393610.
- Both observed structural variants are now `write_verified`; all other Black Myth settings remain blocked.

---

# v0.08.10 (2026-09-22)

### Fixed
- Verification manifests now preserve multiple structural fingerprints for the same game, platform, and version.
- Black Myth: Wukong accepts both observed Steam build 21393610 structures before and after the game removes its transient desired-resolution keys.

### Safety
- Both Black Myth variants remain `write_candidate` and expose only Resolution, Screen Mode, and V-Sync.

---

# Verification Rules v1.2.10 (2026-09-22)

### Changed
- The Black Myth: Wukong write candidate now exposes every setting implemented by its dedicated retail writer: Resolution, Screen Mode, and V-Sync.
- Promotion requires separate live Apply, game persistence, parser read-back, and restore checks for all three settings.

---

# v0.08.9 (2026-09-22)

### Fixed
- Guarded writes now re-read file-backed configs immediately before fingerprint validation, backup, and writer execution.
- Exact-platform fingerprint mismatches are reported accurately instead of falling through to a built-in version mismatch.
- The Black Myth: Wukong V-Sync candidate uses the fingerprint produced by the GUI's complete 27-file detection set.

### Safety
- Black Myth remains `write_candidate` until V-Sync is repeated through the corrected live-disk validation path.
- The candidate continues to allow only V-Sync and only for Steam build 21393610.

---

# v0.08.8 (2026-09-21)

### Added
- Black Myth: Wukong Steam build 21393610 can test guarded V-Sync writes against its exact verified configuration fingerprint.
- Diagnostic export completion now provides an **Open Folder** action.

### Safety
- Black Myth writes synchronize both Unreal `bUseVSync` and `UISettingData.Vsync` while modifying only `GameUserSettings.ini`.
- Candidate controls follow each verification rule's `supported_settings` allowlist; unsupported settings are not offered for Apply.
- Older clients cannot install the Black Myth write-candidate rule.

### Validation
- Black Myth V-Sync passed writer-to-parser round-trip tests using synthetic and accepted anonymized real-game configs.
- Guarded write coverage confirms automatic backup and parser read-back.

---

# v0.08.7 (2026-09-17)

### Fixed
- Black Myth: Wukong Benchmark Tool now derives borderless output resolution from its base resolution and window scaling value.
- Black Myth: Wukong now preserves explicit display resolution instead of replacing it with image-quality data.
- Upscaling is consistently represented as separate Method and Mode settings across parsers, writers, the GUI, CLI, and HTTP API.
- F1 25 and Forza Horizon 6 verification rules now authorize the separate `upscaling_mode` setting.
- The reviewed rule source retains all current writable candidates: Cyberpunk 2077, F1 25, and Forza Horizon 6.

### Validation
- Full test suite: 305 passed.
- Every selectable upscaling Method/Mode combination for the three writable candidates passed writer-to-parser round-trip tests.
- The Windows x64 release archive and verification manifest checksums were validated.

---

# v0.08.6 (2026-09-17)

### Fixed
- Cyberpunk 2077 2.31 now reads string-based window modes correctly.
- Cyberpunk writes preserve the current JSON schema and synchronize dynamic-list indexes for verified display modes and resolutions.
- Cyberpunk VSync now exposes refresh-specific values such as `144`, `72`, `48`, and `36`, and writes their matching dynamic-list indexes.
- Cyberpunk Screen Mode now matches the game UI by offering only Windowed and Borderless Windowed.
- The active desktop resolution is labeled as recommended for proper window scaling.
- VSync choices are generated from the active refresh rate, including non-144/60 Hz displays.
- Dynamic Resolution and Frame Generation remain read-only until their current-version write semantics are verified.
- Cyberpunk Quick Preset options are now exposed consistently by the GUI, CLI, and HTTP API.
- Cyberpunk upscaling writes now synchronize the `ResolutionScaling` method and dynamic-list index.
- Cyberpunk 2.31 guarded writes now allow method-level upscaling and Quick Preset testing with automatic read-back restore.
- Cyberpunk FSR and XeSS dropdowns now expose their quality modes and synchronize each mode's value and dynamic-list index.
- Cyberpunk upscaling read-back now validates the selected quality mode, not only the upscaling method.
- Cyberpunk upscaling is now split into method and mode controls, distinguishing FSR 2.1, FSR 3, and XeSS.
- Cyberpunk mode choices now follow the selected method and include Native AA and Dynamic where supported.
- Cyberpunk 2.31 now reads and writes the renamed `MaximumFPS_Value` field while retaining legacy `MaximumFPS` compatibility.
- Cyberpunk Frame Limit now uses the game-native `Off` label instead of `Unlimited`, and guarded writes now authorize this setting.

### Validation
- Full test suite: 278 passed.
- Real Cyberpunk 2077 2.31 validation confirmed `Windowed` and `1920x1080` persist in the game UI.

---

# v0.08.5 (2026-09-16)

### Fixed
- F1 25 parser now reports `Custom (BasePreset)` when Frame Generation is enabled over a recognized base preset.
- Apply now refreshes the visible settings from the actual written config instead of displaying raw dropdown values.
- F1 25 Quick Preset is included in the guarded write rule and writer flow.
- F1 25 parser dispatch handles the registered `F1® 25` scanner name consistently.

### Validation
- Full test suite: 252 passed.
- Real GUI validation confirmed `Custom (Medium)` after applying Medium with Frame Generation enabled.

---

# v0.08.4 (2026-09-14)

### Fixed
- F1 25 automatically changes Fullscreen to Windowed when enabling AMD FSR3 or XeFG unless the user explicitly selects Borderless Windowed.
- F1 Frame Generation changes now preserve the game's valid Screen Mode constraint during Apply and read-back validation.

### Validation
- Full test suite: 247 passed.
- F1 writer and automatic Screen Mode compatibility tests passed.
- F1 25 base Write flow was manually validated; Quick Preset/preset Write was not tested and remains outside the current write rule.

---

# v0.08.3 (2026-09-14)

### Fixed
- F1 25 now limits Screen Mode to Windowed or Borderless Windowed while Frame Generation is enabled.
- The same F1 compatibility rule is enforced before writing, including non-GUI write callers.
- F1 Frame Generation writer mappings now support Off, AMD FSR3, and XeFG.

### Validation
- Full test suite: 244 passed.
- F1 Frame Generation/Screen Mode compatibility tests passed.

---

# v0.08.2 (2026-09-14)

### Fixed
- F1 25 GUI now exposes dedicated FSR/XeSS quality dropdown options.
- F1 25 Resolution writes are covered using the registered Steam scanner name `F1® 25`.

### Validation
- Full test suite: 240 passed.
- F1 writer and options focused tests: 15 passed.

---

# v0.08.1 (2026-09-14)

### Fixed
- F1 25 writer dispatch now recognizes the Steam scanner's `F1® 25` game name instead of falling back to the Forza XML writer.
- F1 25 Screen Mode and other XML writes now use the F1-specific writer and read-back validation correctly.

### Validation
- Full test suite: 238 passed.
- F1 writer tests passed with the real `F1® 25` scanner name.

---

# v0.08.0 (2026-09-14)

### Fixed
- Corrected F1 25 verification matching to use the complete `hardwaresettings` directory fingerprint used by the GUI scanner.
- F1 25 now reaches `write_candidate: verified` when its detected Steam version and config layout match the published rule.

### Validation
- Full test suite: 238 passed.
- Real GUI-style F1 25 scan matched the write candidate rule.

---

# v0.07.9 (2026-09-14)

### Added
- Added guarded F1 25 XML writing for resolution, screen mode, V-Sync, frame limit, and FSR/XeSS upscaling modes.
- Added F1 25 `write_candidate` verification coverage for the detected Steam build and structural fingerprint.

### Fixed
- Verification status now prefers exact platform/fingerprint rules over the built-in wildcard baseline.
- F1 25 XeSS and FSR quality modes are reported using their game-specific `aa_quality` mappings.

### Validation
- Full test suite: 238 passed.
- F1 writer fixture tests and real-config verification status passed.

---

# v0.07.8 (2026-09-14)

### Fixed
- Forza Horizon 6 now rejects the incompatible `V-Sync On` plus `Unlimited` frame-limit combination before writing files.
- Cyberpunk 2077 now recognizes the real XeSS Frame Generation config shape and reports active `MFG: x2` state correctly.
- Verification update handling and management tooling now preserve safe cache behavior and expose clearer update outcomes.

### Validation
- Full test suite: 219 passed.
- Focused verification, CLI, and Cyberpunk tests: 41 passed.

---

# v0.07.7 (2026-09-14)

### Added
- PCGamingWiki configuration data now persists in the per-user Game Tuner cache instead of relying only on bundled files.
- The GUI asks before downloading PCGamingWiki data on first use and when newly detected games have no cached configuration data.
- Download decisions persist across restarts, while declined games remain offline and cached games are not downloaded again.

### Validation
- Added GUI consent and persistence regression coverage.
- Full test suite validated before release build.

---

# v0.07.6 (2026-09-14)

### Fixed
- Cyberpunk 2077 Frame Generation now reports the effective parent state instead of presenting a stale `DLSS_MultiFrameGeneration` child value when Frame Generation is Off.
- Cyberpunk Frame Generation writes preserve the stored MFG multiplier while changing only the parent setting.
- Check Rules now immediately refreshes all visible game verification statuses after a new manifest is installed.
- The UI displays the loaded verification manifest version and preserves the previous safe cache when an update fails.

### Validation
- Full test suite: 169 passed on the merged PR branch.
- Focused #30/#40 tests: 22 passed.

---

# v0.07.5 (2026-09-11)

### Added
- Added a reproducible Windows release build tool that runs tests, builds the PyInstaller bundle, creates SHA-256 checksums, includes verification manifest assets, and validates the final release asset set.

### Fixed
- Forza Horizon 6 v2 config package Restore now also restores the `fullscreen_choice` binary sidecar from the restored `UserConfigSelections` XML.
- Import now refreshes the GUI after a successful Restore so restored values are shown immediately.
- Forza Horizon 6 XeSS Ultra Performance now maps to `XeSSMode=6` instead of showing as an unknown preset.

### Validation
- Full test suite: 176 passed.
- Windows x64 PR EXE manually validated for Backup, Restore, and Consistency.

---

# v0.07.4 (2026-09-11)

### Fixed
- Rebuilt from the latest `main` after PR #66 so Forza Version 52 FrameRate mapping is included in the distributed EXE.
- Release packaging includes both verification manifest assets required by Check Rules.

---

# v0.07.3 (2026-09-11)

### Fixed
- Forza Horizon 6 FrameRate mapping now matches the current UI: 20, 30, 60, and Unlimited.
- Removed unsupported 40 FPS and 120 FPS FrameRate options from the Forza dropdown.

### Validation
- Full test suite: 174 passed.
- Windows x64 EXE rebuilt from merged `main`.

---

# v0.07.2 (2026-09-10)

### Added
- Forza Horizon 6 guarded preset Write for Very Low, Low, Medium, High, Ultra, and Extreme quality signatures.
- Preset writes update the full captured quality component signature and use existing backup/rollback validation.

### Safety
- Ray-tracing variants remain Read-only.
- Overall preset Write is experimental `write_candidate`, not `write_verified`.

---

# v0.07.1 (2026-09-10)

### Fixed
- Forza Horizon 6 Read inference now recognizes Very Low, Low, Medium, High, Ultra, Extreme, High + RT, Ultra + RT, and Extreme + RT signatures.
- Overall presets and ray-tracing variants remain Read-only; mixed signatures remain `Custom`.

---

# v0.07.0 (2026-09-10)

### Fixed
- Forza Horizon 6 now infers the captured Extreme and Lowest Graphics & Performance preset signatures.
- Unknown or mixed component quality combinations remain `Custom`.

---

# v0.06.8 (2026-09-10)

### Fixed
- Forza Horizon 6 Version 52 FrameRate parsing now covers 20/30/40/60/120/Unlimited consistently.
- Forza Quick Preset remains visible as a derived Read value, but its non-functional write dropdown is hidden.

---

# v0.06.7 (2026-09-10)

### Fixed
- Forza Horizon 6 now exposes and writes FSR Quality, Balance, Performance, and Ultra Performance modes.
- Forza Horizon 6 now exposes and writes XeSS Ultra Quality Plus, Ultra Quality, Quality, Balanced, and Performance modes.
- Corrected Version 52 frame-limit enum handling and hides unsupported Borderless Windowed selection for Forza.

---

# v0.06.6 (2026-09-10)

### Fixed
- Forza Horizon 6 now writes `fullscreen_choice` as the required binary byte (`0x00` or `0x01`) instead of ASCII text (`"0"` or `"1"`).

---

# v0.06.5 (2026-09-10)

### Fixed
- Forza Horizon 6 Screen Mode writes now update both `UserConfigSelections` and the `fullscreen_choice` launch-state sidecar.
- The sidecar is included in guarded backups and rollback.

---

# v0.06.4 (2026-09-10)

### Fixed
- Forza Horizon 6 Screen Mode now preserves the confirmed Version 52 semantics: `Fullscreen=1` is Fullscreen and `Fullscreen=0` is Windowed.
- Added regression coverage based on the real persistence test.

---

# v0.06.3 (2026-09-10)

### Fixed
- Forza Horizon 6 Version 52 Screen Mode now uses the game's actual Full Screen toggle semantics for Read and Write.

---

# v0.06.2 (2026-09-10)

### Fixed
- Forza Horizon 6 reports Dynamic Resolution and independent Frame Generation as `N/A` when the game does not expose them as separate settings.
- Forza guarded Write rules no longer advertise those unsupported settings.

---

# v0.06.1 (2026-09-09)

### Fixed
- Black Myth: Wukong and Benchmark Tool parsing now prefers confirmed resolution values and corrected UI mappings.
- Forza Horizon 6 `UserConfig` Version 52 frame-rate read/write mapping now reports and writes 60 FPS correctly.

### Validation
- Added regression coverage for Black Myth Benchmark and Forza Horizon 6 parser/writer behavior.
- Updated the 19-target game validation plan and evidence collection instructions.

---

# v0.06.0 (2026-09-08)

### Added
- Verification rule updates from GitHub Releases with checksum validation, local fallback, and diagnostic logging
- `candidate`, `read_verified`, `write_candidate`, `write_verified`, and `deprecated` support states
- Explicit tester consent, automatic backups, read-back validation, and rollback for guarded writes
- Privacy-aware diagnostic ZIP export with per-file selection and hardware metadata
- Touch drag scrolling and clean-environment EXE validation workflows

### Changed
- Remote verification rules merge over built-in read-only rules
- Game-specific config selection now prefers authoritative filenames
- Black Myth: Wukong Benchmark Tool uses its known local config path

---

## v0.05.1 (2026-06-14)

### New Features
- **Global Settings Panel**: New top-level panel with dropdowns for all 7 settings — apply once, write to all supported games via "⚡ Apply to All Supported Games" button
- **Smart Dropdown Filtering**: Per-game settings panels now only show dropdowns for settings the game actually supports; `N/A` settings shown as read-only labels, unsupported (`None`) settings hidden entirely

### Bug Fixes
- **`{{P|game}}` expansion**: Now correctly substitutes the game's install path instead of expanding to an empty string
- **`{{P|userprofile/appdata/locallow}}`**: Added missing token mapping for Unity LocalLow config paths (e.g. Sons Of The Forest)
- **Wiki markup in paths**: Strip `''(version info)''` italic markup from config paths returned by PCGamingWiki
- **™/®/© in game titles**: Retry wiki lookups with cleaned titles and search API fallback when special characters cause lookup failures (e.g. Horizon Zero Dawn™ Remastered)

### Files Changed
- `main.py` — Version bump to 0.05.1
- `gui/app.py` — Global settings panel, smart dropdown filtering, window 960×700
- `wiki_api/pcgamingwiki.py` — `install_path` parameter, `locallow` token, wiki markup stripping, ™/® retry logic

---

## v0.05 (2026-06-12)

### New Features
- **Settings Editor**: Each game's expandable panel now shows editable dropdown menus alongside the current value for all 7 key settings (Resolution, Screen Mode, VSync, Frame Limit, Dynamic Resolution, Upscaling, Frame Generation)
- **Per-Game Apply**: "✏️ Apply Changes" button in each game's settings panel writes dropdown selections back to the actual config files on disk
- **Batch Apply All**: "⚡ Batch Apply All" button in the action bar applies pending changes across all games at once
- **Settings Writer Module** (`config_manager/settings_writer.py`): New module with format-specific writers:
  - `_write_cyberpunk()` — JSON (Cyberpunk 2077 UserSettings.json)
  - `_write_unreal_ini()` — INI (Unreal Engine games)
  - `_write_forza_xml()` — XML (Forza Horizon series)
  - `_write_registry_json()` — Registry (HZD Remastered, Shadow of the Tomb Raider)
  - `_write_cs2_video()` — Valve KV (Counter-Strike 2)
- **Setting Options** (`SETTING_OPTIONS`): Predefined dropdown choices for each setting key

### Files Changed
- `main.py` — Version bump to 0.05
- `config_manager/__init__.py` — Export `SETTING_OPTIONS`, `write_settings`
- `config_manager/settings_parser.py` — Added `SETTING_OPTIONS` dict
- `config_manager/settings_writer.py` — **NEW** Settings write-back module
- `gui/app.py` — GameRow dropdowns, Apply button, Batch Apply, wider window (960x650)

---

## v0.04.1 (2026-06-05)

### Verified Games (tested on workstation)

| Game | Config Found | Config Path |
|------|-------------|-------------|
| Baldur's Gate 3 | ✅ | `{{p|localappdata}}\Larian Studios\Baldur's Gate 3\graphicSettings.lsx` |
| Cyberpunk 2077 | ✅ | `{{P|localappdata}}\CD Projekt Red\Cyberpunk 2077\UserSettings.json` |
| Hades II | ✅ | `{{p|userprofile}}\Saved Games\Hades II\GlobalSettingsWin.sjson` |
| Apex Legends | ✅ | `{{P|userprofile}}\Saved Games\Respawn\Apex\local\videoconfig.txt` (+ 2 more) |
| Red Dead Redemption 2 | ✅ | `{{P|userprofile\Documents}}\Rockstar Games\Red Dead Redemption 2\Settings\system.xml` |
| Black Myth: Wukong | ✅ | `{{p|localappdata}}\b1\Saved\Config\Windows\GameUserSettings.ini` (+ 26 more) |
| Horizon Zero Dawn™ Remastered | ✅ | `{{p|userprofile\documents}}\Horizon Zero Dawn Remastered\profile.dat` |

### Cache Updated
- Added **Baldur's Gate 3**, **Hades II**, **Apex Legends** to `cache/wiki_cache.json`
- Added 27 more games from PCGamingWiki verification: Total War: Warhammer III, Horizon Zero Dawn, Naraka: Bladepoint, Elden Ring, Sons of the Forest, Street Fighter 6, Palworld, Starfield, Nine Sols, The Finals, EA Sports FC 24, Horizon Forbidden West, F1 24, Marvel Rivals, Strange Brigade, Monster Hunter Wilds, Tom Clancy's Rainbow Six Siege, Fallout 4, Dying Light 2, Helldivers 2, Dota 2, PUBG: Battlegrounds, Hogwarts Legacy, Hollow Knight: Silksong, Metro Exodus, Resident Evil 6, Grand Theft Auto V Enhanced
- Total cache: 49 games

---

## v0.04 (2026-06-05)

### New Features
- **Key Settings Panel**: Added expandable settings panel in each GameRow showing 7 key graphics settings:
  - Resolution, Screen Mode, VSync, Frame Limit, Dynamic Resolution, Upscaling, Frame Generation
- **Settings Parser** (`config_manager/settings_parser.py`): New module with dedicated parsers for multiple config formats:
  - `_parse_cyberpunk()` — JSON (Cyberpunk 2077 UserSettings.json)
  - `_parse_unreal_ini()` — INI (Unreal Engine games like ARC Raiders)
  - `_parse_forza_xml()` — XML (Forza Horizon 6 UserConfigSelections)
  - `_parse_registry_json()` — Registry JSON (Horizon Zero Dawn Remastered, Shadow of the Tomb Raider)
  - `_parse_cs2()` — Valve KeyValues (Counter-Strike 2 multi-file configs)
- **Frosted Glass Dark Theme**: Full visual redesign with frosted glass dark theme for GUI
- **English Labels**: All UI labels switched to English (`DISPLAY_NAMES_EN`)
- **Simulation Tool** (`tools/simulate_gui.py`): Standalone GUI preview tool with frosted glass theme
- **Config Import v2 Support**: `ConfigPackage.import_package()` now supports both v1 and v2 package formats

### Bug Fixes
- Fixed Cyberpunk 2077 VSync localization key display (now shows "Off"/"On" instead of raw `LocKey`)
- Fixed Shadow of the Tomb Raider Frame Generation showing `None` instead of `N/A`
- Fixed "Unsupported package version 2" error when importing configs exported by v0.04
- Fixed v2 import to write raw content back to files (skips registry entries and binary files)

### Verified Games (tested on real machine — MVT-PR4)

| Game | Config Format | Key Settings Extracted |
|------|--------------|----------------------|
| Cyberpunk 2077 | JSON (`UserSettings.json`) | Resolution, Screen Mode, VSync, Frame Limit, Dynamic Resolution, Upscaling (XeSS), Frame Generation (XESS/MFG) |
| ARC Raiders | Unreal INI (`GameUserSettings.ini`) | Resolution, Screen Mode, VSync, Frame Limit, Dynamic Resolution, Upscaling (XeSS), Frame Generation |
| Forza Horizon 6 | XML (`UserConfigSelections`) | Resolution, Screen Mode, VSync, Frame Limit, Dynamic Resolution, Upscaling (XeSS), Frame Generation |
| Horizon Zero Dawn™ Remastered | Registry + binary `profile.dat` | Resolution, Screen Mode, VSync, Frame Limit, Dynamic Resolution, Upscaling (XeSS), Frame Generation |
| Counter-Strike 2 | Valve KV (`.vcfg` + `.txt`, multi-file) | Resolution, Screen Mode, VSync, Frame Limit, Dynamic Resolution (N/A), Upscaling, Frame Generation (N/A) |
| Shadow of the Tomb Raider | Registry JSON | Resolution, Screen Mode, VSync, Frame Limit, Dynamic Resolution, Upscaling (XeSS), Frame Generation (N/A) |

> **Note**: "Steamworks Common Redistributables" is detected by Steam but has no config files (expected behavior).

### Files Changed
- `main.py` — Version bump to 0.04
- `config_manager/__init__.py` — Updated exports for new functions
- `config_manager/settings_parser.py` — **NEW** Key settings extraction module
- `config_manager/package.py` — Added v2 import support (`SUPPORTED_VERSIONS`, `_import_v2`)
- `config_manager/config_exporter.py` — v2 export format with config file contents
- `gui/app.py` — GameRow redesign with key settings panel, frosted glass theme, English labels
- `tools/simulate_gui.py` — **NEW** Standalone GUI simulation tool
- `wiki_api/pcgamingwiki.py` — Wiki API improvements
- `tests/test_config_exporter.py` — Test updates
- `tests/test_wiki_api.py` — Test updates
- `validation/test6.json` — **NEW** Real machine test data (export)
- `validation/test7.json` — **NEW** Real machine test data (import test)

---

## v0.03 (2026-06-04)

- Wiki cache system for offline operation
- Config file detection and status display in GUI
- Path token expansion fixes and diagnostic tools

## v0.02

- Initial GUI with CustomTkinter
- PCGamingWiki API integration
- Config file reading/writing (JSON, XML, INI)

## v0.01

- Project scaffolding
- Basic config reader/writer
- PyInstaller packaging setup
