"""Save an OpenAI API key to the project-local .env file through a hidden prompt."""

from __future__ import annotations

import getpass
from pathlib import Path


PROJECT_DIR = Path(__file__).resolve().parent.parent
ENV_FILE = PROJECT_DIR / ".env"


def valid_api_key(value: str) -> bool:
    return len(value) >= 20 and not any(character.isspace() for character in value)


def main() -> None:
    print("Save OpenAI API key for adaptive subtitles")
    print("The key is hidden while you type and is stored locally in .env.")
    key = getpass.getpass("Paste API key: ").strip()
    if not valid_api_key(key):
        print("The key was not saved: it was empty, too short, or contained whitespace.")
        raise SystemExit(1)

    temporary = ENV_FILE.with_name(".env.tmp")
    temporary.write_text(f"OPENAI_API_KEY={key}\n", encoding="utf-8")
    temporary.replace(ENV_FILE)
    print("API key saved. You can now use start-agent-subtitles.cmd.")


if __name__ == "__main__":
    main()
