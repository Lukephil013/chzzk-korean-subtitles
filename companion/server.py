"""Local WebSocket companion and transcript dashboard for CHZZK captions."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import logging
import os
import socket
import threading
import uuid
from collections import Counter, deque
from dataclasses import dataclass, field
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from urllib.request import urlopen

import numpy as np
from faster_whisper import WhisperModel
from websockets.asyncio.server import ServerConnection, serve

from context_agent import AdaptiveContextAgent


SAMPLE_RATE = 16_000
STATIC_DIR = Path(__file__).with_name("static")
DATA_DIR = Path(__file__).with_name("data")
SERVICE_NAME = "chzzk-local-korean-subtitles"
PROJECT_DIR = Path(__file__).resolve().parent.parent
ENV_FILE = PROJECT_DIR / ".env"
TRANSCRIPT_DIR = PROJECT_DIR / "saved-transcripts"
VOCABULARY_DIR = PROJECT_DIR / "saved-vocabulary"


def is_caption_noise(text: str) -> bool:
    """Detect long repetitive ASR hallucinations without rejecting normal long speech."""
    text = text.strip()
    compact = "".join(character for character in text if character.isalnum())
    length = len(compact)
    if length < 36:
        return False
    if "\ufffd" in text and length >= 30:
        return True

    counts = Counter(compact)
    dominant_ratio = counts.most_common(1)[0][1] / length
    if dominant_ratio >= 0.55:
        return True
    if length >= 60 and len(counts) <= 4:
        return True
    if length >= 100 and len(counts) / length < 0.08:
        return True

    # Catch loops such as "나가나가나가…" even when no single character dominates.
    for pattern_width in range(1, min(10, length // 8) + 1):
        matches = sum(
            character == compact[index % pattern_width]
            for index, character in enumerate(compact)
        )
        if length >= pattern_width * 10 and matches / length >= 0.9:
            return True
    return False


class TranscriptStore:
    """Thread-safe state shared by the transcription and local HTTP servers."""

    def __init__(
        self,
        model_name: str,
        context_agent: AdaptiveContextAgent,
        maximum_entries: int = 500,
    ) -> None:
        self._lock = threading.Lock()
        self._entries: deque[dict[str, Any]] = deque(maxlen=maximum_entries)
        self._current = ""
        self._active = False
        self._status = "Loading model"
        self._model_name = model_name
        self._context_agent = context_agent
        self._revision = 0
        self._next_id = 1
        started_at = datetime.now().astimezone()
        self._session_path = TRANSCRIPT_DIR / f"{started_at:%Y-%m-%d-%H%M%S}-session.jsonl"
        self._session_text_path = self._session_path.with_suffix(".txt")
        self._persistence_lock = threading.Lock()
        self._vocabulary_path = VOCABULARY_DIR / "clicked-vocabulary.txt"
        self._vocabulary_data_path = VOCABULARY_DIR / "clicked-vocabulary.jsonl"
        self._vocabulary_lock = threading.Lock()
        self._start_vocabulary_session(started_at)

    def set_status(self, status: str, *, active: bool | None = None) -> None:
        with self._lock:
            self._status = status
            if active is not None:
                self._active = active
            if not self._active and status != "Listening":
                self._current = ""
            self._revision += 1

    def observe_caption(self, text: str, *, raw_text: str | None = None, source: str = "whisper") -> None:
        text = text.strip()
        raw_text = (raw_text or text).strip()
        if is_caption_noise(text):
            logging.info("Skipped repetitive caption before transcript saving (%d characters)", len(text))
            return
        entry_to_save: dict[str, Any] | None = None
        with self._lock:
            if text == self._current:
                return
            self._current = text
            if text and (not self._entries or self._entries[-1]["text"] != text):
                entry_to_save = {
                    "id": self._next_id,
                    "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
                    "text": text,
                    "raw_text": raw_text,
                    "source": source,
                }
                self._entries.append(entry_to_save)
                self._next_id += 1
            self._revision += 1
        if entry_to_save is not None:
            self._persist_entry(entry_to_save)

    def _persist_entry(self, entry: dict[str, Any]) -> None:
        """Append one caption to the session JSONL without exposing secrets."""
        try:
            with self._persistence_lock:
                self._session_path.parent.mkdir(parents=True, exist_ok=True)
                with self._session_path.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(entry, ensure_ascii=False) + "\n")
                timestamp = datetime.fromisoformat(str(entry["timestamp"]))
                with self._session_text_path.open("a", encoding="utf-8") as stream:
                    stream.write(f"[{timestamp:%I:%M:%S %p}] {entry['text']}\n")
        except OSError as error:
            logging.warning("Could not save transcript line: %s", error)

    def _start_vocabulary_session(self, started_at: datetime) -> None:
        """Create a stable, human-readable vocabulary journal and mark this run."""
        try:
            with self._vocabulary_lock:
                self._vocabulary_path.parent.mkdir(parents=True, exist_ok=True)
                is_new = not self._vocabulary_path.exists() or self._vocabulary_path.stat().st_size == 0
                with self._vocabulary_path.open("a", encoding="utf-8") as stream:
                    if is_new:
                        stream.write(
                            "CHZZK Clicked Vocabulary Journal\n"
                            "This file is updated whenever the companion starts and whenever a word translation succeeds.\n"
                        )
                    stream.write(f"\n=== Companion started {started_at:%Y-%m-%d %I:%M:%S %p %Z} ===\n")
        except OSError as error:
            logging.warning("Could not initialize clicked vocabulary journal: %s", error)

    @staticmethod
    def _journal_value(value: Any, maximum_length: int = 1200) -> str:
        """Keep one journal field readable and prevent transcript line breaks changing its layout."""
        cleaned = " ".join(str(value or "").replace("\x00", "").split())
        if len(cleaned) > maximum_length:
            return cleaned[: maximum_length - 1] + "…"
        return cleaned

    def _record_vocabulary_lookup(self, payload: dict[str, Any], result: dict[str, Any]) -> bool:
        """Append a successful word lookup without recording secrets or the full transcript."""
        looked_up_at = datetime.now().astimezone()
        selected_text = self._journal_value(result.get("selected_text") or payload.get("selected_text"), 160)
        caption_time = self._journal_value(payload.get("caption_timestamp"), 80) or "Unknown"
        source = "Local cache (no API tokens)" if result.get("source") == "cache" else "OpenAI API"
        fields = [
            f"\n[{looked_up_at:%Y-%m-%d %I:%M:%S %p %Z}]",
            f"Word: {selected_text}",
            f"Meaning here: {self._journal_value(result.get('translation'))}",
            f"Used at: {caption_time}",
            f"Used in: {self._journal_value(payload.get('sentence'))}",
            f"Full caption translation: {self._journal_value(result.get('sentence_translation'))}",
            f"Why / context: {self._journal_value(result.get('note'))}",
        ]
        previous_sentence = self._journal_value(payload.get("previous_sentence"))
        next_sentence = self._journal_value(payload.get("next_sentence"))
        if previous_sentence:
            fields.append(f"Previous caption: {previous_sentence}")
        if next_sentence:
            fields.append(f"Next caption: {next_sentence}")
        fields.extend((f"Translation source: {source}", "---"))
        record = {
            "id": uuid.uuid4().hex,
            "looked_up_at": looked_up_at.isoformat(timespec="seconds"),
            "word": selected_text,
            "meaning": self._journal_value(result.get("translation")),
            "caption_timestamp": caption_time,
            "sentence": self._journal_value(payload.get("sentence")),
            "sentence_translation": self._journal_value(result.get("sentence_translation")),
            "note": self._journal_value(result.get("note")),
            "previous_sentence": previous_sentence,
            "next_sentence": next_sentence,
            "translation_source": "cache" if result.get("source") == "cache" else "openai",
        }
        try:
            with self._vocabulary_lock:
                self._vocabulary_path.parent.mkdir(parents=True, exist_ok=True)
                with self._vocabulary_path.open("a", encoding="utf-8") as stream:
                    stream.write("\n".join(fields) + "\n")
                with self._vocabulary_data_path.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(record, ensure_ascii=False) + "\n")
            return True
        except OSError as error:
            logging.warning("Could not save clicked vocabulary entry: %s", error)
            return False

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._current = ""
            self._revision += 1

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            state = {
                "active": self._active,
                "status": self._status,
                "model": self._model_name,
                "current": self._current,
                "entries": list(self._entries),
                "revision": self._revision,
                "saving": True,
                "transcript_file": self._session_text_path.name,
                "transcript_data_file": self._session_path.name,
                "vocabulary_file": self._vocabulary_path.name,
                "vocabulary_data_file": self._vocabulary_data_path.name,
            }
        state["agent"] = self._context_agent.snapshot()
        return state

    def live_snapshot(self) -> dict[str, Any]:
        """Return caption data for the native GUI without the full glossary/stat payload."""
        with self._lock:
            state = {
                "active": self._active,
                "status": self._status,
                "current": self._current,
                "entries": list(self._entries),
                "revision": self._revision,
                "transcript_data_file": self._session_path.name,
            }
        agent = self._context_agent.snapshot()
        state["agent"] = {
            "mode": agent.get("mode", "local"),
            "translation_enabled": bool(agent.get("translation_enabled")),
        }
        return state

    def translate_selection(self, payload: dict[str, Any]) -> dict[str, Any]:
        result = self._context_agent.translate(
            str(payload.get("selected_text", "")),
            str(payload.get("sentence", "")),
            str(payload.get("previous_sentence", "")),
            str(payload.get("next_sentence", "")),
        )
        result["vocabulary_saved"] = self._record_vocabulary_lookup(payload, result)
        result["vocabulary_file"] = self._vocabulary_path.name
        return result

    def translate_caption(self, payload: dict[str, Any]) -> dict[str, str]:
        return self._context_agent.translate_caption(
            str(payload.get("sentence", "")),
            str(payload.get("previous_sentence", "")),
            str(payload.get("next_sentence", "")),
        )


class TranscriptRequestHandler(BaseHTTPRequestHandler):
    store: TranscriptStore

    def _send_bytes(self, content: bytes, content_type: str, status: HTTPStatus = HTTPStatus.OK) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; "
            "object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
        )
        self.end_headers()
        self.wfile.write(content)

    def _send_json(self, payload: dict[str, Any], status: HTTPStatus = HTTPStatus.OK) -> None:
        content = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(content, "application/json; charset=utf-8", status)

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        path = urlparse(self.path).path
        if path == "/api/transcript":
            self._send_json(self.store.snapshot())
            return
        if path == "/api/live":
            self._send_json(self.store.live_snapshot())
            return
        if path == "/api/health":
            self._send_json({"ok": True, "service": SERVICE_NAME, "version": 10})
            return

        static_files = {
            "/": ("transcript.html", "text/html; charset=utf-8"),
            "/transcript.css": ("transcript.css", "text/css; charset=utf-8"),
            "/transcript.js": ("transcript.js", "text/javascript; charset=utf-8"),
        }
        if path not in static_files:
            self._send_bytes(b"Not found", "text/plain; charset=utf-8", HTTPStatus.NOT_FOUND)
            return

        filename, content_type = static_files[path]
        try:
            content = (STATIC_DIR / filename).read_bytes()
        except OSError:
            self._send_bytes(b"Dashboard file missing", "text/plain; charset=utf-8", HTTPStatus.NOT_FOUND)
            return
        self._send_bytes(content, content_type)

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        if not self._same_origin_request():
            self._send_json({"ok": False, "error": "Cross-origin request blocked"}, HTTPStatus.FORBIDDEN)
            return
        path = urlparse(self.path).path
        if path == "/api/clear":
            self.store.clear()
            self._send_json({"ok": True})
            return
        if path == "/api/translate":
            payload = self._read_json_body()
            if payload is None:
                return
            try:
                result = self.store.translate_selection(payload)
            except ValueError as error:
                self._send_json({"ok": False, "error": str(error)}, HTTPStatus.BAD_REQUEST)
                return
            except RuntimeError as error:
                status = HTTPStatus.TOO_MANY_REQUESTS if "limit" in str(error).lower() else HTTPStatus.SERVICE_UNAVAILABLE
                self._send_json({"ok": False, "error": str(error)}, status)
                return
            self._send_json({"ok": True, **result})
            return
        if path == "/api/translate-caption":
            payload = self._read_json_body()
            if payload is None:
                return
            try:
                result = self.store.translate_caption(payload)
            except ValueError as error:
                self._send_json({"ok": False, "error": str(error)}, HTTPStatus.BAD_REQUEST)
                return
            except RuntimeError as error:
                status = HTTPStatus.TOO_MANY_REQUESTS if "limit" in str(error).lower() else HTTPStatus.SERVICE_UNAVAILABLE
                self._send_json({"ok": False, "error": str(error)}, status)
                return
            self._send_json({"ok": True, **result})
            return
        self._send_json({"ok": False, "error": "Not found"}, HTTPStatus.NOT_FOUND)

    def _same_origin_request(self) -> bool:
        origin = self.headers.get("Origin")
        if not origin:
            return True
        return origin == f"http://{self.headers.get('Host', '')}"

    def _read_json_body(self) -> dict[str, Any] | None:
        if self.headers.get_content_type() != "application/json":
            self._send_json({"ok": False, "error": "JSON body required"}, HTTPStatus.UNSUPPORTED_MEDIA_TYPE)
            return None
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0 or length > 8192:
            self._send_json({"ok": False, "error": "Request body is empty or too large"}, HTTPStatus.BAD_REQUEST)
            return None
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json({"ok": False, "error": "Invalid JSON"}, HTTPStatus.BAD_REQUEST)
            return None
        if not isinstance(payload, dict):
            self._send_json({"ok": False, "error": "JSON object required"}, HTTPStatus.BAD_REQUEST)
            return None
        return payload

    def log_message(self, format: str, *args: Any) -> None:
        return


def start_transcript_server(store: TranscriptStore, port: int) -> ThreadingHTTPServer:
    handler = type("BoundTranscriptRequestHandler", (TranscriptRequestHandler,), {"store": store})
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, name="transcript-http", daemon=True)
    thread.start()
    return server


def port_is_listening(port: int) -> bool:
    """Return whether another process already owns the requested local port."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", port))
    except OSError:
        return True
    return False


