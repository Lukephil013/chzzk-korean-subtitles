const HOST_ID = "chzzk-local-korean-subtitles";

let host = document.getElementById(HOST_ID);
if (!host) {
  host = document.createElement("div");
  host.id = HOST_ID;
  const shadow = host.attachShadow({ mode: "open" });
  shadow.innerHTML = `
    <style>
      :host {
        all: initial;
        position: fixed;
        left: 50%;
        bottom: 11%;
        transform: translateX(-50%);
        width: min(86vw, 1100px);
        z-index: 2147483647;
        pointer-events: none;
        font-family: "Malgun Gothic", "Noto Sans KR", sans-serif;
      }
      #caption {
        display: none;
        width: fit-content;
        max-width: 100%;
        margin: 0 auto;
        padding: 10px 16px 11px;
        color: #fff;
        background: rgba(0, 0, 0, 0.76);
        border-radius: 9px;
        box-shadow: 0 2px 12px rgba(0, 0, 0, 0.45);
        font-size: clamp(22px, 2.15vw, 38px);
        font-weight: 700;
        line-height: 1.38;
        letter-spacing: -0.025em;
        text-align: center;
        text-wrap: balance;
        white-space: normal;
      }
      #status {
        display: none;
        width: fit-content;
        margin: 0 auto 8px;
        padding: 6px 10px;
        color: #e8f7f1;
        background: rgba(15, 73, 61, 0.88);
        border-radius: 999px;
        font-size: 13px;
        font-weight: 600;
      }
      #status.error { background: rgba(139, 38, 38, 0.92); }
    </style>
    <div id="status"></div>
    <div id="caption" lang="ko"></div>
  `;
  document.documentElement.appendChild(host);
}

const caption = host.shadowRoot.getElementById("caption");
const status = host.shadowRoot.getElementById("status");
let statusTimer = null;

function placeOverlay() {
  const parent = document.fullscreenElement || document.documentElement;
  if (host.parentNode !== parent) parent.appendChild(host);
}

function showStatus(text, isError = false, persistent = false) {
  clearTimeout(statusTimer);
  status.textContent = text;
  status.classList.toggle("error", isError);
  status.style.display = text ? "block" : "none";
  if (text && !persistent) {
    statusTimer = setTimeout(() => { status.style.display = "none"; }, 3500);
  }
}

function setCaption(text) {
  caption.textContent = text;
  caption.style.display = text ? "block" : "none";
}

document.addEventListener("fullscreenchange", placeOverlay);
placeOverlay();

chrome.runtime.onMessage.addListener((message) => {
  if (message.type === "SUBTITLE_CAPTION") {
    setCaption(message.text || "");
  } else if (message.type === "SUBTITLE_STATUS") {
    showStatus(message.status || "");
  } else if (message.type === "SUBTITLE_ERROR") {
    setCaption("");
    showStatus(message.error || "Subtitle error", true, true);
  } else if (message.type === "SUBTITLE_STOPPED") {
    setCaption("");
    showStatus("Local subtitles stopped");
  }
});
