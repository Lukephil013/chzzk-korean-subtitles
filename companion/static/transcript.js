const statusNode = document.getElementById("status");
const statusDot = document.getElementById("status-dot");
const modelNode = document.getElementById("model");
const currentNode = document.getElementById("current");
const currentEnglishNode = document.getElementById("current-english");
const agentModeNode = document.getElementById("agent-mode");
const termCountNode = document.getElementById("term-count");
const learnedCountNode = document.getElementById("learned-count");
const cacheCountNode = document.getElementById("cache-count");
const translationCacheCountNode = document.getElementById("translation-cache-count");
const apiCallCountNode = document.getElementById("api-call-count");
const tokenCountNode = document.getElementById("token-count");
const glossaryNode = document.getElementById("glossary");
const entriesNode = document.getElementById("entries");
const emptyNode = document.getElementById("empty");
const copyButton = document.getElementById("copy");
const clearButton = document.getElementById("clear");
const englishToggleNode = document.getElementById("english-toggle");
const saveStatusNode = document.getElementById("save-status");
const toastNode = document.getElementById("toast");
const translationDialog = document.getElementById("translation-dialog");
const translationCloseButton = document.getElementById("translation-close");
const translationWordNode = document.getElementById("translation-word");
const translationLoadingNode = document.getElementById("translation-loading");
const translationResultNode = document.getElementById("translation-result");
const translationMeaningNode = document.getElementById("translation-meaning");
const translationSentenceNode = document.getElementById("translation-sentence");
const translationNoteNode = document.getElementById("translation-note");
const translationSourceNode = document.getElementById("translation-source");
const translationErrorNode = document.getElementById("translation-error");

let latestState = { entries: [], revision: -1 };
let lastRenderedRevision = -1;
let toastTimer = null;
let activeWordButton = null;
const captionTranslationStates = new Map();
const captionTranslationQueue = [];
let captionTranslationActive = false;
let captionTranslationTimer = null;
let lastCaptionTranslationRequest = 0;
const CAPTION_TRANSLATION_INTERVAL_MS = 5200;
const CAPTION_TRANSLATION_SETTLE_MS = 3500;
const MAX_CAPTION_TRANSLATION_QUEUE = 6;
const MIN_CAPTION_TRANSLATION_CHARACTERS = 16;

try {
  englishToggleNode.checked = window.localStorage.getItem("chzzk-english-enabled") === "true";
} catch {
  englishToggleNode.checked = false;
}

function showToast(text) {
  clearTimeout(toastTimer);
  toastNode.textContent = text;
  toastNode.classList.add("show");
  toastTimer = setTimeout(() => toastNode.classList.remove("show"), 1800);
}

