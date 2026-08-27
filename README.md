# CHZZK Korean Subtitle & Vocabulary Companion

This prototype listens only to the active CHZZK tab and displays locally generated Korean captions over the stream. It also provides a timestamped transcript dashboard at `http://127.0.0.1:8766`. Audio is sent from the Chrome extension to a companion process at `127.0.0.1`; it is not uploaded to a transcription service.

The companion includes a League-aware correction layer. Its local glossary contains current Korean champion and item names plus common League vocabulary, and it normalizes learned aliases without an internet call. An optional adaptive OpenAI mode can correct uncertain context, cache exact corrections, and add high-confidence term aliases to the local glossary.

## Project status

This is a working Windows prototype with a Manifest V3 Chrome extension, a local Python companion, a native control center, a browser transcript, automatic local transcript saving, click-to-translate vocabulary capture, and an end-of-session review tool. Local subtitle mode requires no paid API. Adaptive correction and English translation are separate, opt-in OpenAI API features.

## First-time setup

1. Double-click `setup.cmd` and wait for **Setup finished**.
2. Double-click `launch-control-center.cmd`, then choose **Start Everything**. The first launch downloads the Whisper `small` model.
3. In Chrome, open `chrome://extensions`.
4. Turn on **Developer mode**.
5. Choose **Load unpacked** and select this project's `extension` folder.
6. Pin **CHZZK Local Korean Subtitles** from Chrome's Extensions menu.

## Recommended control center

Double-click `launch-control-center.cmd`. Its **Start Everything** button:

1. Starts the local companion in the selected adaptive or local mode without opening a second CMD window.
2. Opens the saved CHZZK stream in the installed Google Chrome while the local Whisper model loads.
3. Opens the transcript dashboard when the companion is ready, then focuses CHZZK again.
4. Shows the remaining instruction: with CHZZK focused, press **Ctrl+Shift+Y**. Clicking the pinned extension and choosing **Start subtitles** remains available too.

Chrome requires tab capture to follow a real user invocation, so a CLI or Windows launcher cannot silently perform that final action. The extension's **Ctrl+Shift+Y** command satisfies Chrome's user-action requirement with one keystroke and toggles capture on or off.

The same window includes separate buttons to start or stop the companion, open CHZZK, open the transcript, open Chrome's extension setup page, refresh Riot League data, open saved vocabulary, and launch vocabulary review. **Stop + review** stops a companion started by the control center and immediately opens today's clicked-word review.

The stream URL and selected mode are remembered locally in `companion/data/launcher-settings.json`. This file contains no API key.

The control center's **Live transcript** tab shows Korean captions directly in the native app. In adaptive mode, **English in GUI** adds contextual English beneath captions of at least 16 characters. It uses the same local translation cache, 5.2-second spacing, rolling-revision collapse, and bounded caption context as the browser view. Turning the checkbox off prevents GUI translation requests; the browser dashboard remains optional.

After updating this prototype, open Chrome's extension page once and click the extension's **Reload** button so version 0.2.0 and its Ctrl+Shift+Y shortcut become active. Chrome's `chrome://extensions/shortcuts` page can be used if that key combination is already assigned.

The original `start-subtitles.cmd` and `start-agent-subtitles.cmd` launchers remain available for direct CMD use. When either direct session ends, it opens the same vocabulary review automatically.

The stream remains audible. The overlay also moves into CHZZK's fullscreen element when fullscreen is used.

Each generated line is also appended automatically to a readable timestamped `.txt` transcript and a structured `.jsonl` copy in `saved-transcripts`. Clearing the dashboard does not delete either saved session file.

If an older companion is still running from before automatic saving was added, double-click `save-current-transcript.cmd` before closing it. This recovers its current in-memory history to `saved-transcripts`.

## League-aware correction modes

### Local mode — no API cost

Use `start-subtitles.cmd`. Known League terms and learned aliases are corrected from `companion/data/league_glossary.json`. No caption text is sent to OpenAI.

The bundled glossary is seeded from Riot Data Dragon patch 16.17.1 with all 173 champions, 228 unique purchasable Summoner's Rift item names, and a curated Korean role/objective/mechanics/slang layer. The protected base catalog is `companion/data/league_catalog.json`; it is merged with learned aliases from `league_glossary.json` whenever the companion starts. Official names do not receive guessed phonetic replacements; the companion learns those only from high-confidence contextual corrections. To refresh the official catalog later, double-click `refresh-league-glossary.cmd`, then restart the companion. Refreshing preserves locally learned terms and aliases.

