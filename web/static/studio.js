"use strict";

const filter = document.querySelector("#filter");
if (filter) {
  const rows = Array.from(document.querySelectorAll("[data-status]"));
  let selected = rows.find(row => row.hasAttribute("aria-current"));
  const url = new URL(location.href);

  // Swap recorded traces in place so filtering never reloads an active review.
  function selectTrace(row) {
    selected.removeAttribute("aria-current");
    selected = row;
    row.setAttribute("aria-current", "true");
    const template = document.getElementById("trace-" + row.dataset.run);
    document.getElementById("run-detail").replaceChildren(template.content.cloneNode(true));
    url.searchParams.set("run", row.dataset.run);
    url.searchParams.delete("step");
    for (const link of document.querySelectorAll("[data-view]")) {
      const target = new URL(link.href);
      target.searchParams.set("run", row.dataset.run);
      target.searchParams.set("step", row.dataset.stepCount);
      link.href = target.href;
    }
  }

  function filterQueue() {
    const visible = rows.filter(row => !filter.value || row.dataset.status === filter.value);
    if (!visible.includes(selected)) selectTrace(visible[0]);
    for (const row of rows) {
      row.hidden = !visible.includes(row);
      const link = new URL(row.href);
      if (filter.value) link.searchParams.set("filtered", "1");
      else link.searchParams.delete("filtered");
      row.href = link;
    }
    if (filter.value) url.searchParams.set("filtered", "1");
    else url.searchParams.delete("filtered");
    history.replaceState(null, "", url);
    document.querySelector(".queue .badge").textContent = visible.length;
  }

  filter.value = url.searchParams.has("filtered") ? selected.dataset.status : "";
  filterQueue();
  filter.addEventListener("change", filterQueue);
  for (const row of rows) {
    row.addEventListener("click", event => {
      if (event.ctrlKey || event.shiftKey || event.metaKey || event.altKey) return;
      event.preventDefault();
      selectTrace(row);
      url.hash = "run-detail";
      history.replaceState(null, "", url);
      document.getElementById("run-detail").focus();
    });
  }
}

const seek = document.querySelector("#seek");
if (seek) {
  const frames = document.querySelector("#frames");
  const captions = document.querySelector(".explanation");
  const rows = document.querySelectorAll("[data-step]");
  const play = document.querySelector("#play");
  const prev = document.querySelector("#prev");
  const next = document.querySelector("#next");
  const mask = document.querySelector("#mask");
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
    document.querySelector("output").textContent = step + " / " + last;
    prev.disabled = step === 1;
    next.disabled = step === last;
    if (step === last) stop();

    rows.forEach((row, index) => {
      const active = index + 1 === step;
      frames.children[index].hidden = !active;
      captions.children[index].hidden = !active;
      if (active) row.setAttribute("aria-current", "step");
      else row.removeAttribute("aria-current");
    });

    // Keep the frame addressable when switching between audit and replay.
    const url = new URL(location.href);
    url.searchParams.set("step", step);
    history.replaceState(null, "", url);
    for (const link of document.querySelectorAll("[data-view]")) {
      const target = new URL(link.href);
      target.searchParams.set("step", step);
      link.href = target.href;
    }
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

  mask.addEventListener("click", () => {
    const reveal = frames.classList.toggle("reveal");
    mask.setAttribute("aria-pressed", String(!reveal));
  });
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
    play.textContent = "Pause";
    timer = setInterval(() => display(Number(seek.value) + 1), 1800);
  });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      stop();
      resetRecovery();
    }
  });
  display(Number(seek.value));
}
