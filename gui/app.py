"""Main application GUI.

A modern dark-themed GUI built with CustomTkinter that lists detected games
with checkboxes and provides Export/Import functionality.
"""

from __future__ import annotations

import concurrent.futures
import os
import threading
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Any, Dict, List, Optional

try:
    import customtkinter as ctk  # type: ignore
except ImportError:  # pragma: no cover
    ctk = None  # type: ignore

from scanner import SteamScanner, EpicScanner, GOGScanner
from wiki_api import PCGamingWikiClient
from config_manager import (
    ConfigPackage, ConfigExporter, VerificationError, VerificationRegistry,
    app_data_dir, backup_and_write, build_preview, detect_config_files, detect_game_version,
    describe_verification_error, export_diagnostic_package, game_structural_fingerprint,
    restore_pristine_backup,
)
from config_manager.verification import apply_anticheat_policy
from main import __version__
from config_manager.config_exporter import (
    _try_read_file,
    _read_registry_key,
    _is_expanded_registry_path,
    _scan_directory,
)
from config_manager.settings_parser import (
    extract_key_settings,
    ALL_KEYS,
    RESOLUTION,
    SCREEN_MODE,
    UPSCALING,
    UPSCALING_MODE,
    FRAME_GENERATION,
    QUICK_PRESET,
    DISPLAY_NAMES,
    DISPLAY_NAMES_EN,
    GLOBAL_QUICK_PRESET_OPTIONS,
    SETTING_OPTIONS,
    setting_options_for_game,
    is_setting_writable_for_game,
)
from config_manager.settings_writer import write_settings


# Sentinel used by GameRow.update_config_status to indicate a failed wiki lookup.
_UNABLE_TO_CHECK = object()


def _open_export_folder(output_path: Any) -> None:
    os.startfile(output_path.parent)


DISCLAIMER_SUMMARY = (
    "Game Tuner modifies game settings files. Before enabling writes, please read DISCLAIMER.md.\n\n"
    "- Only settings the game itself offers in its menu are written.\n"
    "- Files are backed up before every write; the pre-Game-Tuner copy is kept and can be restored "
    "with \"Restore Original\". Failed writes are rolled back automatically.\n"
    "- Writes are refused while the game is running. Cloud sync may overwrite changes later.\n"
    "- \"Write-safe\" means Game Tuner can write and restore the value; it does not guarantee the game "
    "applies it.\n"
    "- Games with anti-cheat are read-only unless individually reviewed. Reviews are not endorsed by "
    "the publisher or anti-cheat vendor.\n"
    "- You are responsible for each game's EULA / terms of service. No warranty is provided.\n\n"
    "Do you accept these terms and want to enable writes?"
)


def _game_consent_text(game_name: str, platform: str, version: str, verification: Dict[str, Any]) -> str:
    status = verification.get("status", "candidate")
    meaning = {
        "write_verified": "fully verified for this version",
        "write_candidate": "write-safe: Game Tuner can write and restore these values, but it is not yet "
                           "confirmed that the game applies all of them",
    }.get(status, status)
    return (
        f"Allow Game Tuner to change settings for:\n\n{game_name} ({platform}), version {version}\n\n"
        f"Support level: {meaning}.\n\n"
        "A backup is created first and failed writes are rolled back. You will be asked again if the "
        "game version changes. Continue?"
    )


def _verification_allows_setting(verification: Dict[str, Any], key: str) -> bool:
    if verification.get("status") not in {"write_candidate", "write_verified"}:
        return False
    rule = verification.get("rule") or {}
    supported_settings = rule.get("supported_settings", [])
    return isinstance(supported_settings, list) and key in supported_settings


def _classify_global_apply_rows(
    game_rows: List[Any],
    global_changes: Dict[str, str],
) -> tuple[List[tuple[Any, Dict[str, str]]], List[tuple[str, str]]]:
    """Classify installed game rows into applicable vs unmapped/skipped with reasons.

    Returns ``(applicable, unmapped)`` where:
    - ``applicable`` is a list of ``(row, game_changes_dict)`` for rows that can
      apply at least one of *global_changes*.
    - ``unmapped`` is a list of ``(game_name, reason_text)`` for installed games
      that could not map one or more selected settings (including the game's
      available options when a preset/option name does not match).
    """
    applicable: List[tuple[Any, Dict[str, str]]] = []
    unmapped: List[tuple[str, str]] = []

    for row in game_rows:
        if not getattr(row, "_config_dicts", None) or not getattr(row, "_key_settings", None):
            unmapped.append((row.game_name, "No config detected (尚未偵測到設定檔)"))
            continue

        game_changes: Dict[str, str] = {}
        reasons: List[str] = []
        method = global_changes.get(UPSCALING) or row._key_settings.get(UPSCALING)

        for key, value in global_changes.items():
            label = DISPLAY_NAMES_EN.get(key, key)
            cur_val = row._key_settings.get(key)
            if cur_val is None or (cur_val == "N/A" and key != UPSCALING_MODE):
                reasons.append(f"{label}: N/A (遊戲無此設定)")
                continue
            if not is_setting_writable_for_game(row.game_name, key):
                reasons.append(f"{label}: N/A (遊戲不支援寫入此項目)")
                continue
            if not _verification_allows_setting(getattr(row, "verification", {}), key):
                status = (getattr(row, "verification", {}) or {}).get("status", "candidate")
                reasons.append(f"{label}: Read-only ({status})")
                continue
            raw_opts = [
                opt for opt in setting_options_for_game(
                    row.game_name, key, cur_val, upscaling_method=method
                )
                if opt not in (None, "—")
            ]
            # Strip GUI annotations like " (recommended for proper scaling)" when matching
            normalized_map = {str(opt).split(" (recommended", 1)[0].strip(): opt for opt in raw_opts}
            if value in raw_opts:
                game_changes[key] = value
            elif value in normalized_map:
                game_changes[key] = value
            else:
                avail = ", ".join(normalized_map.keys()) if normalized_map else "None"
                reasons.append(f"{label} '{value}' 無法對應 (支援: {avail})")

        if game_changes:
            applicable.append((row, game_changes))
        if reasons:
            prefix = "部分略過 — " if game_changes else ""
            unmapped.append((row.game_name, prefix + "; ".join(reasons)))

    return applicable, unmapped


def adjust_f1_frame_generation_changes(
    game_name: str,
    current_settings: Dict[str, Optional[str]],
    changes: Dict[str, Optional[str]],
) -> Dict[str, Optional[str]]:
    """Apply F1's automatic Fullscreen -> Windowed FG compatibility behavior."""
    name = game_name.casefold()
    frame_generation = changes.get("frame_generation")
    if (
        "f1" in name
        and "25" in name
        and frame_generation not in (None, "", "Off", "N/A")
        and current_settings.get(SCREEN_MODE) == "Fullscreen"
        and SCREEN_MODE not in changes
    ):
        changes = dict(changes)
        changes[SCREEN_MODE] = "Windowed"
    return changes


def _require_ctk() -> None:
    if ctk is None:
        raise ImportError(
            "customtkinter is required to run the GUI. "
            "Install it with: pip install customtkinter"
        )


