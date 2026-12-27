"use strict";

const frameInspector = document.querySelector(".audit-frames");
const frameModes = Array.from(frameInspector.querySelectorAll("[data-frame-mode]"));
const framePanes = frameInspector.querySelectorAll(".frame-switch button");
for (const button of framePanes) {
  button.addEventListener("click", () => {
    frameInspector.dataset.pane = button.dataset.pane;
    for (const pane of framePanes) pane.setAttribute("aria-pressed", String(pane === button));
  });
}
const referenceFrame = document.querySelector("#audit-reference");
const comparisonFrame = document.querySelector("#audit-compare");
const frameContext = document.querySelector("#frame-context");
const roiLegend = document.querySelector("#roi-legend");
let frameMode = "masked";

const frames = [referenceFrame, comparisonFrame];
const modeDescriptions = {
  raw: "Compare the same frame with and without fictional values.",
  delta: "Color shows structural change within the outlined control. SSIM of 1.000 means identical structure.",
  masked: "The outline marks the target control.",
};

function updateFrameStatus() {
  const loading = frames.some(frame => !frame.complete);
  const failed = !loading && frames.some(frame => frame.naturalWidth === 0);
  frameContext.dataset.error = String(failed);
  frameContext.textContent = loading ? "Loading sample frames…"
    : failed ? "A sample frame could not load. Choose a frame view to retry."
      : modeDescriptions[frameMode];
  roiLegend.hidden = frameMode !== "delta" || loading || failed;
}

function showFrame(mode) {
  const raw = mode === "raw";
  const delta = mode === "delta";
  const control = frameModes.find(button => button.dataset.frameMode === mode);
  frameMode = mode;
  if (frameInspector.dataset.pane !== "comparison") framePanes[1].click();
  for (const button of frameModes) button.setAttribute("aria-pressed", String(button === control));
  referenceFrame.src = raw ? referenceFrame.dataset.after : referenceFrame.dataset.before;
  comparisonFrame.src = control.dataset.src ?? comparisonFrame.dataset.masked;
  document.querySelector("#reference-caption").textContent = (raw ? "After" : "Before") + " · Token-masked";
  document.querySelector("#comparison-caption").textContent = raw ? "After · Raw sample" :
    delta ? "After · ROI delta" : "After · Token-masked";
  updateFrameStatus();
}

for (const frame of frames) {
  frame.addEventListener("load", updateFrameStatus);
  frame.addEventListener("error", updateFrameStatus);
}
updateFrameStatus();
for (const button of frameModes) {
  button.disabled = false;
  button.addEventListener("click", () => showFrame(button.dataset.frameMode));
}
function hideRaw() {
  if (frameMode === "raw") showFrame("masked");
}

document.addEventListener("keydown", event => {
  if (event.key === "Escape" && frameMode === "raw") {
    hideRaw();
    frameModes[0].focus();
  }
});
document.addEventListener("visibilitychange", () => {
  if (document.hidden) hideRaw();
});
window.addEventListener("pagehide", hideRaw);