### Adaptive OpenAI mode

First run `set-api-key.cmd` once. Paste the API key into its hidden prompt; it saves the key in the project-local `.env` file. After that, use `start-agent-subtitles.cmd` without re-entering the key. This mode:

1. Applies the local glossary first.
2. Reuses exact corrections from the local SQLite cache.
3. During the first 30 successful API corrections, sends novel captions to bootstrap context learning.
4. After bootstrapping, sends only lower-confidence novel captions.
5. Automatically stores only high-confidence aliases that map an exact heard substring to a term in the corrected caption.

The agent uses `gpt-5.6-luna` with no reasoning effort and short structured output. It corrects Korean only—it does not translate, summarize, or invent missing speech. The full 500-plus-term catalog is never attached to a request: a local relevance pass selects at most 20 nearby learned, champion, item, and slang entries for that caption.

The dashboard displays API call/token counts, correction sources, cached correction count, and the vocabulary stored locally.

### Click-to-translate words

Hover over any Korean word in transcript history to highlight it, then click it. The dashboard opens a context translation showing the selected word's natural English meaning, the full caption translation, and a short League/grammar note.

Every successful click is also appended to the persistent `saved-vocabulary/clicked-vocabulary.txt` journal. The journal survives restarts and records the word, contextual meaning, when the caption appeared, the Korean caption and neighboring context, the full-caption translation, why the word was used that way, and whether the answer came from OpenAI or the local cache. A new session marker is added whenever the companion starts. Repeated clicks remain as separate dated lookup records.

The same lookup is also stored as structured local data in `saved-vocabulary/clicked-vocabulary.jsonl`. This contains the vocabulary/context fields shown in the journal, but never the API key or full transcript.

- Hovering never calls an API. A call occurs only after a click.
- Only the selected text, its caption, and the adjacent captions are sent—not the entire transcript.
- Exact word-and-context results are cached in `companion/data/corrections.sqlite3`; reopening the same translation uses no new API tokens.
- Cached lookups are still recorded in the vocabulary journal, but they do not spend API tokens.
- New translation requests are serialized and limited to 12 per minute.
- Correction calls are limited to 10 per minute, and all OpenAI features share a 250,000-token hard budget per companion run.
- The API key stays in the Python companion and is never included in dashboard state or browser responses.
- Requests use `store: false`, no model tools, a short output cap, and a strict JSON schema. Transcript text is explicitly treated as untrusted quoted data.

### End-of-session vocabulary review

When either subtitle launcher ends, a basic Windows review window opens automatically. It loads all words clicked on the current local date, including older entries already present in the readable text journal, and groups repeated clicks on the same word.

- **Learn this** appends the word, meaning, context note, up to five Korean/English usage examples, neighboring captions, and stream times to `saved-vocabulary/learned-vocabulary.md`.
- **Already know** records the word as known and keeps it out of the learned list and future review queues.
- **Review later** leaves the word undecided, so it appears again next time.
- Decisions persist in `saved-vocabulary/vocabulary-review-state.json` and do not use an API.

Double-click `review-vocabulary.cmd` whenever you want to reopen today's review without running subtitles.

`gpt-5.6-luna` is an API model in this prototype. The Codex desktop session cannot be handed directly to a continuously running local subtitle process, so adaptive mode needs an OpenAI API key and its API usage is billed separately. The ordinary `start-subtitles.cmd` mode does not need a key.

### Optional live English captions

Turn on the **English** switch beside the transcript controls to show a contextual English sentence beneath the Korean. The preference is remembered in that browser. English mode starts with only the newest captions and then follows new speech; it does not batch-send the entire saved transcript.

- The switch is off by default and is available only in adaptive mode with the saved API key.
- Short captions are left Korean-only. A caption must contain at least 16 Korean, Latin, or numeric characters before it is queued for English translation, preventing rolling fragments from creating requests or delaying longer sentences.
- Automatic caption translations use at most one queued request every 5.2 seconds. The queue keeps six pending captions and skips older rolling snapshots if speech arrives faster, preventing an uncontrolled backlog.
- Exact Korean captions are cached in `companion/data/corrections.sqlite3`. Repeated captions use no new API tokens, and a full-caption translation already produced by a clicked-word lookup may also be reused.
- Automatic English and clicked-word requests share the 12-per-minute translation limit and the companion's 250,000-token session budget.
- Each automatic request contains one Korean caption plus at most one caption on either side. It uses `store: false`, no tools, structured output, and a 120-token output ceiling.
- Automatic English captions are display-only. They do not add entries to `clicked-vocabulary.txt`; that journal remains limited to words you intentionally click.

