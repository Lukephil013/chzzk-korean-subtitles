const SERVER_URL = "ws://127.0.0.1:8765";

let audioContext = null;
let mediaStream = null;
let workletNode = null;
let silentGain = null;
let socket = null;
let sourceTabId = null;
let stopping = false;

function notifyServiceWorker(type, extra = {}) {
  chrome.runtime.sendMessage({ target: "service-worker", type, ...extra }).catch(() => {});
}

function openSocket() {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(SERVER_URL);
    ws.binaryType = "arraybuffer";

    const timeout = setTimeout(() => {
      ws.close();
      reject(new Error("The local transcription companion did not respond."));
    }, 3500);

    ws.addEventListener("open", () => {
      clearTimeout(timeout);
      resolve(ws);
    }, { once: true });

    ws.addEventListener("error", () => {
      clearTimeout(timeout);
      reject(new Error("Start the local transcription companion, then try again."));
    }, { once: true });
  });
}

async function cleanup({ closeSocket = true } = {}) {
  stopping = true;

  if (workletNode) {
    workletNode.port.onmessage = null;
    workletNode.disconnect();
    workletNode = null;
  }
  if (silentGain) {
    silentGain.disconnect();
    silentGain = null;
  }
  if (mediaStream) {
    for (const track of mediaStream.getTracks()) track.stop();
    mediaStream = null;
  }
  if (audioContext) {
    await audioContext.close().catch(() => {});
    audioContext = null;
  }
  if (closeSocket && socket) {
    socket.close();
  }
  socket = null;
  sourceTabId = null;
  stopping = false;
}

async function startCapture(streamId, tabId) {
  await cleanup();
  sourceTabId = tabId;
  socket = await openSocket();

  socket.addEventListener("message", (event) => {
    if (typeof event.data !== "string") return;
    try {
      const message = JSON.parse(event.data);
      if (message.type === "caption") {
        notifyServiceWorker("CAPTION", { text: message.text || "" });
      }
    } catch {
      // Ignore malformed local messages.
    }
  });

  socket.addEventListener("close", async () => {
    if (stopping) return;
    await cleanup({ closeSocket: false });
    notifyServiceWorker("CAPTURE_ENDED", {
      error: "The local transcription companion disconnected.",
    });
  });

  try {
    mediaStream = await navigator.mediaDevices.getUserMedia({
      audio: {
        mandatory: {
          chromeMediaSource: "tab",
          chromeMediaSourceId: streamId,
        },
      },
      video: false,
    });

    for (const track of mediaStream.getAudioTracks()) {
      track.addEventListener("ended", () => {
        if (!stopping) notifyServiceWorker("CAPTURE_ENDED");
      }, { once: true });
    }

    audioContext = new AudioContext({ latencyHint: "interactive" });
    await audioContext.audioWorklet.addModule("audio-processor.js");

    const source = audioContext.createMediaStreamSource(mediaStream);
    workletNode = new AudioWorkletNode(audioContext, "korean-caption-pcm", {
      numberOfInputs: 1,
      numberOfOutputs: 1,
      outputChannelCount: [1],
      processorOptions: { targetSampleRate: 16000, packetSamples: 3200 },
    });

    workletNode.port.onmessage = (event) => {
      if (socket?.readyState === WebSocket.OPEN) socket.send(event.data);
    };

    // Keep the original stream audible while also feeding a silent processing branch.
    source.connect(audioContext.destination);
    source.connect(workletNode);
    silentGain = audioContext.createGain();
    silentGain.gain.value = 0;
    workletNode.connect(silentGain).connect(audioContext.destination);
    await audioContext.resume();
  } catch (error) {
    await cleanup();
    throw error;
  }
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (message?.target !== "offscreen") return false;

  if (message.type === "START_CAPTURE") {
    startCapture(message.streamId, message.tabId)
      .then(() => sendResponse({ ok: true }))
      .catch((error) => sendResponse({ ok: false, error: error?.message || String(error) }));
    return true;
  }

  if (message.type === "STOP_CAPTURE") {
    cleanup()
      .then(() => sendResponse({ ok: true }))
      .catch((error) => sendResponse({ ok: false, error: error?.message || String(error) }));
    return true;
  }

  return false;
});
