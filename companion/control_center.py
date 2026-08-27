"""Native control center for the CHZZK subtitle companion."""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
import urllib.error
import urllib.request
import winreg
from datetime import datetime
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any


PROJECT_DIR = Path(__file__).resolve().parent.parent
SETTINGS_PATH = PROJECT_DIR / "companion" / "data" / "launcher-settings.json"
DEFAULT_STREAM_URL = "https://chzzk.naver.com/"
DASHBOARD_URL = "http://127.0.0.1:8766/"
HEALTH_URL = "http://127.0.0.1:8766/api/health"
TRANSCRIPT_URL = "http://127.0.0.1:8766/api/live"
TRANSLATE_CAPTION_URL = "http://127.0.0.1:8766/api/translate-caption"
DEFAULT_SETTINGS = {"stream_url": DEFAULT_STREAM_URL, "mode": "adaptive", "gui_english": True}
MIN_TRANSLATION_CHARACTERS = 16
TRANSLATION_INTERVAL_SECONDS = 5.2


def load_settings(path: Path = SETTINGS_PATH) -> dict[str, Any]:
    settings = dict(DEFAULT_SETTINGS)
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return settings
    if isinstance(saved, dict):
        stream_url = str(saved.get("stream_url", "")).strip()
        mode = str(saved.get("mode", "")).strip()
        if stream_url.startswith("https://chzzk.naver.com/"):
            settings["stream_url"] = stream_url
        if mode in {"local", "adaptive"}:
            settings["mode"] = mode
        if isinstance(saved.get("gui_english"), bool):
            settings["gui_english"] = saved["gui_english"]
    return settings


