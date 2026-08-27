"""Native end-of-session review for clicked Korean vocabulary."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import tkinter as tk
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any


PROJECT_DIR = Path(__file__).resolve().parent.parent
VOCABULARY_DIR = PROJECT_DIR / "saved-vocabulary"
STRUCTURED_JOURNAL = VOCABULARY_DIR / "clicked-vocabulary.jsonl"
LEGACY_JOURNAL = VOCABULARY_DIR / "clicked-vocabulary.txt"
REVIEW_STATE = VOCABULARY_DIR / "vocabulary-review-state.json"
LEARNED_LIST = VOCABULARY_DIR / "learned-vocabulary.md"


FIELD_MAP = {
    "Word": "word",
    "Meaning here": "meaning",
    "Used at": "caption_timestamp",
    "Used in": "sentence",
    "Full caption translation": "sentence_translation",
    "Why / context": "note",
    "Previous caption": "previous_sentence",
    "Next caption": "next_sentence",
    "Translation source": "translation_source",
}


def normalized_word(value: str) -> str:
    return re.sub(r"\s+", "", value).casefold()


def timestamp_digits(value: str) -> str:
    return "".join(re.findall(r"\d", value))[:14]


def record_fingerprint(record: dict[str, Any]) -> str:
    parts = (
        normalized_word(str(record.get("word", ""))),
        timestamp_digits(str(record.get("looked_up_at", ""))),
        str(record.get("sentence", "")).strip(),
    )
    return hashlib.sha256("\0".join(parts).encode("utf-8")).hexdigest()[:24]


def record_date(record: dict[str, Any]) -> date | None:
    value = str(record.get("looked_up_at", ""))
    match = re.match(r"(\d{4})-(\d{2})-(\d{2})", value)
    if not match:
        return None
    try:
        return date(*(int(part) for part in match.groups()))
    except ValueError:
        return None


def load_jsonl_records(path: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return records
    for line in lines:
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(record, dict) and str(record.get("word", "")).strip():
            record.setdefault("id", record_fingerprint(record))
            records.append(record)
    return records


def load_legacy_records(path: Path) -> list[dict[str, Any]]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    records: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line in lines:
        timestamp_match = re.match(r"^\[(\d{4}-\d{2}-\d{2} .+)]$", line.strip())
        if timestamp_match:
            if current and current.get("word"):
                current["id"] = record_fingerprint(current)
                records.append(current)
            current = {"looked_up_at": timestamp_match.group(1)}
            continue
        if current is None:
            continue
        if line.strip() == "---":
            if current.get("word"):
                current["id"] = record_fingerprint(current)
                records.append(current)
            current = None
            continue
        if ": " not in line:
            continue
        label, value = line.split(": ", 1)
        key = FIELD_MAP.get(label)
        if key:
            current[key] = value.strip()
    if current and current.get("word"):
        current["id"] = record_fingerprint(current)
        records.append(current)
    return records


def load_all_records(structured_path: Path, legacy_path: Path) -> list[dict[str, Any]]:
    combined = load_jsonl_records(structured_path) + load_legacy_records(legacy_path)
    deduplicated: dict[str, dict[str, Any]] = {}
    for record in combined:
        deduplicated[record_fingerprint(record)] = record
    return sorted(deduplicated.values(), key=lambda item: str(item.get("looked_up_at", "")))


class VocabularyReviewStore:
    def __init__(
        self,
        vocabulary_dir: Path = VOCABULARY_DIR,
        review_date: date | None = None,
    ) -> None:
        self.vocabulary_dir = vocabulary_dir
        self.review_date = review_date or datetime.now().astimezone().date()
        self.structured_path = vocabulary_dir / STRUCTURED_JOURNAL.name
        self.legacy_path = vocabulary_dir / LEGACY_JOURNAL.name
        self.state_path = vocabulary_dir / REVIEW_STATE.name
        self.learned_path = vocabulary_dir / LEARNED_LIST.name
        self.state = self._load_state()
        todays_records = [
            record
            for record in load_all_records(self.structured_path, self.legacy_path)
            if record_date(record) == self.review_date
        ]
        grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for record in todays_records:
            key = normalized_word(str(record.get("word", "")))
            if key:
                grouped[key].append(record)
        self.groups = dict(grouped)

    def _load_state(self) -> dict[str, Any]:
        try:
            state = json.loads(self.state_path.read_text(encoding="utf-8"))
            if isinstance(state, dict):
                state.setdefault("version", 1)
                state.setdefault("decisions", {})
                return state
        except (OSError, json.JSONDecodeError):
            pass
        return {"version": 1, "decisions": {}}

    def _save_state(self) -> None:
        self.vocabulary_dir.mkdir(parents=True, exist_ok=True)
        temporary = self.state_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temporary.replace(self.state_path)

    def decision(self, key: str) -> str:
        return str(self.state.get("decisions", {}).get(key, {}).get("decision", "pending"))

    def pending_keys(self) -> list[str]:
        return [key for key in self.groups if self.decision(key) == "pending"]

    def decide(self, key: str, decision: str) -> None:
        if decision not in {"learned", "known"} or key not in self.groups:
            raise ValueError("Invalid vocabulary decision")
        records = self.groups[key]
        self.state.setdefault("decisions", {})[key] = {
            "word": str(records[-1].get("word", "")),
            "decision": decision,
            "decided_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "record_ids": [str(record.get("id", "")) for record in records],
        }
        if decision == "learned":
            self._append_learned_word(key, records)
        self._save_state()

    def _append_learned_word(self, key: str, records: list[dict[str, Any]]) -> None:
        self.vocabulary_dir.mkdir(parents=True, exist_ok=True)
        is_new = not self.learned_path.exists() or self.learned_path.stat().st_size == 0
        latest = records[-1]
        meanings = list(dict.fromkeys(str(item.get("meaning", "")).strip() for item in records if item.get("meaning")))
        notes = list(dict.fromkeys(str(item.get("note", "")).strip() for item in records if item.get("note")))
        lines = []
        if is_new:
            lines.extend(("# Learned Korean Vocabulary", "", "Words approved in the end-of-session review.", ""))
        lines.extend(
            (
                f"## {latest.get('word', key)}",
                "",
                f"- Added: {datetime.now().astimezone().isoformat(timespec='seconds')}",
                f"- Meaning: {' / '.join(meanings) or 'Not recorded'}",
            )
        )
        if notes:
            lines.append(f"- Context note: {' / '.join(notes)}")
        lines.extend(("", "### Usage examples", ""))
        for record in records[-5:]:
            lines.append(f"- Korean: {record.get('sentence', '')}")
            if record.get("sentence_translation"):
                lines.append(f"  English: {record['sentence_translation']}")
            if record.get("caption_timestamp"):
                lines.append(f"  Stream time: {record['caption_timestamp']}")
            if record.get("previous_sentence"):
                lines.append(f"  Previous: {record['previous_sentence']}")
            if record.get("next_sentence"):
                lines.append(f"  Next: {record['next_sentence']}")
        lines.extend(("", "---", ""))
        with self.learned_path.open("a", encoding="utf-8") as stream:
            stream.write("\n".join(lines))


class VocabularyReviewApp:
    def __init__(self, root: tk.Tk, store: VocabularyReviewStore) -> None:
        self.root = root
        self.store = store
        self.queue = store.pending_keys()
        self.learned_this_run = 0
        self.known_this_run = 0
        self.deferred_this_run = 0
        self.root.title("Korean Vocabulary Review")
        self.root.geometry("820x650")
        self.root.minsize(660, 520)
        self.root.configure(bg="#111915")
        self._configure_styles()
        self._build()
        self._show_next()

    def _configure_styles(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("Review.TFrame", background="#111915")
        style.configure("Card.TFrame", background="#18231e")
        style.configure("Review.TLabel", background="#111915", foreground="#dcebe3", font=("Segoe UI", 11))
        style.configure("Muted.TLabel", background="#111915", foreground="#8eaa9b", font=("Segoe UI", 10))
        style.configure("Word.TLabel", background="#18231e", foreground="#8fffc8", font=("Malgun Gothic", 25, "bold"))
        style.configure("Meaning.TLabel", background="#18231e", foreground="#f0f7f3", font=("Segoe UI", 14))
        style.configure("Learn.TButton", font=("Segoe UI", 11, "bold"), padding=(18, 10))
        style.configure("Known.TButton", font=("Segoe UI", 11), padding=(18, 10))
        style.configure("Later.TButton", font=("Segoe UI", 10), padding=(14, 9))

    def _build(self) -> None:
        outer = ttk.Frame(self.root, padding=22, style="Review.TFrame")
        outer.pack(fill="both", expand=True)
        ttk.Label(outer, text="TODAY'S CLICKED WORDS", style="Muted.TLabel").pack(anchor="w")
        self.progress = ttk.Label(outer, style="Review.TLabel")
        self.progress.pack(anchor="w", pady=(3, 14))

        self.card = ttk.Frame(outer, padding=22, style="Card.TFrame")
        self.card.pack(fill="both", expand=True)
        self.word = ttk.Label(self.card, style="Word.TLabel")
        self.word.pack(anchor="w")
        self.meaning = ttk.Label(self.card, style="Meaning.TLabel", wraplength=720, justify="left")
        self.meaning.pack(anchor="w", pady=(7, 17))
        self.details = tk.Text(
            self.card,
            wrap="word",
            height=18,
            bg="#101713",
            fg="#dcebe3",
            insertbackground="#dcebe3",
            relief="flat",
            padx=14,
            pady=12,
            font=("Segoe UI", 10),
        )
        self.details.pack(fill="both", expand=True)
        self.details.configure(state="disabled")

        self.buttons = ttk.Frame(outer, style="Review.TFrame")
        self.buttons.pack(fill="x", pady=(16, 0))
        self.learn_button = ttk.Button(self.buttons, text="Learn this", style="Learn.TButton", command=lambda: self._decide("learned"))
        self.learn_button.pack(side="left")
        self.known_button = ttk.Button(self.buttons, text="Already know", style="Known.TButton", command=lambda: self._decide("known"))
        self.known_button.pack(side="left", padx=10)
        self.later_button = ttk.Button(self.buttons, text="Review later", style="Later.TButton", command=self._defer)
        self.later_button.pack(side="left")
        ttk.Button(self.buttons, text="Close", style="Later.TButton", command=self.root.destroy).pack(side="right")

    def _set_details(self, text: str) -> None:
        self.details.configure(state="normal")
        self.details.delete("1.0", "end")
        self.details.insert("1.0", text)
        self.details.configure(state="disabled")

    def _show_next(self) -> None:
        total = len(self.store.groups)
        reviewed = sum(self.store.decision(key) != "pending" for key in self.store.groups)
        self.progress.configure(
            text=f"{self.store.review_date:%B %d, %Y}  ·  {reviewed} reviewed  ·  {len(self.queue)} remaining  ·  {total} clicked words"
        )
        if not self.queue:
            self.word.configure(text="Review complete")
            if total:
                summary = (
                    f"Learned: {self.learned_this_run}\n"
                    f"Already known: {self.known_this_run}\n"
                    f"Deferred: {self.deferred_this_run}\n\n"
                    f"Approved words were appended to:\n{self.store.learned_path}"
                )
            else:
                summary = "No clicked vocabulary was found for today."
            self.meaning.configure(text="")
            self._set_details(summary)
            for button in (self.learn_button, self.known_button, self.later_button):
                button.configure(state="disabled")
            return

        key = self.queue[0]
        records = self.store.groups[key]
        latest = records[-1]
        self.word.configure(text=str(latest.get("word", key)))
        self.meaning.configure(text=str(latest.get("meaning", "Meaning not recorded")))
        sections = []
        if latest.get("note"):
            sections.append(f"Why / context\n{latest['note']}")
        for index, record in enumerate(records[-5:], start=1):
            example = [f"Usage {index}\n{record.get('sentence', '')}"]
            if record.get("sentence_translation"):
                example.append(str(record["sentence_translation"]))
            if record.get("caption_timestamp"):
                example.append(f"Stream time: {record['caption_timestamp']}")
            if record.get("previous_sentence"):
                example.append(f"Previous: {record['previous_sentence']}")
            if record.get("next_sentence"):
                example.append(f"Next: {record['next_sentence']}")
            sections.append("\n".join(example))
        self._set_details("\n\n".join(sections))

    def _decide(self, decision: str) -> None:
        if not self.queue:
            return
        key = self.queue.pop(0)
        try:
            self.store.decide(key, decision)
        except OSError as error:
            self.queue.insert(0, key)
            messagebox.showerror("Could not save review", str(error), parent=self.root)
            return
        if decision == "learned":
            self.learned_this_run += 1
        else:
            self.known_this_run += 1
        self._show_next()

    def _defer(self) -> None:
        if not self.queue:
            return
        self.queue.pop(0)
        self.deferred_this_run += 1
        self._show_next()


def parse_date(value: str | None) -> date | None:
    if not value:
        return None
    return date.fromisoformat(value)


def main() -> None:
    parser = argparse.ArgumentParser(description="Review today's clicked Korean vocabulary")
    parser.add_argument("--date", help="Review date in YYYY-MM-DD format; defaults to today")
    parser.add_argument("--vocabulary-dir", type=Path, default=VOCABULARY_DIR)
    args = parser.parse_args()
    try:
        selected_date = parse_date(args.date)
    except ValueError:
        raise SystemExit("--date must use YYYY-MM-DD") from None
    store = VocabularyReviewStore(args.vocabulary_dir, selected_date)
    root = tk.Tk()
    VocabularyReviewApp(root, store)
    root.mainloop()


if __name__ == "__main__":
    main()
