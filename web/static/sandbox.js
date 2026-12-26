"use strict";

const seek = document.querySelector("#seek");
const frames = document.querySelector("#frames");
const captions = document.querySelector(".explanation");
const rows = document.querySelectorAll("[data-step]");
const play = document.querySelector("#play");
const prev = document.querySelector("#prev");
const next = document.querySelector("#next");
const mask = document.querySelector("#mask");
const speed = document.querySelector("#replay-speed");
const routeLegend = document.querySelector("#grounding-route");
const arLegend = document.querySelector("#grounding-ar");
const last = Number(seek.max);
let timer;
let recoveryTimer;

function stop() {
  clearInterval(timer);
  timer = undefined;
  play.textContent = "Play";
}

function display(step) {
  resetRecovery();
  seek.value = step;
  const row = rows[step - 1];
  const name = row.querySelector(".replay-step-name").textContent;
  document.querySelector("#step-position").textContent = step + " / " + last;
  seek.setAttribute("aria-valuetext", "Step " + step + " of " + last + " · " + name);
  routeLegend.dataset.route = row.dataset.route;
  routeLegend.textContent = row.dataset.routeLabel;
  document.querySelector("#grounding-target").textContent = row.dataset.target;
  hideRaw();
  prev.disabled = step === 1;
  next.disabled = step === last;
  play.disabled = last < 2;
  seek.disabled = last < 2;
  if (step === last) stop();

  rows.forEach((row, index) => {
    const active = index + 1 === step;
    frames.children[index].hidden = !active;
    captions.children[index].hidden = !active;
    if (active) row.setAttribute("aria-current", "step");
    else row.removeAttribute("aria-current");
  });
  refreshLayerLegend();

  // Keep the frame addressable when switching between audit and replay.
  const url = new URL(location.href);
  url.searchParams.set("run", frames.dataset.run);
  url.searchParams.set("step", step);
  history.replaceState(null, "", url);
  for (const link of document.querySelectorAll("[data-view]")) {
    const target = new URL(link.href);
    if (target.searchParams.has("run")) {
      target.searchParams.set("step", step);
      link.href = target.href;
    }
  }
  document.dispatchEvent(new CustomEvent("sandbox:step", { detail: { step, name } }));
}

function resetRecovery() {
  clearTimeout(recoveryTimer);
  for (const entry of captions.querySelectorAll("[data-recovery-event]")) entry.hidden = true;
}

for (const button of captions.querySelectorAll("[data-replay-recovery]")) {
  button.addEventListener("click", () => {
    stop();
    resetRecovery();
    const events = Array.from(button.closest(".recovery-replay").querySelectorAll("[data-recovery-event]"));
    function show(index) {
      events.forEach((entry, position) => { entry.hidden = position !== index; });
      if (index + 1 < events.length) recoveryTimer = setTimeout(() => show(index + 1), 1500);
    }
    show(0);
  });
}

function jump(step) {
  stop();
  display(step);
}

function hideRaw() {
  frames.classList.remove("reveal");
  mask?.setAttribute("aria-pressed", "true");
}

mask?.addEventListener("click", () => {
  const reveal = frames.classList.toggle("reveal");
  mask.setAttribute("aria-pressed", String(!reveal));
});

function refreshLayerLegend() {
  const frame = frames.children[Number(seek.value) - 1];
  const showTarget = !frame.classList.contains("bundle-frame") ||
    Boolean(frame.querySelector(".bundle-target:not([hidden])"));
  arLegend.hidden = !showTarget || frames.hasAttribute("data-hide-ar");
  routeLegend.hidden = !showTarget ||
    (routeLegend.dataset.route === "UIA" && frames.hasAttribute("data-hide-uia")) ||
    (routeLegend.dataset.route === "Vision" && frames.hasAttribute("data-hide-vision"));
}

for (const control of document.querySelectorAll("[data-layer]")) {
  control.addEventListener("change", () => {
    frames.toggleAttribute("data-hide-" + control.dataset.layer, !control.checked);
    refreshLayerLegend();
  });
}

for (const image of frames.querySelectorAll(".bundle-frame img")) {
  const frame = image.closest(".bundle-frame");
  const target = frame.querySelector(".bundle-target");
  function placeTarget() {
    if (!target) return;
    const { naturalWidth, naturalHeight } = image;
    const [x, y, width, height] = ["x", "y", "width", "height"].map(
      key => Number(target.dataset[key])
    );
    if (x + width > naturalWidth || y + height > naturalHeight) return;
    target.style.left = x / naturalWidth * 100 + "%";
    target.style.top = y / naturalHeight * 100 + "%";
    target.style.width = width / naturalWidth * 100 + "%";
    target.style.height = height / naturalHeight * 100 + "%";
    target.hidden = false;
    refreshLayerLegend();
  }
  function hideMissingFrame() {
    image.hidden = true;
    frame.querySelector(".frame-empty").hidden = false;
  }
  image.addEventListener("load", placeTarget);
  image.addEventListener("error", hideMissingFrame);
  if (image.complete) {
    if (image.naturalWidth) placeTarget();
    else hideMissingFrame();
  }
}
for (const row of rows) {
  row.addEventListener("click", () => jump(Number(row.dataset.step)));
}
seek.addEventListener("input", () => jump(Number(seek.value)));
prev.addEventListener("click", () => jump(Number(seek.value) - 1));
next.addEventListener("click", () => jump(Number(seek.value) + 1));
play.addEventListener("click", () => {
  resetRecovery();
  if (timer) return stop();
  if (Number(seek.value) === last) display(1);
  schedulePlayback();
});
function schedulePlayback() {
  clearInterval(timer);
  play.textContent = "Pause";
  timer = setInterval(() => display(Number(seek.value) + 1), 1800 / Number(speed.value));
}
speed.addEventListener("change", () => {
  if (timer) schedulePlayback();
});
document.addEventListener("visibilitychange", () => {
  if (document.hidden) {
    stop();
    resetRecovery();
    hideRaw();
  }
});
display(Number(seek.value));
