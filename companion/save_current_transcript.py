"""Recover the current in-memory dashboard transcript into a local JSONL file."""

from __future__ import annotations

import json
import urllib.request
from datetime import datetime
from pathlib import Path


PROJECT_DIR = Path(__file__).resolve().parent.parent
TRANSCRIPT_DIR = PROJECT_DIR / "saved-transcripts"


def main() -> None:
    with urllib.request.urlopen("http://127.0.0.1:8766/api/transcript", timeout=3) as response:
        state = json.loads(response.read().decode("utf-8"))
    entries = state.get("entries", [])
    if not isinstance(entries, list) or not entries:
        raise SystemExit("No running transcript entries were found.")

    TRANSCRIPT_DIR.mkdir(parents=True, exist_ok=True)
    path = TRANSCRIPT_DIR / f"{datetime.now().astimezone():%Y-%m-%d-%H%M%S}-recovered.jsonl"
    text_path = path.with_suffix(".txt")
    with path.open("x", encoding="utf-8") as stream:
        for entry in entries:
            if isinstance(entry, dict):
                stream.write(json.dumps(entry, ensure_ascii=False) + "\n")
    with text_path.open("x", encoding="utf-8") as stream:
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            try:
                timestamp = datetime.fromisoformat(str(entry.get("timestamp", "")))
                formatted_time = f"{timestamp:%I:%M:%S %p}"
            except ValueError:
                formatted_time = str(entry.get("timestamp", "unknown time"))
            stream.write(f"[{formatted_time}] {entry.get('text', '')}\n")
    print(f"Saved {len(entries)} transcript entries to {text_path}")
    print(f"Structured copy: {path}")


if __name__ == "__main__":
    main()
