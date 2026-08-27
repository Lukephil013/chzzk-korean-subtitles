from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path
from unittest.mock import patch


COMPANION_DIR = Path(__file__).resolve().parents[1] / "companion"
sys.path.insert(0, str(COMPANION_DIR))

import context_agent  # noqa: E402
import control_center  # noqa: E402
import seed_league_glossary  # noqa: E402
import server  # noqa: E402
import vocabulary_review  # noqa: E402


class FakeResponse:
    def __init__(self, payload: dict) -> None:
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self) -> bytes:
        return json.dumps(self.payload).encode("utf-8")


class DummyAgent:
    def snapshot(self) -> dict:
        return {
            "mode": "adaptive",
            "model": "gpt-5.6-luna",
            "api_enabled": True,
            "translation_enabled": True,
            "stats": {},
            "glossary": {"count": 0, "learned_count": 0, "terms": []},
        }

    def translate(self, selected_text, sentence, previous_sentence, next_sentence):
        return {
            "selected_text": selected_text,
            "translation": "Nocturne",
            "sentence_translation": "Where is Nocturne?",
            "note": "Champion name in this context.",
            "source": "cache",
        }

    def translate_caption(self, sentence, previous_sentence, next_sentence):
        return {
            "translation": "Where is Nocturne?",
            "source": "cache",
        }


