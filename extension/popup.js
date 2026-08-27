const statusNode = document.getElementById("status");
const toggleButton = document.getElementById("toggle");
let currentState = { active: false };

function render(state) {
  currentState = state || { active: false };
  statusNode.textContent = currentState.error || currentState.status || "Stopped";
  statusNode.classList.toggle("error", Boolean(currentState.error));
  toggleButton.textContent = currentState.active ? "Stop subtitles" : "Start subtitles";
  toggleButton.classList.toggle("stop", Boolean(currentState.active));
  toggleButton.disabled = false;
}

async function refresh() {
  const response = await chrome.runtime.sendMessage({ target: "service-worker", type: "GET_STATUS" });
  render(response?.state);
}

toggleButton.addEventListener("click", async () => {
  toggleButton.disabled = true;
  statusNode.classList.remove("error");
  statusNode.textContent = currentState.active ? "Stopping…" : "Connecting…";

  const response = await chrome.runtime.sendMessage({
    target: "service-worker",
    type: currentState.active ? "STOP" : "START",
  });

  if (response?.state) {
    render(response.state);
  } else {
    render({ active: false, status: "Error", error: response?.error || "Something went wrong." });
  }
});

refresh().catch((error) => render({ active: false, status: "Error", error: error.message }));