def _bind_drag_scroll(widget: Any, canvas: Any) -> None:
    """Let a press-and-drag on *widget* pan *canvas* vertically, 1:1 with the
    drag distance, so it tracks a touch drag as closely as the scrollbar does.

    CTkScrollableFrame only reacts to ``<MouseWheel>``, which touchscreens do
    not emit; Windows delivers touch input as ordinary Button-1 events, so
    dragging on non-interactive areas is translated into canvas scrolling.
    """
    state: Dict[str, float] = {}

    def _start(event: Any) -> None:
        bbox = canvas.bbox("all")
        state["content_height"] = max((bbox[3] - bbox[1]) if bbox else 1, 1)
        state["start_y"] = event.y_root
        state["start_fraction"] = canvas.yview()[0]

    def _drag(event: Any) -> None:
        if "start_y" not in state:
            return
        fraction_delta = (event.y_root - state["start_y"]) / state["content_height"]
        canvas.yview_moveto(max(0.0, min(1.0, state["start_fraction"] - fraction_delta)))

    widget.bind("<ButtonPress-1>", _start, add=True)
    widget.bind("<B1-Motion>", _drag, add=True)


class GameRow:
    """A single row in the game list with checkbox, status, and expandable settings panel."""

    # Setting key → icon for visual indicator
    _SETTING_ICONS = {
        "resolution": "🖥️",
        "screen_mode": "🪟",
        "vsync": "🔄",
        "frame_limit": "⏱️",
        "dynamic_resolution": "📐",
        "upscaling": "🔍",
        "upscaling_mode": "🔍",
        "frame_generation": "🎞️",
        "quick_preset": "🎨",
    }

    def __init__(
        self,
        parent: Any,
        game_name: str,
        platform: str,
        install_path: str = "",
        config_files: Optional[List[str]] = None,
        write_callback: Any = None,
        scroll_canvas: Any = None,
        restore_callback: Any = None,
    ) -> None:
        self.game_name = game_name
        self.platform = platform
        self.install_path = install_path
        self._expanded = False
        self._key_settings: Optional[Dict[str, Optional[str]]] = None
        self._config_dicts: List[Dict[str, Any]] = []  # raw config file data for write-back
        self._setting_vars: Dict[str, ctk.StringVar] = {}  # dropdown variables
        self._write_callback = write_callback
        self._restore_callback = restore_callback
        self.verification: Dict[str, Any] = {"status": "candidate", "reason": "not_checked"}

        self.var = ctk.BooleanVar(value=False)

        # Outer container – frosted glass card
        self._outer_frame = ctk.CTkFrame(
            parent, corner_radius=10,
            fg_color=("#e8eaed", "#1e1e2e"),
            border_width=1,
            border_color=("#c0c0c0", "#333346"),
        )
        self._outer_frame.pack(fill="x", padx=6, pady=3)

        # Header row (checkbox + status)
        self.frame = ctk.CTkFrame(self._outer_frame, corner_radius=0, fg_color="transparent")
        self.frame.pack(fill="x", padx=0, pady=0)

        self.checkbox = ctk.CTkCheckBox(
            self.frame,
            text=f"{game_name}  [{platform}]",
            variable=self.var,
            font=ctk.CTkFont(size=13),
        )
        self.checkbox.pack(side="left", padx=8, pady=4)

        # Config status label (right-aligned)
        self._config_label = ctk.CTkLabel(
            self.frame,
            text="",
            font=ctk.CTkFont(size=11),
        )
        self._config_label.pack(side="right", padx=8, pady=4)

        if scroll_canvas is not None:
            for widget in (self._outer_frame, self.frame, self._config_label):
                _bind_drag_scroll(widget, scroll_canvas)

        # Expand/collapse button
        self._toggle_btn = ctk.CTkButton(
            self.frame,
            text="▶",
            width=28,
            height=24,
            font=ctk.CTkFont(size=11),
            fg_color=("#d0d0d0", "#2a2a3d"),
            hover_color=("#c0c0c0", "#3a3a50"),
            text_color=("#333", "#aaa"),
            command=self._toggle_details,
        )
        self._toggle_btn.pack(side="right", padx=2, pady=4)
        self._toggle_btn.pack_forget()  # Hidden until settings available

        # Detail panel (initially hidden) – frosted glass inner panel
        self._detail_frame = ctk.CTkFrame(
            self._outer_frame,
            corner_radius=6,
            fg_color=("#dde0e4", "#16161e"),
            border_width=1,
            border_color=("#b8b8b8", "#2a2a3a"),
        )
        self._setting_labels: Dict[str, ctk.CTkLabel] = {}

        self.update_config_status(config_files)

    def _toggle_details(self) -> None:
        """Toggle the visibility of the key settings panel."""
        if self._expanded:
            self._detail_frame.pack_forget()
            self._toggle_btn.configure(text="▶")
        else:
            self._detail_frame.pack(fill="x", padx=8, pady=(0, 6))
            self._toggle_btn.configure(text="▼")
        self._expanded = not self._expanded

    def _build_settings_panel(self) -> None:
        """Populate the detail panel with key settings dropdowns.

        Only settings that have a detected value (not None) are shown.
        Settings with value "N/A" are shown as read-only without a dropdown.
        """
        # Clear previous content
        for w in self._detail_frame.winfo_children():
            w.destroy()
        self._setting_labels.clear()
        self._setting_vars.clear()
        setting_menus: Dict[str, Any] = {}

        if not self._key_settings:
            return

        # Filter to only supported settings (non-None)
        supported_keys = [k for k in ALL_KEYS if self._key_settings.get(k) is not None]
        if not supported_keys:
            return

        # Two-column grid layout
        grid_frame = ctk.CTkFrame(self._detail_frame, fg_color="transparent")
        grid_frame.pack(fill="x", padx=4, pady=4)

        half = (len(supported_keys) + 1) // 2  # split roughly in half

        for i, key in enumerate(supported_keys):
            col = 0 if i < half else 3
            row = i if i < half else i - half

            icon = self._SETTING_ICONS.get(key, "")
            display = DISPLAY_NAMES_EN.get(key, key)
            value = self._key_settings.get(key)

            name_label = ctk.CTkLabel(
                grid_frame,
                text=f"{icon} {display}",
                font=ctk.CTkFont(size=11, weight="bold"),
                text_color=("#555", "#8888aa"),
                anchor="w",
                width=130,
            )
            name_label.grid(row=row, column=col, sticky="w", padx=(8, 2), pady=1)

            # Current value label
            if value == "N/A":
                display_val = "N/A"
                color = ("#999", "#555566")
            else:
                display_val = value
                color = ("#1a8a4a", "#5af0a0")

            val_label = ctk.CTkLabel(
                grid_frame,
                text=display_val,
                font=ctk.CTkFont(size=11),
                text_color=color,
                anchor="w",
                width=140,
            )
            val_label.grid(row=row, column=col + 1, sticky="w", padx=(2, 4), pady=1)
            self._setting_labels[key] = val_label

            # Dropdown — only for editable settings (not N/A)
            borderless_resolution = (
                key == RESOLUTION
                and "f1" in self.game_name.casefold()
                and "25" in self.game_name.casefold()
                and self._key_settings.get(SCREEN_MODE) == "Borderless Windowed"
            )
            upscaling_mode_control = key == UPSCALING_MODE and any(
                len(setting_options_for_game(
                    self.game_name,
                    UPSCALING_MODE,
                    upscaling_method=method,
                )) > 1
                for method in setting_options_for_game(self.game_name, UPSCALING)[1:]
                if method != "Off"
            )
            if (
                (value != "N/A" or upscaling_mode_control)
                and not borderless_resolution
                and is_setting_writable_for_game(self.game_name, key)
                and _verification_allows_setting(self.verification, key)
            ):
                options = setting_options_for_game(
                    self.game_name,
                    key,
                    value,
                    upscaling_method=self._key_settings.get(UPSCALING),
                )
                if (
                    key == SCREEN_MODE
                    and "f1" in self.game_name.casefold()
                    and "25" in self.game_name.casefold()
                    and self._key_settings.get(FRAME_GENERATION) not in (None, "", "Off", "N/A")
                ):
                    options = [option for option in options if option != "Fullscreen"]
                var = ctk.StringVar(value="—")
                self._setting_vars[key] = var

                dropdown = ctk.CTkOptionMenu(
                    grid_frame,
                    variable=var,
                    values=options,
                    width=120,
                    height=22,
                    font=ctk.CTkFont(size=10),
                    dropdown_font=ctk.CTkFont(size=10),
                    fg_color=("#c8c8d0", "#2a2a3d"),
                    button_color=("#b0b0b8", "#3a3a50"),
                    button_hover_color=("#a0a0a8", "#4a4a60"),
                    dropdown_fg_color=("#e0e0e0", "#222233"),
                    dropdown_hover_color=("#d0d0d8", "#333346"),
                    text_color=("#333", "#ccc"),
                )
                dropdown.grid(row=row, column=col + 2, sticky="w", padx=(2, 8), pady=1)
                setting_menus[key] = dropdown

                if key == UPSCALING:
                    def _update_upscaling_modes(method: str) -> None:
                        mode_menu = setting_menus.get(UPSCALING_MODE)
                        mode_var = self._setting_vars.get(UPSCALING_MODE)
                        if mode_menu is not None and mode_var is not None:
                            mode_var.set("—")
                            mode_menu.configure(values=setting_options_for_game(
                                self.game_name,
                                UPSCALING_MODE,
                                upscaling_method=method,
                            ))
                        frame_generation_menu = setting_menus.get(FRAME_GENERATION)
                        frame_generation_var = self._setting_vars.get(FRAME_GENERATION)
                        if frame_generation_menu is not None and frame_generation_var is not None:
                            frame_generation_options = setting_options_for_game(
                                self.game_name,
                                FRAME_GENERATION,
                                upscaling_method=method,
                            )
                            frame_generation_var.set("—" if method == "XeSS" else "Off")
                            frame_generation_menu.configure(values=frame_generation_options)

                    dropdown.configure(command=_update_upscaling_modes)

        # Apply button row
        btn_frame = ctk.CTkFrame(self._detail_frame, fg_color="transparent")
        btn_frame.pack(fill="x", padx=4, pady=(2, 4))

        self._apply_btn = ctk.CTkButton(
            btn_frame,
            text="✏️  Apply Changes",
            width=140,
            height=26,
            font=ctk.CTkFont(size=11),
            fg_color=("#2b8a3e", "#2b6b3e"),
            hover_color=("#237032", "#1f5530"),
            command=self._apply_settings,
        )
        self._apply_btn.pack(side="right", padx=8)

        if self._restore_callback is not None:
            self._restore_btn = ctk.CTkButton(
                btn_frame,
                text="Restore Original",
                width=130,
                height=26,
                font=ctk.CTkFont(size=11),
                fg_color="gray30",
                command=self._restore_original,
            )
            self._restore_btn.pack(side="right", padx=4)

    def update_key_settings(self, settings: Dict[str, Optional[str]]) -> None:
        """Update the key settings data and rebuild the panel."""
        self._key_settings = settings
        self._build_settings_panel()
        # Show expand button if we have any settings
        if any(v is not None for v in settings.values()):
            self._toggle_btn.pack(side="right", padx=2, pady=4)
            # Auto-expand to show settings
            if not self._expanded:
                self._toggle_details()

    def update_config_dicts(self, config_dicts: List[Dict[str, Any]]) -> None:
        """Store the raw config file data for write-back."""
        self._config_dicts = config_dicts

    def get_pending_changes(self) -> Dict[str, Optional[str]]:
        """Return a dict of settings the user has changed (dropdown != '—')."""
        changes: Dict[str, Optional[str]] = {}
        for key, var in self._setting_vars.items():
            val = var.get()
            if val != "—":
                changes[key] = val
        return adjust_f1_frame_generation_changes(self.game_name, self._key_settings or {}, changes)

    def _apply_settings(self) -> None:
        """Apply the dropdown changes to this game's config files."""
        changes = self.get_pending_changes()
        if not changes:
            messagebox.showinfo("No Changes", f"No settings changed for {self.game_name}.")
            return

        if not self._config_dicts:
            messagebox.showwarning(
                "No Config Data",
                f"No config file data available for {self.game_name}.\n"
                "Config files must be detected first.",
            )
            return

        if self._write_callback is None:
            # Never write without the guarded path (consent, rules, backup, rollback).
            messagebox.showwarning("Write Disabled", f"Guarded write is not available for {self.game_name}.")
            return
        try:
            result = self._write_callback(self, changes)
        except VerificationError as exc:
            messagebox.showwarning("Write Disabled", describe_verification_error(exc))
            return
        ok_count = sum(1 for r in result if r["status"] == "ok")
        errors = [r for r in result if r["status"] == "error"]

        if errors:
            msg = "\n".join(f"  • {e['path']}: {e['detail']}" for e in errors)
            messagebox.showerror(
                "Apply Failed",
                f"Errors writing settings for {self.game_name}:\n{msg}",
            )
        elif ok_count > 0:
            self._refresh_from_disk()
            messagebox.showinfo(
                "Applied",
                f"Settings applied for {self.game_name} ({ok_count} file(s) updated).",
            )
        else:
            messagebox.showinfo(
                "No Files Written",
                f"No config files were modified for {self.game_name}.\n"
                "The game's config format may not be supported for writing yet.",
            )

    def _refresh_from_disk(self) -> None:
        """Re-read this game's config files and update the displayed values."""
        refreshed_config_dicts = []
        for config_file in self._config_dicts:
            path = str(config_file.get("expanded_path", ""))
            if path and os.path.isfile(path) and config_file.get("type") != "registry":
                refreshed_config_dicts.append(_try_read_file(path))
            else:
                refreshed_config_dicts.append(config_file)
        self._config_dicts = refreshed_config_dicts
        refreshed_settings = extract_key_settings(self.game_name, refreshed_config_dicts)
        self._key_settings = refreshed_settings
        for key, val in refreshed_settings.items():
            if key in self._setting_labels:
                self._setting_labels[key].configure(
                    text=val, text_color=("#1a8a4a", "#5af0a0")
                )

    def _restore_original(self) -> None:
        """Put back the config files saved before Game Tuner's first write."""
        if not messagebox.askyesno(
            "Restore Original Settings",
            f"Restore {self.game_name}'s config files to how they were before Game Tuner "
            "first changed them?\n\nAll changes made since then (by Game Tuner or in the game) "
            "will be replaced. Close the game first.",
        ):
            return
        try:
            result = self._restore_callback(self)
        except VerificationError as exc:
            messagebox.showwarning("Restore Not Done", describe_verification_error(exc))
            return
        except OSError as exc:
            messagebox.showerror("Restore Failed", str(exc))
            return
        self._refresh_from_disk()
        messagebox.showinfo(
            "Restored",
            f"Original settings restored for {self.game_name} ({len(result.get('files', []))} file(s)).",
        )

    def update_verification(self, verification: Dict[str, Any]) -> None:
        """Show policy state and disable writes unless explicitly verified."""
        self.verification = verification
        if self._key_settings:
            self._build_settings_panel()
        status = verification.get("status", "candidate")
        reason = verification.get("reason", "")
        if hasattr(self, "_apply_btn"):
            self._apply_btn.configure(
                state="normal" if status in {"write_candidate", "write_verified"} else "disabled"
            )
        self._config_label.configure(
            text=f"{status}: {reason}",
            text_color="#48bb78" if status == "write_verified" else "#d4a017",
        )

    def update_config_status(self, config_files: Any) -> None:
        """Update the config file status label.

        Parameters
        ----------
        config_files:
            ``None``               → still querying (shows "🔄 Checking…")
            ``_UNABLE_TO_CHECK``   → wiki lookup failed (shows "Unable to check")
            ``[]``                 → query done, no config files found locally
            ``[path, …]``         → query done, one or more config files found
        """
        if config_files is None:
            self._config_label.configure(text="🔄 Checking…", text_color="gray")
        elif config_files is _UNABLE_TO_CHECK:
            self._config_label.configure(text="Unable to check", text_color="gray")
        elif len(config_files) == 0:
            self._config_label.configure(
                text="⚠️ No config files found", text_color="#d4a017"
            )
        else:
            count = len(config_files)
            self._config_label.configure(
                text=f"✅ {count} config file(s) found",
                text_color="#48bb78",
            )

    @property
    def name(self) -> str:
        """Alias for ``game_name`` for compatibility with scanner game objects."""
        return self.game_name

    @property
    def selected(self) -> bool:
        return bool(self.var.get())


