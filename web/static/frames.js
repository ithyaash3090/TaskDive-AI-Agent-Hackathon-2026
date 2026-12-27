"use strict";

const frame = document.getElementById("frame");
const stream = document.getElementById("toggle-stream");
const raw = document.getElementById("toggle-raw");
const state = document.getElementById("play-state");
const curtain = document.querySelector(".curtain");
let interval;
let revealed = false;

function paintPair(number) {
  frame.value = number;
  curtain.hidden = revealed;
  raw.textContent = revealed ? "Hide raw" : "Show raw";
  document.querySelector("#pair").classList.toggle("raw-revealed", revealed);
  for (const scene of document.querySelectorAll(".document[data-index]")) {
    const hideRaw = !revealed && scene.closest(".raw-view");
    scene.hidden = Boolean(hideRaw) || scene.dataset.index !== frame.value;
  }
  document.querySelector("output").textContent = "Frame " + frame.value + " of " + frame.max;
}

function adjacent(offset) {
  const limit = Number(frame.max);
  return (Number(frame.value) - 1 + offset + limit) % limit + 1;
}

function setPlaying(playing) {
  clearInterval(interval);
  interval = playing ? setInterval(() => paintPair(adjacent(1)), 3000) : undefined;
  stream.textContent = playing ? "Pause" : "Play";
  state.textContent = playing ? "Playing" : "Paused";
  state.classList.toggle("playing", playing);
}

function selectFrame(number) {
  setPlaying(false);
  paintPair(number);
}

raw.addEventListener("click", () => {
  revealed = !revealed;
  paintPair(frame.value);
});
stream.addEventListener("click", () => setPlaying(!interval));
document.getElementById("earlier").addEventListener("click", () => selectFrame(adjacent(-1)));
document.getElementById("later").addEventListener("click", () => selectFrame(adjacent(1)));
frame.addEventListener("input", () => selectFrame(frame.value));
function concealRaw() {
  revealed = false;
  paintPair(frame.value);
}
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && revealed) {
    concealRaw();
    raw.focus();
  }
});
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) return;
  setPlaying(false);
  concealRaw();
});
window.addEventListener("pagehide", concealRaw);
paintPair(frame.value);
setPlaying(false);
