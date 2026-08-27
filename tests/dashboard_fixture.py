from __future__ import annotations

import signal
import sys
import tempfile
import threading
from pathlib import Path


COMPANION_DIR = Path(__file__).resolve().parents[1] / "companion"
sys.path.insert(0, str(COMPANION_DIR))

import server  # noqa: E402


class FixtureAgent:
    def snapshot(self):
        return {
            "mode": "adaptive",
            "model": "gpt-5.6-luna",
            "api_enabled": True,
            "translation_enabled": True,
            "stats": {"translations_cached": 1, "api_calls": 1, "input_tokens": 120, "output_tokens": 28},
            "glossary": {"count": 1, "learned_count": 1, "terms": []},
        }

    def translate(self, selected_text, sentence, previous_sentence, next_sentence):
        return {
            "selected_text": selected_text,
            "translation": "Nocturne",
            "sentence_translation": "Where is Nocturne? I'm scared to death.",
            "note": "녹턴 is the League champion Nocturne; the sentence uses casual spoken Korean.",
            "source": "cache",
        }

    def translate_caption(self, sentence, previous_sentence, next_sentence):
        return {
            "translation": "Where is Nocturne? I'm scared to death.",
            "source": "cache",
        }


def main() -> None:
    with tempfile.TemporaryDirectory() as temporary_directory:
        server.TRANSCRIPT_DIR = Path(temporary_directory) / "transcripts"
        server.VOCABULARY_DIR = Path(temporary_directory) / "vocabulary"
        store = server.TranscriptStore("small", FixtureAgent())
        store.set_status("Fixture ready", active=True)
        store.observe_caption(
            "녹턴 어디 있어? 무서워 죽겠네",
            raw_text="녹토 어디 있어? 무서워 죽겠네",
            source="openai",
        )
        http_server = server.start_transcript_server(store, 18766)
        stopped = threading.Event()
        signal.signal(signal.SIGINT, lambda *_: stopped.set())
        signal.signal(signal.SIGTERM, lambda *_: stopped.set())
        stopped.wait()
        http_server.shutdown()
        http_server.server_close()


if __name__ == "__main__":
    main()
