"use strict";

const frameInspector = document.querySelector(".audit-frames");
const frameModes = Array.from(frameInspector.querySelectorAll("[data-frame-mode]"));
const referenceFrame = document.querySelector("#audit-reference");
const comparisonFrame = document.querySelector("#audit-compare");
const frameContext = document.querySelector("#frame-context");
const roiLegend = document.querySelector("#roi-legend");
let frameMode = "masked";

function showFrame(mode) {
  const raw = mode === "raw";
  const delta = mode === "delta";
  const control = frameModes.find(button => button.dataset.frameMode === mode);
  frameMode = mode;
  for (const button of frameModes) button.setAttribute("aria-pressed", String(button === control));
  referenceFrame.src = raw ? referenceFrame.dataset.after : referenceFrame.dataset.before;
  comparisonFrame.src = control.dataset.src ?? comparisonFrame.dataset.masked;
  document.querySelector("#reference-caption").textContent = (raw ? "After" : "Before") + " · Token-masked";
  document.querySelector("#comparison-caption").textContent = raw ? "After · Raw sample" :
    delta ? "After · ROI delta" : "After · Token-masked";
  frameContext.textContent = raw ? "Compare the same frame with and without fictional values." :
    delta ? "Color shows structural change within the outlined control. SSIM of 1.000 means identical structure." :
    "The outline marks the target control.";
  roiLegend.hidden = !delta;
}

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
