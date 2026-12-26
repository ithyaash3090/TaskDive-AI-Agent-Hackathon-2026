"use strict";

const diff = document.querySelector(".diff-panel");
const diffRoot = diff.dataset.frameRoot;
const splitControl = diff.querySelector("#diff-split");
const diffView = diff.querySelector("#diff-view");
const rawImage = diff.querySelector("#diff-raw");
const maskedImage = diff.querySelector("#diff-masked");
const diffDivider = diff.querySelector("#diff-divider");
const diffStatus = diff.querySelector("#diff-status");
let diffStep = Number(document.querySelector("#seek").value);
let rawLoaded = false;

function updateSplit() {
  const portion = Number(splitControl.value);
  if (portion > 0 && !rawImage.hasAttribute("src")) {
    rawImage.src = diffRoot + diffStep + "/raw";
  }
  const reveal = portion > 0 && rawLoaded;
  rawImage.hidden = !reveal;
  diffDivider.hidden = !reveal || portion === 100;
  diffView.style.setProperty("--raw-share", portion + "%");
  splitControl.setAttribute("aria-valuetext", portion + "% raw sample");
  diffStatus.textContent = portion === 0 ? "Raw image hidden." :
    reveal ? portion + "% raw sample on the left." : "Loading raw sample…";
}

function resetSplit() {
  splitControl.value = 0;
  rawLoaded = false;
  rawImage.removeAttribute("src");
  updateSplit();
}

splitControl.disabled = false;
splitControl.addEventListener("input", updateSplit);
rawImage.addEventListener("load", () => {
  if (!rawImage.hasAttribute("src")) return;
  rawLoaded = true;
  updateSplit();
});
rawImage.addEventListener("error", () => {
  if (!rawImage.hasAttribute("src")) return;
  resetSplit();
  diffStatus.textContent = "Could not load the raw sample.";
});
document.addEventListener("sandbox:step", event => {
  diffStep = event.detail.step;
  maskedImage.src = diffRoot + diffStep + "/masked";
  diff.querySelector("#diff-step").textContent = "Step " + diffStep + " · " + event.detail.name;
  resetSplit();
});
document.addEventListener("visibilitychange", () => {
  if (document.hidden) resetSplit();
});
diff.addEventListener("keydown", event => {
  if (event.key === "Escape") resetSplit();
});
updateSplit();

const impactForm = document.querySelector("#impact-form");
const currency = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
const hours = new Intl.NumberFormat("en-US", { maximumFractionDigits: 1 });

function updateImpact() {
  const fields = ["runs", "calls", "price", "manual", "review"].map(
    key => document.querySelector("#impact-" + key)
  );
  const [runs, calls, price, manual, review] = fields.map(field => field.valueAsNumber);
  const valid = fields.every(field => field.validity.valid);
  document.querySelector("#impact-cost").textContent = valid ? currency.format(runs * calls * price) : "—";
  document.querySelector("#impact-hours").textContent = valid ? hours.format(runs * (manual - review) / 60) + " h" : "—";
}

impactForm.addEventListener("input", updateImpact);
impactForm.addEventListener("submit", event => event.preventDefault());
updateImpact();
