const OFFSCREEN_DOCUMENT = "offscreen.html";

const DEFAULT_STATE = {
  active: false,
  tabId: null,
  status: "Stopped",
  error: null,
};

async function getState() {
  const stored = await chrome.storage.local.get("subtitleState");
  return { ...DEFAULT_STATE, ...(stored.subtitleState || {}) };
}

async function setState(patch) {
  const current = await getState();
  const next = { ...current, ...patch };
  await chrome.storage.local.set({ subtitleState: next });
  return next;
}

async function ensureOffscreenDocument() {
  const offscreenUrl = chrome.runtime.getURL(OFFSCREEN_DOCUMENT);
  const contexts = await chrome.runtime.getContexts({
    contextTypes: ["OFFSCREEN_DOCUMENT"],
    documentUrls: [offscreenUrl],
  });

  if (contexts.length === 0) {
    await chrome.offscreen.createDocument({
      url: OFFSCREEN_DOCUMENT,
      reasons: ["USER_MEDIA"],
      justification: "Capture audio from the CHZZK tab for local transcription.",
    });
  }
}

async function sendToTab(tabId, message) {
  if (!tabId) return;
  try {
    await chrome.tabs.sendMessage(tabId, message);
  } catch {
    // The content script may not be available during a navigation.
  }
}

async function startCapture() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab?.id || !tab.url?.startsWith("https://chzzk.naver.com/")) {
    throw new Error("Open a CHZZK stream in the active tab first.");
  }

  const existing = await getState();
  if (existing.active) {
    await stopCapture();
  }

  await setState({ active: false, tabId: tab.id, status: "Connecting…", error: null });
  await sendToTab(tab.id, { type: "SUBTITLE_STATUS", status: "Connecting to local transcription…" });
  await ensureOffscreenDocument();

  const streamId = await chrome.tabCapture.getMediaStreamId({ targetTabId: tab.id });
  const response = await chrome.runtime.sendMessage({
    target: "offscreen",
    type: "START_CAPTURE",
    streamId,
    tabId: tab.id,
  });

  if (!response?.ok) {
    throw new Error(response?.error || "Could not start tab audio capture.");
  }

  const state = await setState({ active: true, tabId: tab.id, status: "Listening", error: null });
  await sendToTab(tab.id, { type: "SUBTITLE_STATUS", status: "Listening for Korean speech…" });
  return state;
}

async function stopCapture() {
  const state = await getState();
  try {
    await chrome.runtime.sendMessage({ target: "offscreen", type: "STOP_CAPTURE" });
  } catch {
    // It is safe to stop even if the offscreen document is already gone.
  }
  await sendToTab(state.tabId, { type: "SUBTITLE_STOPPED" });
  return setState(DEFAULT_STATE);
}

chrome.runtime.onInstalled.addListener(() => {
  chrome.storage.local.set({ subtitleState: DEFAULT_STATE });
});

chrome.commands.onCommand.addListener(async (command) => {
  if (command !== "toggle-subtitles") return;
  try {
    const state = await getState();
    if (state.active) {
      await stopCapture();
    } else {
      await startCapture();
    }
  } catch (error) {
    const text = error?.message || String(error);
    const state = await setState({ active: false, status: "Error", error: text });
    await sendToTab(state.tabId, { type: "SUBTITLE_ERROR", error: text });
  }
});

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (message?.target !== "service-worker") return false;

  if (message.type === "START") {
    startCapture()
      .then((state) => sendResponse({ ok: true, state }))
      .catch(async (error) => {
        const text = error?.message || String(error);
        const state = await setState({ active: false, status: "Error", error: text });
        await sendToTab(state.tabId, { type: "SUBTITLE_ERROR", error: text });
        sendResponse({ ok: false, error: text, state });
      });
    return true;
  }

  if (message.type === "STOP") {
    stopCapture()
      .then((state) => sendResponse({ ok: true, state }))
      .catch((error) => sendResponse({ ok: false, error: error?.message || String(error) }));
    return true;
  }

  if (message.type === "GET_STATUS") {
    getState().then((state) => sendResponse({ ok: true, state }));
    return true;
  }

  if (message.type === "CAPTION") {
    getState().then((state) => {
      if (state.active && state.tabId) {
        sendToTab(state.tabId, { type: "SUBTITLE_CAPTION", text: message.text || "" });
      }
    });
    return false;
  }

  if (message.type === "CAPTURE_ENDED") {
    getState().then(async (state) => {
      const error = message.error || null;
      await sendToTab(state.tabId, error
        ? { type: "SUBTITLE_ERROR", error }
        : { type: "SUBTITLE_STOPPED" });
      await setState({ active: false, tabId: null, status: error ? "Error" : "Stopped", error });
    });
    return false;
  }

  return false;
});