class TranslationTests(unittest.TestCase):
    def test_glossary_retrieves_relevant_official_term_ahead_of_large_catalog(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            glossary_path = Path(temporary_directory) / "league_glossary.json"
            terms = [
                {
                    "canonical": f"학습어{i}",
                    "aliases": [],
                    "source": "learned",
                    "uses": 1,
                }
                for i in range(90)
            ]
            terms.append(
                {
                    "canonical": "케이틀린",
                    "aliases": [],
                    "source": "riot-ddragon",
                    "category": "champion",
                    "english_name": "Caitlyn",
                    "description": "League champion (Caitlyn)",
                    "uses": 0,
                }
            )
            glossary_path.write_text(
                json.dumps({"version": 2, "terms": terms}, ensure_ascii=False),
                encoding="utf-8",
            )
            glossary = context_agent.LeagueGlossary(glossary_path)
            selected = glossary.prompt_terms("상대 케이틀린 노플이야", limit=8)
            self.assertEqual(selected[0]["canonical"], "케이틀린")
            self.assertEqual(selected[0]["category"], "champion")

    def test_seed_merge_preserves_learned_alias_and_keeps_synonyms_context_only(self) -> None:
        existing = {
            "version": 1,
            "terms": [
                {
                    "canonical": "녹턴",
                    "aliases": ["녹토"],
                    "learned_aliases": ["녹토"],
                    "source": "learned",
                    "uses": 4,
                }
            ],
        }
        official = [
            {
                "canonical": "녹턴",
                "aliases": [],
                "source": "riot-ddragon",
                "category": "champion",
                "description": "League champion (Nocturne)",
                "english_name": "Nocturne",
                "riot_ids": ["56"],
                "patch": "99.1.1",
                "uses": 0,
            }
        ]
        curated = seed_league_glossary.curated_terms()
        merged = seed_league_glossary.merge_terms(existing, official + curated, "99.1.1")
        nocturne = next(term for term in merged["terms"] if term["canonical"] == "녹턴")
        dragon = next(term for term in merged["terms"] if term["canonical"] == "용")
        self.assertEqual(nocturne["source"], "learned")
        self.assertEqual(nocturne["aliases"], ["녹토"])
        self.assertEqual(nocturne["category"], "champion")
        self.assertIn("드래곤", dragon["related_names"])
        self.assertNotIn("드래곤", dragon["aliases"])

    def test_stale_running_glossary_cannot_overwrite_refreshed_catalog(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            glossary_path = Path(temporary_directory) / "league_glossary.json"
            glossary_path.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "terms": [
                            {"canonical": "녹턴", "aliases": [], "source": "seed", "uses": 0}
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            stale_runtime = context_agent.LeagueGlossary(glossary_path)
            glossary_path.write_text(
                json.dumps(
                    {
                        "version": 2,
                        "catalog": {"patch": "99.1.1"},
                        "terms": [
                            {
                                "canonical": "녹턴",
                                "aliases": [],
                                "source": "riot-ddragon",
                                "category": "champion",
                                "uses": 0,
                            },
                            {
                                "canonical": "케이틀린",
                                "aliases": [],
                                "source": "riot-ddragon",
                                "category": "champion",
                                "uses": 0,
                            },
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            added = stale_runtime.learn(
                [{"heard": "녹토", "canonical": "녹턴", "confidence": 0.99}],
                "녹토 어디 있어?",
                "녹턴 어디 있어?",
            )
            saved = json.loads(glossary_path.read_text(encoding="utf-8"))
            self.assertEqual(added, 1)
            self.assertEqual(saved["version"], 2)
            self.assertEqual(saved["catalog"]["patch"], "99.1.1")
            self.assertIn("케이틀린", {term["canonical"] for term in saved["terms"]})
            nocturne = next(term for term in saved["terms"] if term["canonical"] == "녹턴")
            self.assertEqual(nocturne["category"], "champion")
            self.assertIn("녹토", nocturne["aliases"])

    def test_catalog_is_merged_with_small_local_learned_glossary_on_load(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            data_dir = Path(temporary_directory)
            (data_dir / "league_catalog.json").write_text(
                json.dumps(
                    {
                        "version": 2,
                        "catalog": {"patch": "99.1.1"},
                        "terms": [
                            {
                                "canonical": "녹턴",
                                "aliases": [],
                                "source": "riot-ddragon",
                                "category": "champion",
                                "uses": 0,
                            },
                            {
                                "canonical": "케이틀린",
                                "aliases": [],
                                "source": "riot-ddragon",
                                "category": "champion",
                                "uses": 0,
                            },
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            (data_dir / "league_glossary.json").write_text(
                json.dumps(
                    {
                        "version": 1,
                        "terms": [
                            {
                                "canonical": "녹턴",
                                "aliases": ["녹토"],
                                "learned_aliases": ["녹토"],
                                "source": "learned",
                                "uses": 2,
                            }
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            glossary = context_agent.LeagueGlossary(data_dir / "league_glossary.json")
            snapshot = glossary.snapshot()
            self.assertEqual(snapshot["count"], 2)
            self.assertEqual(snapshot["catalog"]["patch"], "99.1.1")
            nocturne = next(term for term in snapshot["terms"] if term["canonical"] == "녹턴")
            self.assertEqual(nocturne["source"], "learned")
            self.assertEqual(nocturne["category"], "champion")

    def test_repetitive_long_caption_noise_is_filtered(self) -> None:
        self.assertTrue(server.is_caption_noise("나" * 170 + "�"))
        self.assertTrue(server.is_caption_noise("나가" * 70))
        self.assertFalse(server.is_caption_noise("ㅋㅋㅋㅋㅋㅋ"))
        self.assertFalse(
            server.is_caption_noise(
                "녹턴이 아래쪽 정글에 보였으니까 지금은 바론 쪽 시야를 먼저 잡고, "
                "우리 원딜이 라인을 밀 때까지 기다렸다가 상대가 들어오면 천천히 받아치면 될 것 같아."
            )
        )

    def test_session_budget_blocks_new_translation_calls(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            agent = context_agent.AdaptiveContextAgent(
                Path(temporary_directory),
                mode="adaptive",
                api_key="unit-test-api-key",
                session_token_budget=1,
            )
            agent._session_api_tokens = 1
            with patch("context_agent.urllib.request.urlopen") as urlopen_mock:
                with self.assertRaisesRegex(RuntimeError, "token budget"):
                    agent.translate("녹턴", "녹턴 어디 있어?")
            urlopen_mock.assert_not_called()
            agent.close()

    def test_legacy_correction_usage_is_not_reset_by_translation_stats(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            data_dir = Path(temporary_directory)
            connection = sqlite3.connect(data_dir / "corrections.sqlite3")
            connection.execute("CREATE TABLE stats (name TEXT PRIMARY KEY, value INTEGER NOT NULL DEFAULT 0)")
            connection.execute("INSERT INTO stats(name, value) VALUES ('api_calls', 92)")
            connection.execute("INSERT INTO stats(name, value) VALUES ('input_tokens', 71455)")
            connection.commit()
            connection.close()
            agent = context_agent.AdaptiveContextAgent(
                data_dir,
                mode="adaptive",
                api_key="unit-test-api-key",
                bootstrap_calls=30,
            )
            stats = agent.cache.stats()
            self.assertEqual(stats["correction_api_calls"], 92)
            self.assertEqual(stats["correction_input_tokens"], 71455)
            self.assertFalse(agent.should_call_api(-0.1, local_changed=False))
            agent.close()

    def test_translation_calls_once_then_uses_local_cache(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            agent = context_agent.AdaptiveContextAgent(
                Path(temporary_directory),
                mode="adaptive",
                api_key="unit-test-api-key",
            )
            response = {
                "output": [
                    {
                        "type": "message",
                        "content": [
                            {
                                "type": "output_text",
                                "text": json.dumps(
                                    {
                                        "translation": "Nocturne",
                                        "sentence_translation": "Where is Nocturne?",
                                        "note": "League champion name.",
                                    }
                                ),
                            }
                        ],
                    }
                ],
                "usage": {"input_tokens": 120, "output_tokens": 28},
            }
            captured_requests = []

            def fake_urlopen(request, timeout):
                captured_requests.append(request)
                return FakeResponse(response)

            with patch("context_agent.urllib.request.urlopen", side_effect=fake_urlopen):
                first = agent.translate("녹턴", "녹턴 어디 있어?", "무서워 죽겠네", "우측 먹었구나")
                second = agent.translate("녹턴", "녹턴 어디 있어?", "무서워 죽겠네", "우측 먹었구나")

            self.assertEqual(first["source"], "openai")
            self.assertEqual(second["source"], "cache")
            self.assertEqual(len(captured_requests), 1)
            request_body = json.loads(captured_requests[0].data.decode("utf-8"))
            self.assertFalse(request_body["store"])
            self.assertEqual(request_body["max_output_tokens"], 180)
            self.assertNotIn("sk-unit-test", captured_requests[0].data.decode("utf-8"))
            sent_context = json.loads(request_body["input"])
            self.assertEqual(
                set(sent_context),
                {"selected_korean", "caption", "previous_caption", "next_caption"},
            )
            stats = agent.cache.stats()
            self.assertEqual(stats["translation_api_calls"], 1)
            self.assertEqual(stats["translations_cached"], 1)
            self.assertEqual(stats["translation_cache_hits"], 1)
            agent.close()

    def test_caption_translation_calls_once_then_uses_local_cache(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            agent = context_agent.AdaptiveContextAgent(
                Path(temporary_directory),
                mode="adaptive",
                api_key="unit-test-api-key",
            )
            response = {
                "output": [
                    {
                        "type": "message",
                        "content": [
                            {
                                "type": "output_text",
                                "text": json.dumps({"translation": "Where is Nocturne?"}),
                            }
                        ],
                    }
                ],
                "usage": {"input_tokens": 85, "output_tokens": 12},
            }
            captured_requests = []

            def fake_urlopen(request, timeout):
                captured_requests.append(request)
                return FakeResponse(response)

            with patch("context_agent.urllib.request.urlopen", side_effect=fake_urlopen):
                first = agent.translate_caption("녹턴 어디 있어?", "무서워 죽겠네", "우측 먹었구나")
                second = agent.translate_caption("녹턴 어디 있어?", "다른 앞 문장", "다른 뒷 문장")

            self.assertEqual(first["source"], "openai")
            self.assertEqual(second["source"], "cache")
            self.assertEqual(second["translation"], "Where is Nocturne?")
            self.assertEqual(len(captured_requests), 1)
            request_body = json.loads(captured_requests[0].data.decode("utf-8"))
            self.assertFalse(request_body["store"])
            self.assertEqual(request_body["max_output_tokens"], 120)
            self.assertNotIn("sk-unit-test", captured_requests[0].data.decode("utf-8"))
            sent_context = json.loads(request_body["input"])
            self.assertEqual(set(sent_context), {"caption", "previous_caption", "next_caption"})
            stats = agent.cache.stats()
            self.assertEqual(stats["caption_translation_api_calls"], 1)
            self.assertEqual(stats["caption_translations_cached"], 1)
            self.assertEqual(stats["caption_translation_cache_hits"], 1)
            agent.close()


class PersistenceAndEndpointTests(unittest.TestCase):
    def test_control_center_settings_and_server_modes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            settings_path = Path(temporary_directory) / "launcher-settings.json"
            control_center.save_settings(
                {
                    "stream_url": "https://chzzk.naver.com/live/test-channel",
                    "mode": "local",
                    "gui_english": False,
                },
                settings_path,
            )
            loaded = control_center.load_settings(settings_path)
            self.assertEqual(loaded["stream_url"], "https://chzzk.naver.com/live/test-channel")
            self.assertEqual(loaded["mode"], "local")
            self.assertFalse(loaded["gui_english"])
            local_command = control_center.build_server_command(Path("python.exe"), "local")
            adaptive_command = control_center.build_server_command(Path("python.exe"), "adaptive")
            self.assertNotIn("--agent", local_command)
            self.assertIn("--agent", adaptive_command)
            self.assertIn("--require-api-key", adaptive_command)

    def test_control_center_collapses_rolling_revisions(self) -> None:
        entries = [
            {"id": 1, "timestamp": "2026-08-26T08:00:54-07:00", "text": "아니 진도 못 크게 아니"},
            {"id": 2, "timestamp": "2026-08-26T08:00:56-07:00", "text": "아니 진도 못 큰게 아니라 이게"},
            {"id": 3, "timestamp": "2026-08-26T08:00:59-07:00", "text": "아니 진도 뭐 큰게 아니라 이게"},
            {"id": 4, "timestamp": "2026-08-26T08:01:09-07:00", "text": "저걸 못 맞추네 아깝다"},
        ]
        collapsed = control_center.collapse_rolling_revisions(entries)
        self.assertEqual([entry["id"] for entry in collapsed], [3, 4])

    def test_vocabulary_review_imports_legacy_clicks_and_separates_known_from_learned(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            vocabulary_dir = Path(temporary_directory)
            (vocabulary_dir / "clicked-vocabulary.txt").write_text(
                """CHZZK Clicked Vocabulary Journal

[2026-08-26 08:10:14 AM Pacific Daylight Time]
Word: 운영이랑
Meaning here: macro and…
Used at: 2026-08-26T08:10:04-07:00
Used in: 어? 운영이랑?
Full caption translation: Huh? Macro and…?
Why / context: 운영 means macro play.
Translation source: OpenAI API
---

[2026-08-26 08:12:22 AM Pacific Daylight Time]
Word: 아궁룡
Meaning here: Infernal Drake
Used at: 2026-08-26T08:11:41-07:00
Used in: 아궁룡 나갔다
Full caption translation: The Infernal Drake spawned.
Why / context: Streamer shorthand for Infernal Drake.
Translation source: OpenAI API
---
""",
                encoding="utf-8",
            )
            store = vocabulary_review.VocabularyReviewStore(
                vocabulary_dir,
                date(2026, 8, 26),
            )
            self.assertEqual(len(store.groups), 2)
            store.decide(vocabulary_review.normalized_word("운영이랑"), "learned")
            store.decide(vocabulary_review.normalized_word("아궁룡"), "known")
            learned = (vocabulary_dir / "learned-vocabulary.md").read_text(encoding="utf-8")
            self.assertIn("## 운영이랑", learned)
            self.assertIn("운영 means macro play.", learned)
            self.assertIn("어? 운영이랑?", learned)
            self.assertNotIn("## 아궁룡", learned)
            reopened = vocabulary_review.VocabularyReviewStore(vocabulary_dir, date(2026, 8, 26))
            self.assertEqual(reopened.pending_keys(), [])
            state = json.loads((vocabulary_dir / "vocabulary-review-state.json").read_text(encoding="utf-8"))
            self.assertEqual(state["decisions"]["아궁룡"]["decision"], "known")

    def test_caption_is_saved_and_translation_endpoint_is_same_origin(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            original_directory = server.TRANSCRIPT_DIR
            original_vocabulary_directory = server.VOCABULARY_DIR
            server.TRANSCRIPT_DIR = Path(temporary_directory)
            server.VOCABULARY_DIR = Path(temporary_directory) / "vocabulary"
            try:
                store = server.TranscriptStore("small", DummyAgent())
                store.observe_caption("나" * 170 + "�", source="whisper")
                store.observe_caption("녹턴 어디 있어?", raw_text="녹토 어디 있어?", source="openai")
                store.observe_caption("녹턴 어디 있어?", raw_text="녹토 어디 있어?", source="openai")
                saved_files = list(Path(temporary_directory).glob("*-session.jsonl"))
                self.assertEqual(len(saved_files), 1)
                saved_lines = saved_files[0].read_text(encoding="utf-8").splitlines()
                self.assertEqual(len(saved_lines), 1)
                self.assertEqual(json.loads(saved_lines[0])["text"], "녹턴 어디 있어?")
                readable_lines = saved_files[0].with_suffix(".txt").read_text(encoding="utf-8").splitlines()
                self.assertEqual(len(readable_lines), 1)
                self.assertIn("녹턴 어디 있어?", readable_lines[0])

                http_server = server.start_transcript_server(store, 0)
                port = http_server.server_address[1]
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/live", timeout=2) as response:
                    live_state = json.loads(response.read().decode("utf-8"))
                self.assertEqual(set(live_state["agent"]), {"mode", "translation_enabled"})
                self.assertNotIn("glossary", live_state["agent"])
                payload = json.dumps(
                    {
                        "selected_text": "녹턴",
                        "sentence": "녹턴 어디 있어?",
                        "previous_sentence": "",
                        "next_sentence": "",
                        "caption_timestamp": "2026-08-24T08:23:56-07:00",
                    }
                ).encode("utf-8")
                request = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/translate",
                    data=payload,
                    headers={
                        "Content-Type": "application/json",
                        "Origin": f"http://127.0.0.1:{port}",
                    },
                    method="POST",
                )
                with urllib.request.urlopen(request, timeout=2) as response:
                    result = json.loads(response.read().decode("utf-8"))
                self.assertTrue(result["ok"])
                self.assertNotIn("api_key", result)
                self.assertTrue(result["vocabulary_saved"])
                self.assertEqual(result["vocabulary_file"], "clicked-vocabulary.txt")
                journal = (server.VOCABULARY_DIR / "clicked-vocabulary.txt").read_text(encoding="utf-8")
                self.assertIn("Word: 녹턴", journal)
                self.assertIn("Meaning here: Nocturne", journal)
                self.assertIn("Used at: 2026-08-24T08:23:56-07:00", journal)
                self.assertIn("Used in: 녹턴 어디 있어?", journal)
                self.assertIn("Why / context: Champion name in this context.", journal)
                self.assertIn("Translation source: Local cache (no API tokens)", journal)
                structured_journal = server.VOCABULARY_DIR / "clicked-vocabulary.jsonl"
                structured_records = [
                    json.loads(line)
                    for line in structured_journal.read_text(encoding="utf-8").splitlines()
                ]
                self.assertEqual(len(structured_records), 1)
                self.assertEqual(structured_records[0]["word"], "녹턴")
                self.assertEqual(structured_records[0]["sentence"], "녹턴 어디 있어?")
                self.assertNotIn("api_key", structured_records[0])

                caption_request = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/translate-caption",
                    data=json.dumps(
                        {
                            "sentence": "녹턴 어디 있어?",
                            "previous_sentence": "",
                            "next_sentence": "",
                        }
                    ).encode("utf-8"),
                    headers={
                        "Content-Type": "application/json",
                        "Origin": f"http://127.0.0.1:{port}",
                    },
                    method="POST",
                )
                with urllib.request.urlopen(caption_request, timeout=2) as response:
                    caption_result = json.loads(response.read().decode("utf-8"))
                self.assertTrue(caption_result["ok"])
                self.assertEqual(caption_result["translation"], "Where is Nocturne?")
                self.assertNotIn("api_key", caption_result)

                cross_origin = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/translate",
                    data=payload,
                    headers={"Content-Type": "application/json", "Origin": "https://example.com"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as error:
                    urllib.request.urlopen(cross_origin, timeout=2)
                self.assertEqual(error.exception.code, 403)
                http_server.shutdown()
                http_server.server_close()
            finally:
                server.TRANSCRIPT_DIR = original_directory
                server.VOCABULARY_DIR = original_vocabulary_directory


if __name__ == "__main__":
    unittest.main()