def is_existing_companion(transcript_port: int) -> bool:
    """Recognize an already-running copy through its local health endpoint."""
    try:
        with urlopen(f"http://127.0.0.1:{transcript_port}/api/health", timeout=0.5) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return False
    return bool(payload.get("ok")) and payload.get("service") == SERVICE_NAME


def check_requested_ports(websocket_port: int, transcript_port: int) -> tuple[bool, str]:
    """Provide a friendly startup result before loading the Whisper model."""
    occupied = [port for port in (websocket_port, transcript_port) if port_is_listening(port)]
    if not occupied:
        return True, ""

    dashboard_url = f"http://127.0.0.1:{transcript_port}"
    if transcript_port in occupied and is_existing_companion(transcript_port):
        return False, (
            "Local Korean subtitles are already running. "
            f"Keep the existing window open and use {dashboard_url}"
        )

    port_list = ", ".join(str(port) for port in occupied)
    return False, (
        f"Cannot start because local port {port_list} is already in use. "
        "This is usually another subtitle window. Close that window (or press Ctrl+C in it), "
        "then start subtitles once."
    )


def load_api_key_from_env_file(path: Path = ENV_FILE) -> str | None:
    """Read only OPENAI_API_KEY from the project-local .env file."""
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return None

    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        name, value = stripped.split("=", 1)
        if name.strip() != "OPENAI_API_KEY":
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        return value.strip() or None
    return None