function formatTime(timestamp) {
  return new Date(timestamp).toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

function cleanToken(token) {
  return token.replace(/^[\p{P}\p{S}]+|[\p{P}\p{S}]+$/gu, "");
}

function englishDisplayEnabled() {
  return englishToggleNode.checked && !englishToggleNode.disabled;
}

function captionKey(entry) {
  return String(entry.id);
}

function normalizedCaption(text) {
  return String(text || "").toLocaleLowerCase().replace(/[^0-9a-z가-힣]+/gu, "");
}

function shouldTranslateCaption(text) {
  return normalizedCaption(text).length >= MIN_CAPTION_TRANSLATION_CHARACTERS;
}

function captionLcsLength(left, right) {
  let previous = new Uint16Array(right.length + 1);
  for (let leftIndex = 0; leftIndex < left.length; leftIndex += 1) {
    const current = new Uint16Array(right.length + 1);
    for (let rightIndex = 0; rightIndex < right.length; rightIndex += 1) {
      current[rightIndex + 1] = left[leftIndex] === right[rightIndex]
        ? previous[rightIndex] + 1
        : Math.max(previous[rightIndex + 1], current[rightIndex]);
    }
    previous = current;
  }
  return previous[right.length];
}

function isRollingRevision(previousEntry, nextEntry) {
  if (!previousEntry || !nextEntry) return false;
  const elapsed = Math.abs(new Date(nextEntry.timestamp) - new Date(previousEntry.timestamp));
  if (!Number.isFinite(elapsed) || elapsed > 9000) return false;
  const previous = normalizedCaption(previousEntry.text);
  const next = normalizedCaption(nextEntry.text);
  if (previous.length < 6 || next.length < 6 || previous.slice(0, 2) !== next.slice(0, 2)) return false;
  if (previous.includes(next) || next.includes(previous)) return true;
  const shared = captionLcsLength(previous, next);
  return shared / Math.min(previous.length, next.length) >= 0.68
    && shared / Math.max(previous.length, next.length) >= 0.55;
}

function collapseRollingRevisions(entries) {
  const collapsed = [];
  entries.forEach((entry) => {
    if (collapsed.length && isRollingRevision(collapsed.at(-1), entry)) {
      collapsed[collapsed.length - 1] = entry;
    } else {
      collapsed.push(entry);
    }
  });
  return collapsed;
}

function setEnglishText(node, state) {
  node.classList.remove("pending", "skipped", "error");
  if (!state || state.status === "short") {
    node.textContent = "";
    node.hidden = true;
    return;
  }
  if (state?.status === "ready") {
    node.textContent = state.translation;
    return;
  }
  if (state?.status === "skipped") {
    node.textContent = "English skipped while catching up to limit API use.";
    node.classList.add("skipped");
    return;
  }
  if (state?.status === "error") {
    node.textContent = state.error || "English translation unavailable.";
    node.classList.add("error");
    return;
  }
  node.textContent = state?.status === "loading" ? "Translating…" : "Queued for translation…";
  node.classList.add("pending");
}

function refreshEnglishNodes(entryId) {
  const key = String(entryId);
  const state = captionTranslationStates.get(key);
  document.querySelectorAll(`[data-translation-for="${key}"]`).forEach((node) => {
    node.hidden = !englishDisplayEnabled();
    setEnglishText(node, state);
  });
  updateCurrentEnglish();
}

function updateCurrentEnglish() {
  const latestEntry = latestState.entries?.at(-1);
  if (!englishDisplayEnabled() || !latestEntry || latestEntry.text !== latestState.current) {
    currentEnglishNode.hidden = true;
    currentEnglishNode.textContent = "";
    return;
  }
  const state = captionTranslationStates.get(captionKey(latestEntry));
  currentEnglishNode.hidden = false;
  setEnglishText(currentEnglishNode, state);
}

function queueCaptionTranslation(entry, entryIndex) {
  if (!englishDisplayEnabled()) return;
  const key = captionKey(entry);
  if (!shouldTranslateCaption(entry.text)) {
    captionTranslationStates.set(key, { status: "short" });
    refreshEnglishNodes(key);
    return;
  }
  const existing = captionTranslationStates.get(key);
  if (["ready", "queued", "loading"].includes(existing?.status)) return;

  const entries = latestState.entries || [];
  const job = {
    key,
    sentence: entry.text,
    previous_sentence: entries[entryIndex - 1]?.text || "",
    next_sentence: entries[entryIndex + 1]?.text || "",
    timestamp: entry.timestamp,
    queuedAt: Date.now(),
  };
  for (let index = captionTranslationQueue.length - 1; index >= 0; index -= 1) {
    const queued = captionTranslationQueue[index];
    if (!isRollingRevision(
      { text: queued.sentence, timestamp: queued.timestamp },
      { text: job.sentence, timestamp: job.timestamp },
    )) break;
    captionTranslationQueue.splice(index, 1);
    if (captionTranslationStates.get(queued.key)?.status === "queued") {
      captionTranslationStates.set(queued.key, { status: "skipped" });
      refreshEnglishNodes(queued.key);
    }
  }
  if (captionTranslationQueue.length >= MAX_CAPTION_TRANSLATION_QUEUE) {
    const skipped = captionTranslationQueue.shift();
    if (skipped && captionTranslationStates.get(skipped.key)?.status === "queued") {
      captionTranslationStates.set(skipped.key, { status: "skipped" });
      refreshEnglishNodes(skipped.key);
    }
  }
  captionTranslationStates.set(key, { status: "queued" });
  captionTranslationQueue.push(job);
  refreshEnglishNodes(key);
  processCaptionTranslationQueue();
}

function queueRecentCaptionTranslations(limit = 3) {
  const entries = latestState.entries || [];
  entries.slice(-limit).forEach((entry) => queueCaptionTranslation(entry, entries.indexOf(entry)));
}

function processCaptionTranslationQueue() {
  clearTimeout(captionTranslationTimer);
  if (!englishDisplayEnabled() || captionTranslationActive || captionTranslationQueue.length === 0) return;
  const nextJob = captionTranslationQueue[0];
  const rateWait = CAPTION_TRANSLATION_INTERVAL_MS - (Date.now() - lastCaptionTranslationRequest);
  const settleWait = CAPTION_TRANSLATION_SETTLE_MS - (Date.now() - nextJob.queuedAt);
  const wait = Math.max(0, rateWait, settleWait);
  if (wait > 0) {
    captionTranslationTimer = setTimeout(processCaptionTranslationQueue, wait);
    return;
  }

  const job = captionTranslationQueue.shift();
  captionTranslationActive = true;
  captionTranslationStates.set(job.key, { status: "loading" });
  refreshEnglishNodes(job.key);
  fetch("/api/translate-caption", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      sentence: job.sentence,
      previous_sentence: job.previous_sentence,
      next_sentence: job.next_sentence,
    }),
  })
    .then(async (response) => {
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || "English translation unavailable");
      captionTranslationStates.set(job.key, {
        status: "ready",
        translation: result.translation,
        source: result.source,
      });
    })
    .catch((error) => {
      captionTranslationStates.set(job.key, { status: "error", error: error.message });
    })
    .finally(() => {
      lastCaptionTranslationRequest = Date.now();
      captionTranslationActive = false;
      refreshEnglishNodes(job.key);
      captionTranslationTimer = setTimeout(processCaptionTranslationQueue, CAPTION_TRANSLATION_INTERVAL_MS);
    });
}