def save_settings(settings: dict[str, Any], path: Path = SETTINGS_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def build_server_command(python_executable: Path, mode: str) -> list[str]:
    command = [
        str(python_executable),
        "-u",
        str(PROJECT_DIR / "companion" / "server.py"),
        "--model",
        "small",
        "--device",
        "cpu",
    ]
    if mode == "adaptive":
        command.extend(("--agent", "adaptive", "--require-api-key"))
    return command


def companion_health(timeout: float = 0.7) -> dict[str, Any] | None:
    try:
        with urllib.request.urlopen(HEALTH_URL, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (OSError, urllib.error.URLError, json.JSONDecodeError):
        return None
    if payload.get("ok") and payload.get("service") == "chzzk-local-korean-subtitles":
        return payload
    return None


def transcript_state(timeout: float = 0.7) -> dict[str, Any] | None:
    try:
        with urllib.request.urlopen(TRANSCRIPT_URL, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (OSError, urllib.error.URLError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def translate_caption(sentence: str, previous_sentence: str, next_sentence: str) -> str:
    body = json.dumps(
        {
            "sentence": sentence,
            "previous_sentence": previous_sentence,
            "next_sentence": next_sentence,
        },
        ensure_ascii=False,
    ).encode("utf-8")
    request = urllib.request.Request(
        TRANSLATE_CAPTION_URL,
        data=body,
        headers={"Content-Type": "application/json", "Origin": DASHBOARD_URL.rstrip("/")},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=35) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        try:
            payload = json.loads(error.read().decode("utf-8"))
            message = str(payload.get("error", "English translation unavailable"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            message = "English translation unavailable"
        raise RuntimeError(message) from error
    translation = str(payload.get("translation", "")).strip()
    if not translation:
        raise RuntimeError(str(payload.get("error", "English translation unavailable")))
    return translation


def normalized_caption(text: str) -> str:
    return "".join(character.casefold() for character in text if character.isalnum())


def caption_lcs_length(left: str, right: str) -> int:
    previous = [0] * (len(right) + 1)
    for left_character in left:
        current = [0] * (len(right) + 1)
        for index, right_character in enumerate(right):
            current[index + 1] = (
                previous[index] + 1
                if left_character == right_character
                else max(previous[index + 1], current[index])
            )
        previous = current
    return previous[-1]


def is_rolling_revision(previous_entry: dict[str, Any], next_entry: dict[str, Any]) -> bool:
    try:
        elapsed = abs(
            (datetime.fromisoformat(str(next_entry.get("timestamp", "")))
             - datetime.fromisoformat(str(previous_entry.get("timestamp", "")))).total_seconds()
        )
    except ValueError:
        return False
    if elapsed > 9:
        return False
    previous = normalized_caption(str(previous_entry.get("text", "")))
    next_text = normalized_caption(str(next_entry.get("text", "")))
    if len(previous) < 6 or len(next_text) < 6 or previous[:2] != next_text[:2]:
        return False
    if previous in next_text or next_text in previous:
        return True
    shared = caption_lcs_length(previous, next_text)
    return shared / min(len(previous), len(next_text)) >= 0.68 and shared / max(len(previous), len(next_text)) >= 0.55


def collapse_rolling_revisions(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    collapsed: list[dict[str, Any]] = []
    for entry in entries:
        if collapsed and is_rolling_revision(collapsed[-1], entry):
            collapsed[-1] = entry
        else:
            collapsed.append(entry)
    return collapsed


def find_chrome() -> Path | None:
    candidates = [
        Path(os.environ.get("PROGRAMFILES", "")) / "Google" / "Chrome" / "Application" / "chrome.exe",
        Path(os.environ.get("PROGRAMFILES(X86)", "")) / "Google" / "Chrome" / "Application" / "chrome.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "Application" / "chrome.exe",
    ]
    for hive, key_name in (
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe"),
    ):
        try:
            with winreg.OpenKey(hive, key_name) as key:
                candidates.insert(0, Path(str(winreg.QueryValue(key, None))))
        except OSError:
            pass
    return next((candidate for candidate in candidates if candidate.is_file()), None)


class ControlCenter:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.settings = load_settings()
        if self.settings["mode"] == "adaptive" and not (PROJECT_DIR / ".env").exists():
            self.settings["mode"] = "local"
        self.process: subprocess.Popen[str] | None = None
        self.process_output: queue.Queue[str] = queue.Queue()
        self.ui_events: queue.Queue[tuple[str, str, str]] = queue.Queue()
        self.review_opened_for_process = False
        self.start_everything_pending = False
        self.last_health: dict[str, Any] | None = None
        self.latest_transcript_state: dict[str, Any] | None = None
        self.translation_states: dict[str, dict[str, str]] = {}
        self.seen_caption_ids: set[str] = set()
        self.pending_translation: dict[str, str] | None = None
        self.translation_active = False
        self.last_translation_request = 0.0
        self.root.title("CHZZK Subtitle Control Center")
        self.root.geometry("930x860")
        self.root.minsize(760, 680)
        self.root.configure(bg="#0d1512")
        self._configure_styles()
        self._build()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(250, self._poll)

    def _configure_styles(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("Root.TFrame", background="#0d1512")
        style.configure("Panel.TFrame", background="#16221d")
        style.configure("Root.TLabel", background="#0d1512", foreground="#dcece3", font=("Segoe UI", 11))
        style.configure("Muted.TLabel", background="#0d1512", foreground="#89a497", font=("Segoe UI", 10))
        style.configure("Title.TLabel", background="#0d1512", foreground="#f2faf5", font=("Segoe UI", 23, "bold"))
        style.configure("Status.TLabel", background="#16221d", foreground="#8fffc8", font=("Segoe UI", 13, "bold"))
        style.configure("Primary.TButton", font=("Segoe UI", 12, "bold"), padding=(18, 13))
        style.configure("Action.TButton", font=("Segoe UI", 10), padding=(12, 9))
        style.configure("Stop.TButton", font=("Segoe UI", 10, "bold"), padding=(12, 9))
        style.configure("TCombobox", padding=5)

    def _build(self) -> None:
        outer = ttk.Frame(self.root, padding=22, style="Root.TFrame")
        outer.pack(fill="both", expand=True)
        ttk.Label(outer, text="CHZZK Subtitle Control Center", style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            outer,
            text="Start the companion, open the stream and dashboard, manage the extension, and review vocabulary from one place.",
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(3, 16))

        status_panel = ttk.Frame(outer, padding=16, style="Panel.TFrame")
        status_panel.pack(fill="x")
        self.status_label = ttk.Label(status_panel, text="Checking companion…", style="Status.TLabel")
        self.status_label.pack(side="left")
        self.step_label = ttk.Label(
            status_panel,
            text="",
            background="#16221d",
            foreground="#b4c8bd",
            font=("Segoe UI", 10),
        )
        self.step_label.pack(side="right")

        settings_panel = ttk.Frame(outer, style="Root.TFrame")
        settings_panel.pack(fill="x", pady=(16, 10))
        ttk.Label(settings_panel, text="Mode", style="Root.TLabel").pack(side="left")
        self.mode_var = tk.StringVar(value=self.settings["mode"])
        self.mode_box = ttk.Combobox(
            settings_panel,
            textvariable=self.mode_var,
            values=("adaptive", "local"),
            state="readonly",
            width=12,
        )
        self.mode_box.pack(side="left", padx=(8, 18))
        self.mode_box.bind("<<ComboboxSelected>>", self._mode_changed)
        self.gui_english_var = tk.BooleanVar(value=bool(self.settings.get("gui_english", True)))
        self.gui_english_check = ttk.Checkbutton(
            settings_panel,
            text="English in GUI",
            variable=self.gui_english_var,
            command=self._english_changed,
        )
        self.gui_english_check.pack(side="left", padx=(0, 18))
        ttk.Label(settings_panel, text="CHZZK URL", style="Root.TLabel").pack(side="left")
        self.url_var = tk.StringVar(value=self.settings["stream_url"])
        self.url_entry = ttk.Entry(settings_panel, textvariable=self.url_var)
        self.url_entry.pack(side="left", fill="x", expand=True, padx=(8, 0))

        self.start_all_button = ttk.Button(
            outer,
            text="Start Everything",
            style="Primary.TButton",
            command=self.start_everything,
        )
        self.start_all_button.pack(fill="x", pady=(4, 12))

        actions = ttk.Frame(outer, style="Root.TFrame")
        actions.pack(fill="x")
        self.start_button = ttk.Button(actions, text="Start companion", style="Action.TButton", command=self.start_companion)
        self.start_button.grid(row=0, column=0, sticky="ew", padx=(0, 7), pady=5)
        self.stop_button = ttk.Button(actions, text="Stop + review", style="Stop.TButton", command=self.stop_companion)
        self.stop_button.grid(row=0, column=1, sticky="ew", padx=7, pady=5)
        ttk.Button(actions, text="Open CHZZK", style="Action.TButton", command=self.open_chzzk).grid(row=0, column=2, sticky="ew", padx=7, pady=5)
        ttk.Button(actions, text="Open transcript", style="Action.TButton", command=lambda: self.open_chrome(DASHBOARD_URL)).grid(row=0, column=3, sticky="ew", padx=(7, 0), pady=5)
        ttk.Button(actions, text="Extension setup", style="Action.TButton", command=lambda: self.open_chrome("chrome://extensions/")).grid(row=1, column=0, sticky="ew", padx=(0, 7), pady=5)
        ttk.Button(actions, text="Review vocabulary", style="Action.TButton", command=self.open_review).grid(row=1, column=1, sticky="ew", padx=7, pady=5)
        ttk.Button(actions, text="Refresh League data", style="Action.TButton", command=self.refresh_league_data).grid(row=1, column=2, sticky="ew", padx=7, pady=5)
        ttk.Button(actions, text="Open saved vocabulary", style="Action.TButton", command=self.open_vocabulary_folder).grid(row=1, column=3, sticky="ew", padx=(7, 0), pady=5)
        for column in range(4):
            actions.columnconfigure(column, weight=1)

        self.extension_instruction = ttk.Label(
            outer,
            text="After Start Everything: keep CHZZK active and press Ctrl+Shift+Y (or click the extension, then Start subtitles). Chrome requires this user action.",
            style="Muted.TLabel",
            wraplength=860,
            justify="left",
        )
        self.extension_instruction.pack(anchor="w", pady=(10, 8))

        notebook = ttk.Notebook(outer)
        notebook.pack(fill="both", expand=True, pady=(4, 0))
        transcript_panel = ttk.Frame(notebook, padding=8, style="Root.TFrame")
        activity_panel = ttk.Frame(notebook, padding=8, style="Root.TFrame")
        notebook.add(transcript_panel, text="Live transcript")
        notebook.add(activity_panel, text="Activity")
        self.live_transcript = tk.Text(
            transcript_panel,
            height=15,
            wrap="word",
            bg="#101713",
            fg="#ecf7f1",
            insertbackground="#cfe0d7",
            relief="flat",
            padx=14,
            pady=12,
            font=("Malgun Gothic", 11),
        )
        self.live_transcript.pack(fill="both", expand=True)
        self.live_transcript.tag_configure("time", foreground="#7f9d8f", font=("Segoe UI", 9))
        self.live_transcript.tag_configure("korean", foreground="#f1faf5", spacing1=3)
        self.live_transcript.tag_configure("english", foreground="#83efbd", spacing3=8)
        self.live_transcript.tag_configure("pending", foreground="#708a7d", spacing3=8)
        self.live_transcript.configure(state="disabled")
        self.log = tk.Text(
            activity_panel,
            height=13,
            wrap="word",
            bg="#101713",
            fg="#cfe0d7",
            insertbackground="#cfe0d7",
            relief="flat",
            padx=12,
            pady=10,
            font=("Cascadia Mono", 9),
        )
        self.log.pack(fill="both", expand=True)
        self.log.configure(state="disabled")

    def append_log(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text.rstrip() + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _mode_changed(self, _event: object | None = None) -> None:
        if self.mode_var.get() == "local":
            self.gui_english_var.set(False)
        self._persist_settings()

    def _english_changed(self) -> None:
        if self.gui_english_var.get() and self.mode_var.get() == "local":
            self.gui_english_var.set(False)
            messagebox.showinfo(
                "Adaptive mode required",
                "Live English uses the saved API key. Choose adaptive mode to enable it.",
                parent=self.root,
            )
        if not self.gui_english_var.get():
            self.pending_translation = None
        self._persist_settings()
        if self.latest_transcript_state:
            self._render_live_transcript(self.latest_transcript_state)

    def _persist_settings(self) -> bool:
        stream_url = self.url_var.get().strip()
        if not stream_url.startswith("https://chzzk.naver.com/"):
            messagebox.showerror("Invalid CHZZK URL", "Enter a https://chzzk.naver.com/ URL.", parent=self.root)
            return False
        self.settings = {
            "stream_url": stream_url,
            "mode": self.mode_var.get(),
            "gui_english": bool(self.gui_english_var.get()),
        }
        try:
            save_settings(self.settings)
        except OSError as error:
            messagebox.showerror("Could not save settings", str(error), parent=self.root)
            return False
        return True

    def start_everything(self) -> None:
        if not self._persist_settings():
            return
        already_running = companion_health() is not None
        self.start_companion()
        if already_running:
            self._open_browser_bundle()
        else:
            self.open_chzzk()
            self.start_everything_pending = True
            self.step_label.configure(text="Loading model…")
            self.append_log("Opened CHZZK while the local model loads. The dashboard will open when ready.")

    def _open_browser_bundle(self) -> None:
        self.open_chrome(DASHBOARD_URL)
        self.open_chrome(self.url_var.get().strip())
        self.step_label.configure(text="Next: press Ctrl+Shift+Y in CHZZK")
        self.append_log("Companion ready. Focused CHZZK; press Ctrl+Shift+Y to start the extension capture.")

    def start_companion(self) -> None:
        if not self._persist_settings():
            return
        health = companion_health()
        if health:
            self.append_log(f"Companion is already running (version {health.get('version', '?')}).")
            return
        python_executable = PROJECT_DIR / ".venv" / "Scripts" / "python.exe"
        if not python_executable.exists():
            messagebox.showerror("Setup required", "Run setup.cmd first.", parent=self.root)
            return
        if self.mode_var.get() == "adaptive" and not (PROJECT_DIR / ".env").exists():
            messagebox.showerror(
                "API key required",
                "Adaptive mode needs the saved .env key. Run set-api-key.cmd, or choose local mode.",
                parent=self.root,
            )
            return
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            self.process = subprocess.Popen(
                build_server_command(python_executable, self.mode_var.get()),
                cwd=PROJECT_DIR,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=creation_flags,
            )
        except OSError as error:
            messagebox.showerror("Could not start companion", str(error), parent=self.root)
            return
        self.review_opened_for_process = False
        threading.Thread(target=self._read_process_output, daemon=True).start()
        self.append_log(f"Starting {self.mode_var.get()} companion…")

    def _read_process_output(self) -> None:
        if not self.process or not self.process.stdout:
            return
        for line in self.process.stdout:
            self.process_output.put(line)

    def stop_companion(self) -> None:
        if not self.process or self.process.poll() is not None:
            health = companion_health()
            if health:
                messagebox.showinfo(
                    "Companion started elsewhere",
                    "This companion was started by a CMD window. Close that window or press Ctrl+C there; this control center will manage processes it starts.",
                    parent=self.root,
                )
            else:
                self.open_review()
            return
        self.append_log("Stopping companion…")
        self.process.terminate()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=3)
        self._open_review_once()

    def open_chrome(self, url: str) -> None:
        chrome = find_chrome()
        if chrome is None:
            messagebox.showerror("Chrome not found", "Google Chrome could not be located.", parent=self.root)
            return
        try:
            subprocess.Popen([str(chrome), url])
        except OSError as error:
            messagebox.showerror("Could not open Chrome", str(error), parent=self.root)

    def open_chzzk(self) -> None:
        if self._persist_settings():
            self.open_chrome(self.url_var.get().strip())

    def open_review(self) -> None:
        pythonw = PROJECT_DIR / ".venv" / "Scripts" / "pythonw.exe"
        script = PROJECT_DIR / "companion" / "vocabulary_review.py"
        if not pythonw.exists():
            messagebox.showerror("Setup required", "Run setup.cmd first.", parent=self.root)
            return
        try:
            subprocess.Popen([str(pythonw), str(script)], cwd=PROJECT_DIR)
        except OSError as error:
            messagebox.showerror("Could not open review", str(error), parent=self.root)

    def _open_review_once(self) -> None:
        if self.review_opened_for_process:
            return
        self.review_opened_for_process = True
        self.open_review()
        self.append_log("Opened today's clicked-vocabulary review.")

    def refresh_league_data(self) -> None:
        python = PROJECT_DIR / ".venv" / "Scripts" / "python.exe"
        script = PROJECT_DIR / "companion" / "seed_league_glossary.py"
        if not python.exists():
            messagebox.showerror("Setup required", "Run setup.cmd first.", parent=self.root)
            return
        self.append_log("Refreshing Riot champion, item, and League terminology data…")

        def worker() -> None:
            try:
                result = subprocess.run(
                    [str(python), str(script)],
                    cwd=PROJECT_DIR,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=90,
                    check=False,
                )
                output = (result.stdout + result.stderr).strip() or f"Refresh exited with code {result.returncode}."
            except (OSError, subprocess.TimeoutExpired) as error:
                output = f"League data refresh failed: {error}"
            self.process_output.put(output + "\n")

        threading.Thread(target=worker, daemon=True).start()

    def open_vocabulary_folder(self) -> None:
        path = PROJECT_DIR / "saved-vocabulary"
        path.mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(path)  # type: ignore[attr-defined]
        except OSError as error:
            messagebox.showerror("Could not open folder", str(error), parent=self.root)

    def _update_live_transcript(self) -> None:
        state = transcript_state(timeout=0.35)
        if state is None:
            return
        transcript_file = str(state.get("transcript_data_file", ""))
        if transcript_file and transcript_file != getattr(self, "transcript_file", ""):
            self.transcript_file = transcript_file
            self.translation_states.clear()
            self.seen_caption_ids.clear()
            self.pending_translation = None
        self.latest_transcript_state = state
        entries = [entry for entry in state.get("entries", []) if isinstance(entry, dict)]
        new_entries = [entry for entry in entries if str(entry.get("id", "")) not in self.seen_caption_ids]
        self.seen_caption_ids.update(str(entry.get("id", "")) for entry in entries)

        agent = state.get("agent", {})
        english_available = (
            str(agent.get("mode", "")) in {"adaptive", "always"}
            and bool(agent.get("translation_enabled"))
        )
        self.gui_english_check.configure(state="normal" if english_available else "disabled")
        if self.gui_english_var.get() and english_available and new_entries:
            candidate = new_entries[-1]
            sentence = str(candidate.get("text", "")).strip()
            key = str(candidate.get("id", ""))
            if len(normalized_caption(sentence)) >= MIN_TRANSLATION_CHARACTERS:
                try:
                    index = entries.index(candidate)
                except ValueError:
                    index = len(entries) - 1
                if self.pending_translation:
                    old_key = self.pending_translation["key"]
                    if self.translation_states.get(old_key, {}).get("status") == "queued":
                        self.translation_states[old_key] = {"status": "skipped"}
                self.pending_translation = {
                    "key": key,
                    "sentence": sentence,
                    "previous_sentence": str(entries[index - 1].get("text", "")) if index > 0 else "",
                    "next_sentence": str(entries[index + 1].get("text", "")) if index + 1 < len(entries) else "",
                }
                self.translation_states[key] = {"status": "queued"}
        self._maybe_start_translation()
        self._render_live_transcript(state)

    def _maybe_start_translation(self) -> None:
        if self.translation_active or not self.pending_translation or not self.gui_english_var.get():
            return
        if time.monotonic() - self.last_translation_request < TRANSLATION_INTERVAL_SECONDS:
            return
        job = self.pending_translation
        self.pending_translation = None
        self.translation_active = True
        self.last_translation_request = time.monotonic()
        self.translation_states[job["key"]] = {"status": "loading"}

        def worker() -> None:
            try:
                translation = translate_caption(
                    job["sentence"],
                    job["previous_sentence"],
                    job["next_sentence"],
                )
                self.ui_events.put(("translation_ready", job["key"], translation))
            except (OSError, RuntimeError, urllib.error.URLError) as error:
                self.ui_events.put(("translation_error", job["key"], str(error)))

        threading.Thread(target=worker, daemon=True).start()

    def _render_live_transcript(self, state: dict[str, Any]) -> None:
        entries = collapse_rolling_revisions(
            [entry for entry in state.get("entries", []) if isinstance(entry, dict)]
        )[-40:]
        self.live_transcript.configure(state="normal")
        self.live_transcript.delete("1.0", "end")
        if not entries:
            self.live_transcript.insert("end", "Live Korean captions will appear here after the extension starts.\n", "pending")
        for entry in entries:
            timestamp = str(entry.get("timestamp", ""))
            try:
                time_label = datetime.fromisoformat(timestamp).strftime("%I:%M:%S %p")
            except ValueError:
                time_label = timestamp
            key = str(entry.get("id", ""))
            self.live_transcript.insert("end", f"{time_label}\n", "time")
            self.live_transcript.insert("end", str(entry.get("text", "")) + "\n", "korean")
            if self.gui_english_var.get():
                translation_state = self.translation_states.get(key, {})
                status = translation_state.get("status")
                if status == "ready":
                    self.live_transcript.insert("end", translation_state.get("text", "") + "\n", "english")
                elif status in {"queued", "loading"}:
                    label = "Translating…" if status == "loading" else "Queued for English…"
                    self.live_transcript.insert("end", label + "\n", "pending")
                elif status == "error":
                    self.live_transcript.insert("end", "English unavailable: " + translation_state.get("text", "") + "\n", "pending")
            self.live_transcript.insert("end", "\n")
        self.live_transcript.see("end")
        self.live_transcript.configure(state="disabled")

    def _poll(self) -> None:
        while True:
            try:
                line = self.process_output.get_nowait()
            except queue.Empty:
                break
            self.append_log(line)

        while True:
            try:
                event, key, value = self.ui_events.get_nowait()
            except queue.Empty:
                break
            self.translation_active = False
            if event == "translation_ready":
                self.translation_states[key] = {"status": "ready", "text": value}
            else:
                self.translation_states[key] = {"status": "error", "text": value}
            if self.latest_transcript_state:
                self._render_live_transcript(self.latest_transcript_state)

        health = companion_health(timeout=0.25)
        self.last_health = health
        owned_running = self.process is not None and self.process.poll() is None
        if health:
            ownership = "control center" if owned_running else "another window"
            self.status_label.configure(text=f"Running · version {health.get('version', '?')} · {ownership}")
            self.start_button.configure(state="disabled")
            self.stop_button.configure(state="normal" if owned_running else "disabled")
            if self.start_everything_pending:
                self.start_everything_pending = False
                self._open_browser_bundle()
            self._update_live_transcript()
        elif owned_running:
            self.status_label.configure(text="Starting model…")
            self.start_button.configure(state="disabled")
            self.stop_button.configure(state="normal")
        else:
            self.status_label.configure(text="Stopped")
            self.start_button.configure(state="normal")
            self.stop_button.configure(state="normal")
            self.gui_english_check.configure(state="normal" if self.mode_var.get() == "adaptive" else "disabled")

        if self.process is not None and self.process.poll() is not None and not self.review_opened_for_process:
            self.append_log(f"Companion exited with code {self.process.returncode}.")
            self._open_review_once()
        self.root.after(900, self._poll)

    def _on_close(self) -> None:
        if self.process is not None and self.process.poll() is None:
            should_stop = messagebox.askyesno(
                "Stop subtitles?",
                "The companion is still running. Stop it, open vocabulary review, and close the control center?",
                parent=self.root,
            )
            if not should_stop:
                return
            self.stop_companion()
        self.root.destroy()


def main() -> None:
    root = tk.Tk()
    ControlCenter(root)
    root.mainloop()


if __name__ == "__main__":
    main()