@dataclass
class CaptionDraft:
    text: str
    average_log_probability: float


@dataclass
class AudioSession:
    websocket: ServerConnection
    model: WhisperModel
    transcript_store: TranscriptStore
    context_agent: AdaptiveContextAgent
    window_seconds: float
    interval_seconds: float
    audio: np.ndarray = field(default_factory=lambda: np.empty(0, dtype=np.float32))
    samples_since_inference: int = 0
    closed: bool = False
    last_caption: str = ""
    last_raw_caption: str = ""

    def add_pcm(self, payload: bytes) -> None:
        if len(payload) < 2:
            return
        usable = payload[: len(payload) - (len(payload) % 2)]
        samples = np.frombuffer(usable, dtype="<i2").astype(np.float32) / 32768.0
        self.audio = np.concatenate((self.audio, samples))
        max_samples = int(self.window_seconds * SAMPLE_RATE)
        if self.audio.size > max_samples:
            self.audio = self.audio[-max_samples:]
        self.samples_since_inference += samples.size

    def transcribe(self, snapshot: np.ndarray) -> CaptionDraft:
        segments, _ = self.model.transcribe(
            snapshot,
            language="ko",
            task="transcribe",
            beam_size=1,
            best_of=1,
            temperature=0.0,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 350},
            condition_on_previous_text=False,
            word_timestamps=False,
        )
        items = list(segments)
        if not items:
            return CaptionDraft("", 0.0)

        duration = snapshot.size / SAMPLE_RATE
        recent_items = [item for item in items if item.end >= max(0.0, duration - 6.0)]
        if not recent_items:
            return CaptionDraft("", 0.0)

        # Keep the overlay compact while preserving the newest complete phrases.
        newest_items = recent_items[-2:]
        text = " ".join(item.text.strip() for item in newest_items).strip()[-180:]
        probabilities = [float(item.avg_logprob) for item in newest_items if item.avg_logprob is not None]
        average_log_probability = sum(probabilities) / len(probabilities) if probabilities else -1.0
        return CaptionDraft(text, average_log_probability)

    async def send_caption(self, draft: CaptionDraft) -> None:
        if draft.text == self.last_raw_caption:
            return
        self.last_raw_caption = draft.text
        if is_caption_noise(draft.text):
            logging.info("Skipped repetitive Whisper output before correction (%d characters)", len(draft.text))
            return
        correction = await asyncio.to_thread(
            self.context_agent.correct,
            draft.text,
            draft.average_log_probability,
        )
        if is_caption_noise(correction.text):
            logging.info("Skipped repetitive corrected caption (%d characters)", len(correction.text))
            return
        if correction.text == self.last_caption:
            return
        self.last_caption = correction.text
        self.transcript_store.observe_caption(
            correction.text,
            raw_text=correction.raw_text,
            source=correction.source,
        )
        await self.websocket.send(json.dumps({"type": "caption", "text": correction.text}, ensure_ascii=False))

    async def inference_loop(self) -> None:
        minimum_audio = int(1.8 * SAMPLE_RATE)
        minimum_new_audio = int(self.interval_seconds * SAMPLE_RATE)

        while not self.closed:
            await asyncio.sleep(0.25)
            if self.audio.size < minimum_audio or self.samples_since_inference < minimum_new_audio:
                continue

            snapshot = self.audio.copy()
            self.samples_since_inference = 0
            try:
                draft = await asyncio.to_thread(self.transcribe, snapshot)
                await self.send_caption(draft)
            except Exception:
                logging.exception("Transcription failed")