function makeInteractiveCaption(entry, entryIndex) {
  const paragraph = document.createElement("p");
  paragraph.lang = "ko";
  paragraph.className = "caption-text";
  const parts = entry.text.match(/\s+|[^\s]+/gu) || [];
  parts.forEach((part) => {
    if (/^\s+$/u.test(part)) {
      paragraph.appendChild(document.createTextNode(part));
      return;
    }
    const selectedText = cleanToken(part);
    if (!selectedText) {
      paragraph.appendChild(document.createTextNode(part));
      return;
    }
    const word = document.createElement("button");
    word.type = "button";
    word.className = "transcript-word";
    word.textContent = part;
    word.title = `Translate ${selectedText}`;
    word.addEventListener("click", () => translateWord(selectedText, entry, entryIndex, word));
    paragraph.appendChild(word);
  });
  return paragraph;
}

async function translateWord(selectedText, entry, entryIndex, button) {
  activeWordButton?.classList.remove("active");
  activeWordButton = button;
  activeWordButton.classList.add("active");
  translationWordNode.textContent = selectedText;
  translationLoadingNode.hidden = false;
  translationResultNode.hidden = true;
  translationErrorNode.hidden = true;
  translationDialog.showModal();

  const entries = latestState.entries || [];
  const payload = {
    selected_text: selectedText,
    sentence: entry.text,
    previous_sentence: entries[entryIndex - 1]?.text || "",
    next_sentence: entries[entryIndex + 1]?.text || "",
    caption_timestamp: entry.timestamp,
  };
  try {
    const response = await fetch("/api/translate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "Translation unavailable");
    translationMeaningNode.textContent = result.translation;
    translationSentenceNode.textContent = result.sentence_translation;
    translationNoteNode.textContent = result.note;
    if (result.vocabulary_saved) {
      translationSourceNode.textContent = result.source === "cache"
        ? `Loaded from local cache · saved to ${result.vocabulary_file} · no API tokens used`
        : `Translated by OpenAI · cached and saved to ${result.vocabulary_file}`;
    } else {
      translationSourceNode.textContent = "Translation succeeded, but the vocabulary journal could not be updated.";
    }
    translationLoadingNode.hidden = true;
    translationResultNode.hidden = false;
  } catch (error) {
    translationLoadingNode.hidden = true;
    translationErrorNode.textContent = error.message;
    translationErrorNode.hidden = false;
  }
}

function render(state) {
  state = { ...state, entries: collapseRollingRevisions(state.entries || []) };
  const previousEntryIds = new Set((latestState.entries || []).map((entry) => captionKey(entry)));
  latestState = state;
  statusNode.textContent = state.status;
  statusDot.classList.toggle("active", Boolean(state.active));
  modelNode.textContent = `Whisper ${state.model}`;
  currentNode.textContent = state.current || (state.active ? "Listening for Korean speech…" : "Start subtitles from the extension.");

  const agent = state.agent || { mode: "local", stats: {}, glossary: { count: 0, learned_count: 0, terms: [] } };
  const stats = agent.stats || {};
  const glossary = agent.glossary || { count: 0, learned_count: 0, terms: [] };
  agentModeNode.textContent = agent.api_enabled ? `Adaptive · ${agent.model}` : "Local glossary only";
  englishToggleNode.disabled = !agent.translation_enabled;
  englishToggleNode.closest("label").title = agent.translation_enabled
    ? "Show contextual English beneath new Korean captions"
    : "English translations require start-agent-subtitles.cmd and an API key";
  termCountNode.textContent = glossary.count || 0;
  learnedCountNode.textContent = glossary.learned_count || 0;
  cacheCountNode.textContent = stats.corrections_cached || 0;
  translationCacheCountNode.textContent = (stats.translations_cached || 0) + (stats.caption_translations_cached || 0);
  apiCallCountNode.textContent = stats.api_calls || 0;
  tokenCountNode.textContent = ((stats.input_tokens || 0) + (stats.output_tokens || 0)).toLocaleString();
  saveStatusNode.textContent = state.transcript_file
    ? `Auto-saving captions to ${state.transcript_file} · clicked words to ${state.vocabulary_file || "clicked-vocabulary.txt"}`
    : "New captions and clicked vocabulary are saved locally.";

  updateCurrentEnglish();
  if (state.revision === lastRenderedRevision) return;
  lastRenderedRevision = state.revision;
  const nearBottom = window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 120;

  entriesNode.replaceChildren(...state.entries.map((entry) => {
    const item = document.createElement("li");
    item.className = "entry";

    const time = document.createElement("time");
    time.dateTime = entry.timestamp;
    time.textContent = formatTime(entry.timestamp);

    const body = document.createElement("div");
    body.className = "entry-body";
    const text = makeInteractiveCaption(entry, state.entries.indexOf(entry));
    body.appendChild(text);

    const english = document.createElement("p");
    english.className = "caption-english";
    english.lang = "en";
    english.dataset.translationFor = captionKey(entry);
    english.hidden = !englishDisplayEnabled();
    setEnglishText(english, captionTranslationStates.get(captionKey(entry)));
    body.appendChild(english);

    const sourceLabels = { openai: "OpenAI corrected", cache: "Local cache", local: "Local glossary", whisper: "Whisper" };
    const metadata = document.createElement("div");
    metadata.className = "entry-meta";
    const source = document.createElement("span");
    source.className = `source ${entry.source || "whisper"}`;
    source.textContent = sourceLabels[entry.source] || "Whisper";
    metadata.appendChild(source);
    if (entry.raw_text && entry.raw_text !== entry.text) {
      const raw = document.createElement("span");
      raw.className = "raw";
      raw.textContent = `Heard: ${entry.raw_text}`;
      metadata.appendChild(raw);
    }
    body.appendChild(metadata);
    item.append(time, body);
    return item;
  }));

  glossaryNode.replaceChildren(...glossary.terms.map((item) => {
    const term = document.createElement("span");
    term.className = `term ${item.source === "learned" ? "learned" : ""}`;
    const aliases = item.aliases?.length ? ` ← ${item.aliases.join(", ")}` : "";
    term.textContent = `${item.canonical}${aliases}`;
    return term;
  }));

  emptyNode.hidden = state.entries.length > 0;
  copyButton.disabled = state.entries.length === 0;
  clearButton.disabled = state.entries.length === 0 && !state.current;
  if (englishDisplayEnabled()) {
    const newEntries = state.entries.filter((entry) => !previousEntryIds.has(captionKey(entry)));
    if (newEntries.length) {
      newEntries.slice(-2).forEach((entry) => queueCaptionTranslation(entry, state.entries.indexOf(entry)));
    }
  }
  updateCurrentEnglish();
  if (nearBottom) window.scrollTo({ top: document.documentElement.scrollHeight, behavior: "smooth" });
}

async function refresh() {
  try {
    const response = await fetch("/api/transcript", { cache: "no-store" });
    if (!response.ok) throw new Error("Transcript server unavailable");
    render(await response.json());
  } catch {
    statusNode.textContent = "Dashboard disconnected";
    statusDot.classList.remove("active");
  }
}

copyButton.addEventListener("click", async () => {
  const text = latestState.entries
    .map((entry) => `[${formatTime(entry.timestamp)}] ${entry.text}`)
    .join("\n");
  await navigator.clipboard.writeText(text);
  showToast("Transcript copied");
});

clearButton.addEventListener("click", async () => {
  if (!window.confirm("Clear the dashboard? The automatically saved transcript file will remain.")) return;
  await fetch("/api/clear", { method: "POST" });
  await refresh();
  showToast("Transcript cleared");
});

englishToggleNode.addEventListener("change", () => {
  try {
    window.localStorage.setItem("chzzk-english-enabled", String(englishToggleNode.checked));
  } catch {
    // The switch still works for this tab when browser storage is unavailable.
  }
  if (!englishToggleNode.checked) {
    clearTimeout(captionTranslationTimer);
    while (captionTranslationQueue.length) {
      const removed = captionTranslationQueue.shift();
      if (removed && captionTranslationStates.get(removed.key)?.status === "queued") {
        captionTranslationStates.delete(removed.key);
      }
    }
    document.querySelectorAll(".caption-english").forEach((node) => { node.hidden = true; });
    currentEnglishNode.hidden = true;
    showToast("English translations off");
    return;
  }
  if (englishToggleNode.disabled) return;
  document.querySelectorAll(".caption-english").forEach((node) => {
    node.hidden = false;
    setEnglishText(node, captionTranslationStates.get(node.dataset.translationFor));
  });
  queueRecentCaptionTranslations();
  updateCurrentEnglish();
  showToast("English translations on");
});

translationCloseButton.addEventListener("click", () => translationDialog.close());
translationDialog.addEventListener("close", () => {
  activeWordButton?.classList.remove("active");
  activeWordButton = null;
});

refresh();
setInterval(refresh, 700);
