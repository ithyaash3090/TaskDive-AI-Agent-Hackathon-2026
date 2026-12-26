"use strict";

const frame = document.getElementById("frame");
const stream = document.getElementById("toggle-stream");
const raw = document.getElementById("toggle-raw");
const state = document.getElementById("play-state");
const curtain = document.querySelector(".curtain");
let interval;

function paintPair(number) {
  frame.value = number;
  const revealed = raw.getAttribute("aria-pressed") === "true";
  curtain.hidden = revealed;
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
  raw.setAttribute("aria-pressed", String(raw.getAttribute("aria-pressed") !== "true"));
  paintPair(frame.value);
});
stream.addEventListener("click", () => setPlaying(!interval));
document.getElementById("earlier").addEventListener("click", () => selectFrame(adjacent(-1)));
document.getElementById("later").addEventListener("click", () => selectFrame(adjacent(1)));
frame.addEventListener("input", () => selectFrame(frame.value));
document.addEventListener("visibilitychange", () => {
  if (document.hidden) setPlaying(false);
});
paintPair(frame.value);
setPlaying(!matchMedia("(prefers-reduced-motion: reduce)").matches);