def load_model(model_name: str, device: str) -> WhisperModel:
    compute_type = "int8" if device == "cpu" else "int8_float16"
    logging.info("Loading Whisper model %s on %s (%s)", model_name, device, compute_type)
    return WhisperModel(model_name, device=device, compute_type=compute_type)


async def handle_connection(
    websocket: ServerConnection,
    model: WhisperModel,
    args: argparse.Namespace,
    transcript_store: TranscriptStore,
    context_agent: AdaptiveContextAgent,
) -> None:
    logging.info("Chrome extension connected")
    transcript_store.set_status("Listening", active=True)
    session = AudioSession(websocket, model, transcript_store, context_agent, args.window, args.interval)
    inference_task = asyncio.create_task(session.inference_loop())
    try:
        await websocket.send(json.dumps({"type": "ready"}))
        async for message in websocket:
            if isinstance(message, bytes):
                session.add_pcm(message)
    except Exception:
        logging.info("Extension disconnected")
    finally:
        session.closed = True
        inference_task.cancel()
        await asyncio.gather(inference_task, return_exceptions=True)
        transcript_store.set_status("Waiting for the extension", active=False)


async def run_server(args: argparse.Namespace) -> None:
    context_agent = AdaptiveContextAgent(
        DATA_DIR,
        mode=args.agent,
        api_key=args.api_key,
        model=args.agent_model,
        bootstrap_calls=args.bootstrap_calls,
        confidence_threshold=args.agent_confidence_threshold,
        session_token_budget=args.session_api_token_budget,
    )
    transcript_store = TranscriptStore(args.model, context_agent)
    transcript_server = start_transcript_server(transcript_store, args.transcript_port)
    logging.info("Transcript dashboard: http://127.0.0.1:%d", args.transcript_port)
    if context_agent.mode == "local":
        logging.info("Context correction: local League glossary and cache")
    else:
        logging.info("Context correction: %s using %s", context_agent.mode, context_agent.model)

    try:
        model = await asyncio.to_thread(load_model, args.model, args.device)
        transcript_store.set_status("Waiting for the extension", active=False)
        logging.info("Model ready. Local subtitle companion is listening on 127.0.0.1:%d", args.port)

        async with serve(
            lambda websocket: handle_connection(websocket, model, args, transcript_store, context_agent),
            "127.0.0.1",
            args.port,
            max_size=None,
            compression=None,
        ):
            await asyncio.Future()
    finally:
        transcript_server.shutdown()
        transcript_server.server_close()
        context_agent.close()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Local Korean subtitle companion for CHZZK")
    parser.add_argument("--model", default="small", help="Whisper model name (default: small)")
    parser.add_argument("--device", choices=("cpu", "cuda"), default="cpu")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--transcript-port", type=int, default=8766)
    parser.add_argument("--window", type=float, default=10.0, help="Rolling audio window in seconds")
    parser.add_argument("--interval", type=float, default=1.8, help="Minimum seconds between updates")
    parser.add_argument("--agent", choices=("local", "adaptive", "always"), default="local")
    parser.add_argument("--agent-model", default="gpt-5.6-luna")
    parser.add_argument("--bootstrap-calls", type=int, default=30)
    parser.add_argument("--agent-confidence-threshold", type=float, default=-0.35)
    parser.add_argument("--session-api-token-budget", type=int, default=250000)
    parser.add_argument("--prompt-api-key", action="store_true")
    parser.add_argument("--require-api-key", action="store_true")
    return parser.parse_args()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(message)s", datefmt="%H:%M:%S")
    args = parse_args()
    ports_available, message = check_requested_ports(args.port, args.transcript_port)
    if not ports_available:
        logging.warning(message)
        return
    args.api_key = os.environ.get("OPENAI_API_KEY") or load_api_key_from_env_file()
    if args.agent in {"adaptive", "always"} and not args.api_key and args.prompt_api_key:
        args.api_key = getpass.getpass("OpenAI API key (hidden, used only for this run): ").strip()
    if args.agent in {"adaptive", "always"} and not args.api_key:
        if args.require_api_key:
            logging.error("No saved OpenAI API key. Run set-api-key.cmd once, then try again.")
            return
        logging.warning("No OpenAI API key supplied; using local glossary correction only.")
    try:
        asyncio.run(run_server(args))
    except KeyboardInterrupt:
        print("\nLocal subtitle companion stopped.")
    except OSError as error:
        if error.errno in {98, 10048} or getattr(error, "winerror", None) == 10048:
            logging.error(
                "A subtitle port became busy while starting. Close any other subtitle window, "
                "then run the launcher once."
            )
            return
        raise


if __name__ == "__main__":
    main()