The `.env` file is plain text on this computer, so do not share it, attach it, or place it in cloud storage. It is listed in `.gitignore` and excluded from the packaged ZIP. Run `set-api-key.cmd` again whenever you want to replace the saved key. Delete `.env` to remove it.

## If the launcher says a port is already in use

Only one companion can use local ports `8765` and `8766` at a time. This does not indicate an API-key problem. Keep the first working subtitle window open and do not launch a second copy. To restart after code changes, press **Ctrl+C** in the old subtitle window (or close it), then launch the desired mode once.

New launches now check the ports before loading Whisper and show a short explanation instead of the Windows `Errno 10048` traceback.

## Current prototype limits

- Captions update from a rolling ten-second audio window, so recent text can revise itself.
- Long low-variety repetitions such as `나나나나…`, short repeating loops, and long output containing a broken replacement character are discarded before correction, translation, display, or transcript saving. This prevents common Whisper hallucinations from consuming API tokens while preserving normally varied Korean sentences.
- The dashboard collapses adjacent highly similar rolling Whisper revisions into the newest line. The raw append-only session files retain every distinct generated snapshot for audit/recovery.
- Automatic context correction is probabilistic. The original Whisper text remains visible as **Heard** whenever a correction changes it.
- Expect a few seconds of delay. Performance and accuracy depend on speech clarity and game/music volume.
- League names, usernames, slang, overlapping voices, and shouting can be misheard.
- Only one active tab/client is intended for this prototype.
- Chrome 116 or newer is required.

## Tuning

The default is the CPU-friendly Whisper `small` model. For better accuracy at the cost of more delay, edit `start-subtitles.cmd` and replace `--model small` with `--model medium`.

GPU mode is intentionally not the default because `faster-whisper` requires compatible CUDA and cuDNN runtime libraries in addition to an NVIDIA driver. CPU mode works without that extra setup.

## Run checks

From the project folder:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

The test suite exercises the local correction, persistence, transcript, translation, and vocabulary-review behavior without requiring a live CHZZK stream.

## Repository safety

The checked-in `.gitignore` excludes `.env`, `.venv`, the correction database, local launcher settings, saved transcripts, and saved vocabulary. Those paths may contain credentials, personal viewing history, or generated learning data and must remain local. `set-api-key.cmd` is safe to keep in source control because it contains setup logic, not the saved key itself.

## Privacy and removal

- Audio capture binds only to `127.0.0.1:8765`; the transcript dashboard binds only to `127.0.0.1:8766`.
- Dashboard history stays in memory for the current run, while every distinct generated line is also appended to readable `.txt` and structured `.jsonl` files under `saved-transcripts`.
- The League glossary is stored in `companion/data/league_glossary.json`.
- Exact AI corrections and cumulative token statistics are stored in `companion/data/corrections.sqlite3`.
- Adaptive mode sends caption text, recent caption context, Whisper confidence, and at most 20 locally selected relevant glossary entries to the OpenAI API. Audio and the complete glossary are never sent to OpenAI by this layer.
- Click translation sends only the selected word, its caption, and at most one adjacent caption on each side. Results are cached locally.
- Optional live English sends only one caption and its two adjacent caption fragments, at a throttled rate, and caches the result locally.
- Clicked-word notes are appended locally to `saved-vocabulary/clicked-vocabulary.txt`; the API key is never written there.
- Structured clicked-word records, review decisions, and approved study entries remain under `saved-vocabulary`; all are excluded from the packaged ZIP.
- Delete `companion/data/corrections.sqlite3` to remove learned correction history and token statistics. Replace `league_glossary.json` with the original copy to reset learned terms.
- Stop captions by using the extension's **Stop subtitles** button.
- Remove the extension from `chrome://extensions` at any time.
- Delete this folder to remove the prototype and its virtual environment. Whisper's downloaded model may remain in the normal Hugging Face cache.