class App:
    """Main application window."""

    def __init__(self) -> None:
        _require_ctk()

        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.root = ctk.CTk()
        self.root.title(f"Game Setting Aligner v{__version__}")
        self.root.geometry("960x700")
        self.root.minsize(800, 500)

        self._game_rows: List[GameRow] = []
        self._detected_games: List[Any] = []
        self._wiki_client = PCGamingWikiClient()
        self._package = ConfigPackage()
        self._verification_registry = VerificationRegistry(__version__)

        self._build_ui()
        if self._verification_registry.test_write_enabled():
            self._test_write_btn.configure(text="Disable Test Writes")
        elif self._verification_registry.disclaimer_outdated():
            self.root.after(500, lambda: messagebox.showinfo(
                "Disclaimer Updated",
                "The disclaimer has changed since you enabled writes, so writes are disabled. "
                "Click \"Enable Test Writes\" to review and accept it again.",
            ))
        self._scan_games()

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        # Top bar
        top_bar = ctk.CTkFrame(self.root, corner_radius=0)
        top_bar.pack(fill="x", padx=0, pady=0)

        title_label = ctk.CTkLabel(
            top_bar,
            text="Game Setting Aligner",
            font=ctk.CTkFont(size=20, weight="bold"),
        )
        title_label.pack(side="left", padx=16, pady=12)

        self._scan_btn = ctk.CTkButton(
            top_bar,
            text="🔍  Refresh",
            width=110,
            command=self._scan_games,
        )
        self._scan_btn.pack(side="right", padx=8, pady=10)

        self._test_write_btn = ctk.CTkButton(
            top_bar, text="Enable Test Writes", width=140, command=self._enable_test_writes,
        )
        self._test_write_btn.pack(side="right", padx=4, pady=10)

        self._rules_btn = ctk.CTkButton(
            top_bar, text="Check Rules", width=105, command=self._offer_rule_update,
        )
        self._rules_btn.pack(side="right", padx=4, pady=10)

        self._wiki_btn = ctk.CTkButton(
            top_bar, text="Wiki Data", width=105, command=self._retry_wiki_download,
        )
        self._wiki_btn.pack(side="right", padx=4, pady=10)

        # Status label
        self._status_label = ctk.CTkLabel(
            self.root,
            text="Scanning for games…",
            font=ctk.CTkFont(size=12),
            text_color="gray",
        )
        self._status_label.pack(anchor="w", padx=16, pady=(4, 0))

        # Progress bar (shown while loading)
        self._progress = ctk.CTkProgressBar(self.root, mode="indeterminate")
        self._progress.pack(fill="x", padx=16, pady=(4, 0))

        # ── Global Settings Panel ──
        self._global_frame = ctk.CTkFrame(
            self.root, corner_radius=8,
            fg_color=("#e0e3e8", "#1a1a2a"),
            border_width=1,
            border_color=("#b0b0b0", "#333346"),
        )
        self._global_frame.pack(fill="x", padx=16, pady=(8, 0))

        global_header = ctk.CTkFrame(self._global_frame, fg_color="transparent")
        global_header.pack(fill="x", padx=4, pady=(4, 0))

        ctk.CTkLabel(
            global_header,
            text="⚙️  Global Settings",
            font=ctk.CTkFont(size=13, weight="bold"),
        ).pack(side="left", padx=8)

        self._global_apply_btn = ctk.CTkButton(
            global_header,
            text="⚡ Apply to All Supported Games",
            width=220,
            height=26,
            font=ctk.CTkFont(size=11),
            fg_color=("#2b8a3e", "#2b6b3e"),
            hover_color=("#237032", "#1f5530"),
            command=self._global_apply,
        )
        self._global_apply_btn.pack(side="right", padx=8, pady=4)

        global_grid = ctk.CTkFrame(self._global_frame, fg_color="transparent")
        global_grid.pack(fill="x", padx=4, pady=(2, 6))

        self._global_vars: Dict[str, ctk.StringVar] = {}
        global_keys = list(ALL_KEYS)
        for i, key in enumerate(global_keys):
            col = (i % 4) * 2
            row = i // 4

            icon = GameRow._SETTING_ICONS.get(key, "")
            display = DISPLAY_NAMES_EN.get(key, key)

            ctk.CTkLabel(
                global_grid,
                text=f"{icon} {display}",
                font=ctk.CTkFont(size=11, weight="bold"),
                text_color=("#555", "#8888aa"),
                anchor="w",
                width=120,
            ).grid(row=row, column=col, sticky="w", padx=(8, 2), pady=2)

            options = (
                GLOBAL_QUICK_PRESET_OPTIONS
                if key == QUICK_PRESET
                else SETTING_OPTIONS.get(key, ["—"])
            )
            var = ctk.StringVar(value="—")
            self._global_vars[key] = var

            ctk.CTkOptionMenu(
                global_grid,
                variable=var,
                values=options,
                width=120,
                height=24,
                font=ctk.CTkFont(size=10),
                dropdown_font=ctk.CTkFont(size=10),
                fg_color=("#c8c8d0", "#2a2a3d"),
                button_color=("#b0b0b8", "#3a3a50"),
                button_hover_color=("#a0a0a8", "#4a4a60"),
                dropdown_fg_color=("#e0e0e0", "#222233"),
                dropdown_hover_color=("#d0d0d8", "#333346"),
                text_color=("#333", "#ccc"),
            ).grid(row=row, column=col + 1, sticky="w", padx=(2, 12), pady=2)

        # Game list inside a scrollable frame
        list_container = ctk.CTkFrame(self.root, corner_radius=8)
        list_container.pack(fill="both", expand=True, padx=16, pady=8)

        self._scroll_frame = ctk.CTkScrollableFrame(
            list_container,
            label_text="Installed Games",
            label_font=ctk.CTkFont(size=14, weight="bold"),
        )
        self._scroll_frame.pack(fill="both", expand=True, padx=4, pady=4)
        _bind_drag_scroll(self._scroll_frame, self._scroll_frame._parent_canvas)

        # Bottom action bar
        action_bar = ctk.CTkFrame(self.root, corner_radius=0)
        action_bar.pack(fill="x", padx=0, pady=0)

        self._select_all_btn = ctk.CTkButton(
            action_bar,
            text="Select All",
            width=100,
            fg_color="gray30",
            hover_color="gray40",
            command=self._select_all,
        )
        self._select_all_btn.pack(side="left", padx=8, pady=8)

        self._deselect_all_btn = ctk.CTkButton(
            action_bar,
            text="Deselect All",
            width=100,
            fg_color="gray30",
            hover_color="gray40",
            command=self._deselect_all,
        )
        self._deselect_all_btn.pack(side="left", padx=4, pady=8)

        self._import_btn = ctk.CTkButton(
            action_bar,
            text="⬆  Import Config",
            width=150,
            fg_color="#2b6cb0",
            hover_color="#2c5282",
            command=self._import_config,
        )
        self._import_btn.pack(side="right", padx=8, pady=8)

        self._batch_apply_btn = ctk.CTkButton(
            action_bar,
            text="⚡  Batch Apply All",
            width=150,
            fg_color=("#2b8a3e", "#2b6b3e"),
            hover_color=("#237032", "#1f5530"),
            command=self._batch_apply,
        )
        self._batch_apply_btn.pack(side="right", padx=4, pady=8)

        self._export_btn = ctk.CTkButton(
            action_bar,
            text="⬇  Export Selected",
            width=150,
            command=self._export_selected,
        )
        self._export_btn.pack(side="right", padx=4, pady=8)

        self._diagnostic_btn = ctk.CTkButton(
            action_bar, text="Export Diagnostics", width=150,
            fg_color="#805ad5", hover_color="#6b46c1", command=self._export_diagnostics,
        )
        self._diagnostic_btn.pack(side="right", padx=4, pady=8)

    # ------------------------------------------------------------------
    # Game scanning
    # ------------------------------------------------------------------

    def _scan_games(self) -> None:
        """Scan for installed games in a background thread."""
        self._set_scanning(True)
        threading.Thread(target=self._do_scan, daemon=True).start()

    def _do_scan(self) -> None:
        games = []
        for scanner in (SteamScanner(), EpicScanner(), GOGScanner()):
            try:
                games.extend(scanner.scan())
            except Exception:
                pass
        self.root.after(0, self._on_scan_done, games)

    def _on_scan_done(self, games: List[Any]) -> None:
        games = sorted(
            games,
            key=lambda game: (
                str(getattr(game, "name", game)).casefold(),
                str(getattr(game, "platform", "")).casefold(),
            ),
        )
        self._detected_games = list(games)
        # Clear old rows
        for row in self._game_rows:
            row._outer_frame.destroy()
        self._game_rows.clear()

        if not games:
            self._status_label.configure(text="No games found.")
        else:
            self._status_label.configure(
                text=f"{len(games)} game(s) found. Checking config files…"
            )

        for game in games:
            name = getattr(game, "name", str(game))
            platform = getattr(game, "platform", "Unknown")
            install_path = getattr(game, "install_path", "")
            # config_files=None shows "Checking…" until Phase 2 updates the row
            row = GameRow(
                self._scroll_frame, name, platform, install_path,
                config_files=None, write_callback=self._safe_apply,
                scroll_canvas=self._scroll_frame._parent_canvas,
                restore_callback=self._restore_original,
            )
            self._game_rows.append(row)

        self._set_scanning(False)

        # Phase 2: background Wiki query + local config detection
        if games:
            self._offer_wiki_download(games)
            self._start_config_detection(list(games))

    def _set_scanning(self, scanning: bool) -> None:
        if scanning:
            self._progress.pack(fill="x", padx=16, pady=(4, 0))
            self._progress.start()
            self._export_btn.configure(state="disabled")
            self._import_btn.configure(state="disabled")
            self._scan_btn.configure(state="disabled")
        else:
            self._progress.stop()
            self._progress.pack_forget()
            self._export_btn.configure(state="normal")
            self._import_btn.configure(state="normal")
            self._scan_btn.configure(state="normal")

    def _start_config_detection(self, games: List[Any]) -> None:
        """Start Phase-2 background config detection for all games.

        Uses a :class:`~concurrent.futures.ThreadPoolExecutor` with up to 5
        workers to query PCGamingWiki and check local config files in parallel.
        Each completed result is pushed back to the main thread via
        ``root.after(0, …)`` so that UI updates are always thread-safe.
        """
        # Build a mapping from game name to its GameRow so we can update the
        # correct row when a result arrives.
        rows_by_name: Dict[str, GameRow] = {
            row.game_name: row for row in self._game_rows
        }

        def _detect(game: Any):
            """Query Wiki and detect local config files for a single game."""
            game_name = getattr(game, "name", str(game))
            install_path = getattr(game, "install_path", "")
            try:
                wiki_info = self._wiki_client.get_config_info(
                    game_name,
                    install_path=install_path,
                    allow_download=False,
                )
                expanded_paths = wiki_info.get("expanded_paths") or []
                found_files = detect_config_files(expanded_paths)

                # Build config_files dicts (same format as export JSON)
                # so extract_key_settings can parse them.
                config_dicts = []
                for path in expanded_paths:
                    if _is_expanded_registry_path(path):
                        config_dicts.append(_read_registry_key(path))
                    elif os.path.isdir(path):
                        for fp in _scan_directory(path):
                            config_dicts.append(_try_read_file(fp))
                    elif os.path.isfile(path):
                        config_dicts.append(_try_read_file(path))

                settings = extract_key_settings(game_name, config_dicts)
                verification = apply_anticheat_policy(
                    self._verification_registry.status_for(
                        game_name,
                        getattr(game, "platform", "Unknown"),
                        detect_game_version(install_path),
                        game_structural_fingerprint(game_name, config_dicts),
                    ),
                    install_path,
                )
            except Exception:
                # Graceful degradation: network errors, timeouts, parsing
                # failures, etc. should not crash the background thread.
                return game_name, _UNABLE_TO_CHECK, None, [], {"status": "candidate", "reason": "detection_failed"}
            return game_name, found_files, settings, config_dicts, verification

        def _run_all() -> None:
            with concurrent.futures.ThreadPoolExecutor(max_workers=5) as executor:
                future_to_game = {
                    executor.submit(_detect, game): game for game in games
                }
                for future in concurrent.futures.as_completed(future_to_game):
                    try:
                        game_name, result, settings, config_dicts, verification = future.result()
                    except Exception:
                        # Defensive catch: future.result() itself should not
                        # raise since _detect handles its own errors, but guard
                        # against any unexpected executor-level failures.
                        game = future_to_game[future]
                        game_name = getattr(game, "name", str(game))
                        result = _UNABLE_TO_CHECK
                        settings = None
                        config_dicts = []
                        verification = {"status": "candidate", "reason": "detection_failed"}

                    row = rows_by_name.get(game_name)
                    if row is not None:
                        self.root.after(
                            0,
                            self._apply_detection_result,
                            row,
                            result,
                            settings,
                            config_dicts,
                            verification,
                        )

            # All done – update status bar back to a simple count
            self.root.after(
                0,
                self._status_label.configure,
                {"text": f"{len(self._game_rows)} game(s) found."},
            )

        threading.Thread(target=_run_all, daemon=True).start()

    def _apply_detection_result(
        self,
        row: GameRow,
        result: Any,
        settings: Optional[Dict[str, Any]],
        config_dicts: List[Dict[str, Any]],
        verification: Dict[str, Any],
    ) -> None:
        """Apply a background result only if its row belongs to the latest scan."""
        if row not in self._game_rows:
            return
        row.update_config_status(result)
        if settings is not None:
            row.update_key_settings(settings)
        if config_dicts:
            row.update_config_dicts(config_dicts)
        row.update_verification(verification)

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def _wiki_download_candidates(self, games: List[Any], retry: bool = False) -> List[Any]:
        candidates = []
        seen = set()
        for game in games:
            game_name = getattr(game, "name", str(game))
            normalized = game_name.casefold().strip()
            if normalized in seen:
                continue
            state = self._wiki_client.download_state(game_name)
            if state == "no_decision" or (retry and state != "cached"):
                candidates.append(game)
                seen.add(normalized)
        return candidates

    def _offer_wiki_download(self, games: List[Any], retry: bool = False) -> Optional[bool]:
        """Ask once before downloading Wiki data for uncached detected games."""
        candidates = self._wiki_download_candidates(games, retry=retry)
        if not candidates:
            return None

        count = len(candidates)
        candidate_names = [getattr(game, "name", str(game)) for game in candidates]
        displayed_names = candidate_names[:8]
        game_list = "\n".join(f"- {name}" for name in displayed_names)
        if count > len(displayed_names):
            game_list += f"\n- and {count - len(displayed_names)} more"
        accepted = messagebox.askyesno(
            "PCGamingWiki Data",
            f"Download PCGamingWiki configuration data for {count} detected game(s)?\n\n"
            f"{game_list}\n\n"
            "This data helps locate local game settings. Choosing No keeps scanning "
            "offline, and you can retry later with the Wiki Data button.",
        )
        decision = "accepted" if accepted else "declined"
        try:
            for game in candidates:
                game_name = getattr(game, "name", str(game))
                self._wiki_client.set_download_decision(game_name, decision)
        except OSError as exc:
            messagebox.showerror(
                "PCGamingWiki Data",
                f"Could not save the download decision:\n{exc}",
            )
            return False
        return accepted

    def _retry_wiki_download(self) -> None:
        candidates = self._wiki_download_candidates(self._detected_games, retry=True)
        if not candidates:
            messagebox.showinfo(
                "PCGamingWiki Data",
                "All detected games already have cached PCGamingWiki data.",
            )
            return
        if self._offer_wiki_download(candidates, retry=True):
            self._start_config_detection(candidates)

    def _select_all(self) -> None:
        for row in self._game_rows:
            row.var.set(True)

    def _deselect_all(self) -> None:
        for row in self._game_rows:
            row.var.set(False)

    def _safe_apply(self, row: GameRow, changes: Dict[str, str]) -> List[Dict[str, Any]]:
        game_version = detect_game_version(row.install_path)
        if (
            self._verification_registry.test_write_enabled()
            and not self._verification_registry.game_consent_granted(row.game_name, row.platform, game_version)
        ):
            if not messagebox.askyesno(
                "Confirm Writes For This Game",
                _game_consent_text(row.game_name, row.platform, game_version, row.verification),
            ):
                raise VerificationError("game_consent_required")
            self._verification_registry.grant_game_consent(
                row.game_name, row.platform, game_version, status=str(row.verification.get("status", "")),
            )

        # For GTA V Enhanced, _write_gta_enhanced_xml requires quick_preset, resolution,
        # screen_mode, upscaling/upscaling_mode, and frame_generation to be applied as
        # separate atomic writes, and refuses no-op writes.
        if "grand theft auto v enhanced" in row.game_name.casefold():
            cur = row._key_settings or {}
            filtered = {k: v for k, v in changes.items() if cur.get(k) != v}
            if not filtered:
                path_str = str(row._config_dicts[0].get("expanded_path", "")) if row._config_dicts else ""
                return [{"path": path_str, "status": "ok", "detail": "GTA V Enhanced settings already match target"}]
            batches: List[Dict[str, str]] = []
            if UPSCALING in filtered or UPSCALING_MODE in filtered:
                b = {}
                if UPSCALING in filtered:
                    b[UPSCALING] = filtered[UPSCALING]
                if UPSCALING_MODE in filtered:
                    b[UPSCALING_MODE] = filtered[UPSCALING_MODE]
                batches.append(b)
            for single_key in (FRAME_GENERATION, QUICK_PRESET, RESOLUTION, SCREEN_MODE):
                if single_key in filtered:
                    batches.append({single_key: filtered[single_key]})
            rem = {k: v for k, v in filtered.items() if k in ("vsync", "frame_limit")}
            if rem:
                batches.append(rem)
            last_res: List[Dict[str, Any]] = []
            for batch in batches:
                last_res = backup_and_write(
                    row.game_name,
                    row.platform,
                    game_version,
                    row._config_dicts,
                    batch,
                    write_settings,
                    self._verification_registry,
                    install_path=row.install_path or None,
                )
                for cfg in row._config_dicts:
                    ep = cfg.get("expanded_path")
                    if cfg.get("found") and ep and os.path.isfile(ep):
                        updated_file = _try_read_file(ep)
                        if updated_file.get("found"):
                            cfg["content"] = updated_file["content"]
            return last_res

        res = backup_and_write(
            row.game_name,
            row.platform,
            game_version,
            row._config_dicts,
            changes,
            write_settings,
            self._verification_registry,
            install_path=row.install_path or None,
        )
        for cfg in row._config_dicts:
            if cfg.get("type") == "registry" and cfg.get("registry_path"):
                updated_reg = _read_registry_key(cfg["registry_path"])
                if updated_reg.get("found"):
                    cfg["content"] = updated_reg["content"]
            elif cfg.get("found") and cfg.get("expanded_path") and os.path.isfile(cfg["expanded_path"]):
                updated_file = _try_read_file(cfg["expanded_path"])
                if updated_file.get("found"):
                    cfg["content"] = updated_file["content"]
        return res

    def _restore_original(self, row: GameRow) -> Dict[str, Any]:
        return restore_pristine_backup(
            row.game_name, self._verification_registry, install_path=row.install_path or None,
        )

    def _enable_test_writes(self) -> None:
        if self._verification_registry.test_write_enabled():
            self._verification_registry.disable_test_writes()
            self._test_write_btn.configure(text="Enable Test Writes")
            messagebox.showinfo("Test Writes", "Experimental write mode is disabled.")
            return
        if not messagebox.askyesno("Enable Writes - Disclaimer", DISCLAIMER_SUMMARY):
            return
        self._verification_registry.enable_test_writes()
        self._test_write_btn.configure(text="Disable Test Writes")
        messagebox.showinfo("Test Writes", "Experimental write mode is enabled for this Windows user.")

    def _offer_rule_update(self) -> None:
        if not messagebox.askyesno(
            "Verification Rules", "Check GitHub Releases for updated verification rules?"
        ):
            return
        threading.Thread(target=self._do_rule_update, daemon=True).start()

    def _do_rule_update(self) -> None:
        result = self._verification_registry.update()
        log_path = result.get("log_path", self._verification_registry.log_path)
        if result["updated"]:
            manifest_version = result.get("manifest_version", "unknown")
            self.root.after(0, self._refresh_verification_statuses, manifest_version)
            self.root.after(
                0,
                messagebox.showinfo,
                "Verification Rules",
                f"Verification rules {manifest_version} loaded. Refreshing game statuses.",
            )
        else:
            self.root.after(
                0, messagebox.showwarning, "Verification Rules",
                f"Update not applied: {result['error']}\n\nDetails logged to:\n{log_path}",
            )

    def _refresh_verification_statuses(self, manifest_version: str) -> None:
        """Re-evaluate visible rows against a newly installed rule manifest."""
        rows = list(self._game_rows)
        self._status_label.configure(text=f"Rules {manifest_version} loaded. Refreshing game statuses…")

        def _refresh() -> None:
            for row in rows:
                try:
                    verification = apply_anticheat_policy(
                        self._verification_registry.status_for(
                            row.game_name,
                            row.platform,
                            detect_game_version(row.install_path),
                            game_structural_fingerprint(row.game_name, row._config_dicts),
                        ),
                        row.install_path,
                    )
                except Exception:
                    verification = {"status": "candidate", "reason": "detection_failed"}
                self.root.after(0, row.update_verification, verification)
            self.root.after(
                0,
                self._status_label.configure,
                {"text": f"{len(rows)} game(s) found. Rules {manifest_version} loaded."},
            )

        threading.Thread(target=_refresh, daemon=True).start()

    def _export_diagnostics(self) -> None:
        selected = [row for row in self._game_rows if row.selected]
        if not selected:
            messagebox.showwarning("No Games Selected", "Select one or more games for diagnostics.")
            return
        report_games = [{
            "name": row.game_name,
            "platform": row.platform,
            "version": detect_game_version(row.install_path),
            "config_files": row._config_dicts,
            "parsed_settings": row._key_settings or {},
        } for row in selected]
        self._open_diagnostic_export_window(report_games)

    def _open_diagnostic_export_window(self, report_games: List[Dict[str, Any]]) -> None:
        preview = build_preview(report_games, include_content=False)
        window = ctk.CTkToplevel(self.root)
        window.title("Export Diagnostics")
        window.geometry("820x620")
        window.transient(self.root)
        window.grab_set()

        header = ctk.CTkFrame(window, fg_color="transparent")
        header.pack(fill="x", padx=12, pady=(12, 6))
        ctk.CTkLabel(
            header,
            text="Select diagnostic files",
            font=ctk.CTkFont(size=16, weight="bold"),
        ).pack(anchor="w")
        ctk.CTkLabel(
            header,
            text="Private-looking files and empty files are excluded by default. You can still choose them manually.",
            font=ctk.CTkFont(size=11),
            text_color="gray",
        ).pack(anchor="w", pady=(2, 0))

        include_content_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            header,
            text="Include anonymized config content",
            variable=include_content_var,
        ).pack(anchor="w", pady=(8, 0))

        list_frame = ctk.CTkScrollableFrame(window, label_text="Candidate Files")
        list_frame.pack(fill="both", expand=True, padx=12, pady=6)

        file_vars: Dict[str, Any] = {}
        defaults: Dict[str, bool] = {}
        for game_info in preview["games"]:
            ctk.CTkLabel(
                list_frame,
                text=f"{game_info['name']} [{game_info['platform']}]",
                font=ctk.CTkFont(size=13, weight="bold"),
            ).pack(anchor="w", padx=6, pady=(8, 2))
            files = game_info.get("files", [])
            if not files:
                ctk.CTkLabel(list_frame, text="No readable candidate files.", text_color="gray").pack(anchor="w", padx=18)
                continue
            for file_info in files:
                file_id = file_info["id"]
                defaults[file_id] = bool(file_info["default_selected"])
                var = ctk.BooleanVar(value=defaults[file_id])
                file_vars[file_id] = var
                row = ctk.CTkFrame(list_frame, corner_radius=6)
                row.pack(fill="x", padx=6, pady=3)
                basename = os.path.basename(str(file_info["path"])) or str(file_info["path"])
                ctk.CTkCheckBox(
                    row,
                    text=f"{basename} ({file_info['size_bytes']} bytes)",
                    variable=var,
                ).pack(anchor="w", padx=8, pady=(6, 0))
                ctk.CTkLabel(
                    row,
                    text=f"{file_info['selection_reason']}  •  {file_info['path']}",
                    font=ctk.CTkFont(size=10),
                    text_color="gray",
                    wraplength=740,
                    justify="left",
                ).pack(anchor="w", padx=28, pady=(0, 6))

        actions = ctk.CTkFrame(window, fg_color="transparent")
        actions.pack(fill="x", padx=12, pady=(4, 12))

        def _set_all(value: bool) -> None:
            for var in file_vars.values():
                var.set(value)

        def _set_recommended() -> None:
            for file_id, var in file_vars.items():
                var.set(defaults[file_id])

        def _create() -> None:
            selected_ids = [file_id for file_id, var in file_vars.items() if var.get()]
            include_content = bool(include_content_var.get())
            selected_preview = build_preview(report_games, include_content, selected_ids)
            selected_count = sum(1 for game in selected_preview["games"] for item in game["files"] if item["included"])
            if include_content and not messagebox.askyesno(
                "Confirm Content Export",
                f"Create a diagnostic ZIP with anonymized content from {selected_count} file(s)?\n\n"
                "Only share the ZIP through your approved private channel.",
                parent=window,
            ):
                return
            try:
                output = export_diagnostic_package(
                    report_games,
                    app_data_dir() / "reports",
                    include_content=include_content,
                    selected_file_ids=selected_ids,
                )
            except (OSError, ValueError) as exc:
                messagebox.showerror("Diagnostic Export Failed", str(exc), parent=window)
                return

            for child in window.winfo_children():
                child.destroy()
            window.geometry("620x300")

            complete = ctk.CTkFrame(window, fg_color="transparent")
            complete.pack(fill="both", expand=True, padx=24, pady=24)
            ctk.CTkLabel(
                complete,
                text="Diagnostics Exported",
                font=ctk.CTkFont(size=20, weight="bold"),
            ).pack(anchor="w")
            ctk.CTkLabel(
                complete,
                text=f"Created report for {len(report_games)} game(s).",
            ).pack(anchor="w", pady=(8, 0))
            ctk.CTkLabel(
                complete,
                text=str(output.parent),
                text_color="gray",
                wraplength=560,
                justify="left",
            ).pack(anchor="w", pady=(12, 0))
            ctk.CTkLabel(
                complete,
                text="Share it only through your approved private channel.",
                text_color="gray",
            ).pack(anchor="w", pady=(12, 0))

            complete_actions = ctk.CTkFrame(complete, fg_color="transparent")
            complete_actions.pack(fill="x", side="bottom")

            def _open_output_folder() -> None:
                try:
                    _open_export_folder(output)
                except OSError as exc:
                    messagebox.showerror("Open Folder Failed", str(exc), parent=window)

            ctk.CTkButton(
                complete_actions,
                text="Open Folder",
                width=120,
                command=_open_output_folder,
            ).pack(side="left")
            ctk.CTkButton(
                complete_actions,
                text="Close",
                width=95,
                fg_color="gray30",
                command=window.destroy,
            ).pack(side="right")

        ctk.CTkButton(actions, text="Select All", width=95, fg_color="gray30", command=lambda: _set_all(True)).pack(side="left", padx=4)
        ctk.CTkButton(actions, text="Select None", width=95, fg_color="gray30", command=lambda: _set_all(False)).pack(side="left", padx=4)
        ctk.CTkButton(actions, text="Recommended", width=120, fg_color="gray30", command=_set_recommended).pack(side="left", padx=4)
        ctk.CTkButton(actions, text="Cancel", width=95, fg_color="gray30", command=window.destroy).pack(side="right", padx=4)
        ctk.CTkButton(actions, text="Create ZIP", width=120, command=_create).pack(side="right", padx=4)

    def _export_selected(self) -> None:
        selected = [row for row in self._game_rows if row.selected]
        if not selected:
            messagebox.showwarning("No Games Selected", "Please select at least one game to export.")
            return

        output_path = filedialog.asksaveasfilename(
            title="Save Config Package",
            defaultextension=".json",
            filetypes=[("JSON Package", "*.json"), ("All Files", "*.*")],
        )
        if not output_path:
            return

        self._set_scanning(True)
        self._status_label.configure(text="Fetching config paths and exporting…")
        threading.Thread(
            target=self._do_export,
            args=(selected, output_path),
            daemon=True,
        ).start()

    def _do_export(self, rows: List[GameRow], output_path: str) -> None:
        exporter = ConfigExporter(wiki_client=self._wiki_client)
        try:
            exporter.export(rows, output_path)
            self.root.after(0, self._on_export_success, output_path)
        except Exception as exc:
            self.root.after(0, self._on_export_error, str(exc))

    def _on_export_success(self, output_path: str) -> None:
        self._set_scanning(False)
        self._status_label.configure(
            text=f"{len(self._game_rows)} game(s) found."
        )
        messagebox.showinfo(
            "Export Complete",
            f"Config package saved to:\n{output_path}",
        )

    def _on_export_error(self, error_msg: str) -> None:
        self._set_scanning(False)
        self._status_label.configure(
            text=f"{len(self._game_rows)} game(s) found."
        )
        messagebox.showerror("Export Failed", error_msg)

    def _import_config(self) -> None:
        package_path = filedialog.askopenfilename(
            title="Open Config Package",
            filetypes=[("JSON Package", "*.json"), ("All Files", "*.*")],
        )
        if not package_path:
            return

        if not messagebox.askyesno(
            "Confirm Import",
            "This will overwrite your local game configuration files.\n"
            "Are you sure you want to continue?",
        ):
            return

        self._set_scanning(True)
        self._status_label.configure(text="Importing configuration…")
        threading.Thread(
            target=self._do_import,
            args=(package_path,),
            daemon=True,
        ).start()

    def _do_import(self, package_path: str) -> None:
        try:
            restored = self._package.import_package(package_path)
            self.root.after(0, self._scan_games)
            count = sum(len(v) for v in restored.values())
            self.root.after(
                0,
                messagebox.showinfo,
                "Import Complete",
                f"Restored {count} config file(s) across {len(restored)} game(s).",
            )
        except Exception as exc:
            self.root.after(
                0,
                messagebox.showerror,
                "Import Failed",
                str(exc),
            )
        finally:
            self.root.after(0, self._set_scanning, False)
            self.root.after(
                0,
                self._status_label.configure,
                {"text": f"{len(self._game_rows)} game(s) found."},
            )

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def _global_apply(self) -> None:
        """Apply global settings to all games that support each changed setting."""
        # Gather which global settings the user changed
        global_changes: Dict[str, str] = {}
        for key, var in self._global_vars.items():
            val = var.get()
            if val != "—":
                global_changes[key] = val

        if not global_changes:
            messagebox.showinfo(
                "No Changes",
                "No global settings have been selected.\n"
                "Use the dropdowns in the Global Settings panel to choose values.",
            )
            return

        applicable, unmapped = _classify_global_apply_rows(self._game_rows, global_changes)
        unmapped_section = (
            f"\n\n⚠️ Installed games not mapped / 無法對應的已安裝遊戲 ({len(unmapped)}):\n"
            + "\n".join(f"  • {name} — {reason}" for name, reason in unmapped)
            if unmapped
            else ""
        )

        if not applicable:
            messagebox.showinfo(
                "No Applicable Games",
                "No games found that support the selected settings.\n"
                "Games need detected config files and matching options to apply settings."
                + unmapped_section,
            )
            return

        settings_desc = ", ".join(
            f"{DISPLAY_NAMES_EN.get(k, k)}: {v}" for k, v in global_changes.items()
        )
        game_list = "\n".join(
            f"  • {row.game_name} ({', '.join(f'{DISPLAY_NAMES_EN.get(k, k)}={v}' for k, v in game_changes.items())})"
            for row, game_changes in applicable
        )
        if not messagebox.askyesno(
            "Confirm Global Apply",
            f"Apply these settings to {len(applicable)} game(s)?\n\n"
            f"Settings: {settings_desc}\n\n"
            f"✅ Applicable games ({len(applicable)}):\n{game_list}"
            f"{unmapped_section}",
        ):
            return

        total_ok = 0
        total_err = 0
        error_details: List[str] = []

        for row, game_changes in applicable:
            if not game_changes:
                continue

            try:
                result = self._safe_apply(row, game_changes)
            except VerificationError as exc:
                total_err += 1
                error_details.append(f"{row.game_name}: {describe_verification_error(exc)}")
                continue
            for r in result:
                if r["status"] == "ok":
                    total_ok += 1
                    for key, val in game_changes.items():
                        if key in row._setting_labels:
                            row._setting_labels[key].configure(
                                text=val, text_color=("#1a8a4a", "#5af0a0")
                            )
                        if row._key_settings:
                            row._key_settings[key] = val
                elif r["status"] == "error":
                    total_err += 1
                    error_details.append(f"{row.game_name}: {r['detail']}")

        if error_details:
            msg = "\n".join(f"  • {e}" for e in error_details)
            messagebox.showwarning(
                "Global Apply Partial",
                f"Applied to {total_ok} file(s), {total_err} error(s):\n\n{msg}{unmapped_section}",
            )
        else:
            messagebox.showinfo(
                "Global Apply Complete",
                f"Successfully applied settings to {total_ok} config file(s) "
                f"across {len(applicable)} game(s).{unmapped_section}",
            )

    def _batch_apply(self) -> None:
        """Apply dropdown changes across all games that have pending changes."""
        applicable = []
        for row in self._game_rows:
            changes = row.get_pending_changes()
            if changes and row._config_dicts:
                applicable.append(row)

        if not applicable:
            messagebox.showinfo(
                "No Changes",
                "No settings have been changed in any game's dropdown.\n"
                "Use the dropdowns next to each setting to select new values.",
            )
            return

        game_list = "\n".join(f"  • {row.game_name}" for row in applicable)
        if not messagebox.askyesno(
            "Confirm Batch Apply",
            f"Apply setting changes to {len(applicable)} game(s)?\n\n{game_list}",
        ):
            return

        total_ok = 0
        total_err = 0
        error_details: List[str] = []

        for row in applicable:
            changes = row.get_pending_changes()
            try:
                result = self._safe_apply(row, changes)
            except VerificationError as exc:
                total_err += 1
                error_details.append(f"{row.game_name}: {describe_verification_error(exc)}")
                continue
            for r in result:
                if r["status"] == "ok":
                    total_ok += 1
                    # Update display labels
                    for key, val in changes.items():
                        if key in row._setting_labels:
                            row._setting_labels[key].configure(
                                text=val, text_color=("#1a8a4a", "#5af0a0")
                            )
                        if row._key_settings:
                            row._key_settings[key] = val
                elif r["status"] == "error":
                    total_err += 1
                    error_details.append(f"{row.game_name}: {r['detail']}")

        if error_details:
            msg = "\n".join(f"  • {e}" for e in error_details)
            messagebox.showwarning(
                "Batch Apply Partial",
                f"Applied to {total_ok} file(s), {total_err} error(s):\n\n{msg}",
            )
        else:
            messagebox.showinfo(
                "Batch Apply Complete",
                f"Successfully applied settings to {total_ok} config file(s) "
                f"across {len(applicable)} game(s).",
            )

    def run(self) -> None:
        """Start the Tkinter event loop."""
        self.root.mainloop()
