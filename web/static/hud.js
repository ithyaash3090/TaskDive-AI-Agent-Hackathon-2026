"use strict";

// A deliberately finite simulation. No OS events, requests or persistence.
const byId = id => document.getElementById(id);
const command = byId("command");
const payload = byId("payload");
const next = byId("next");
const samples = document.querySelectorAll("[data-mode]");
const commands = {
  read: "Read invoice total",
  draft: "Draft reminder for [INVOICE_ID_1]",
  send: "Send reminder for [INVOICE_ID_1]",
};
const states = {
  read: {
    title: "Locating invoice total", step: 0, target: "attachment",
    risk: "SAFE_READ", label: "Read only", action: "Read amount",
    detail: "Vision found the amount on the invoice attachment (96% confidence).",
  },
  draft: {
    title: "Prepare draft", step: 1, target: "message",
    risk: "REVERSIBLE_UI", label: "Reversible", action: "Fill draft",
    detail: "Found $1,240.00. Insert a reminder into the highlighted message body.",
  },
  review: {
    title: "Send this email?", step: 2, target: "send",
    risk: "EXTERNAL_COMMIT", label: "Approval required", action: "Send reminder",
  },
  edit: {
    title: "Edit draft", step: 2, target: "message",
    risk: "REVERSIBLE_UI", label: "Reversible",
  },
  stopped: {title: "Interrupted", detail: "Run stopped. The sample draft was cleared. Nothing was sent."},
  done: {title: "Simulation complete"},
};

let mode;
let state;
let draft = "";

function choose(value) {
  command.value = commands[value];
  syncExamples();
}

function syncExamples() {
  byId("hint").hidden = true;
  for (const sample of samples) {
    sample.setAttribute("aria-pressed", command.value.trim() === commands[sample.dataset.mode]);
  }
}

function focusStep() {
  if (state === "ready") command.focus();
  else if (state === "edit") payload.focus();
  else next.focus();
}

function show(value, detail = "") {
  state = value;
  const view = states[state] || {title: "Spotlight"};
  const composing = state === "ready";
  const editing = state === "edit";
  const finished = state === "done" || state === "stopped";
  byId("title").textContent = view.title;
  byId("composer").hidden = !composing;
  byId("shortcut").hidden = !composing;
  byId("editor").hidden = !editing;
  byId("actions").hidden = composing || editing;
  byId("abort").hidden = finished;
  byId("edit").hidden = state !== "review";
  byId("summary").hidden = composing || editing;
  byId("summary").textContent = view.detail || detail;
  byId("risk").hidden = !view.risk;
  byId("risk").dataset.risk = view.risk || "";
  byId("risk").textContent = view.label || "";
  byId("steps").hidden = view.step === undefined;
  for (const [index, step] of Array.from(byId("steps").children).entries()) {
    step.hidden = index > Object.keys(commands).indexOf(mode);
    if (index === view.step) step.setAttribute("aria-current", "step");
    else step.removeAttribute("aria-current");
  }

  if (finished || composing) draft = "";
  if (finished) command.value = "";
  payload.value = editing ? draft : "";
  byId("validation").hidden = true;
  byId("message").textContent = draft;
  byId("draft-status").textContent = draft ? "Sample draft" : "Empty draft";
  for (const target of document.querySelectorAll(".target")) {
    target.classList.toggle("active", target.id === view.target);
  }
  next.textContent = view.action || "New run";
  if (state === "review") {
    const enter = document.createElement("kbd");
    enter.textContent = "Enter";
    next.append(enter);
  }
  focusStep();
}

function review() {
  show("review", "Mail → Send to [EMAIL_1]\n" + draft);
}

function startOver() {
  const requested = new URLSearchParams(location.search).get("mode");
  mode = Object.hasOwn(commands, requested) ? requested : "send";
  choose(mode);
  show("ready");
}

function advance() {
  switch (state) {
    case "read":
      if (mode === "read") show("done", "Invoice total: $1,240.00. No draft was created.");
      else show("draft");
      break;
    case "draft":
      draft = "Please confirm payment of $1,240.00 for [INVOICE_ID_1]. Thank you.";
      if (mode === "draft") {
        show("done", "Draft preview for [EMAIL_1] (unsent)\n" + draft);
      } else review();
      break;
    case "review":
      show("done", "Send approved in the simulation. No email was delivered.");
      break;
    case "done":
    case "stopped":
      startOver();
  }
}

byId("composer").addEventListener("submit", event => {
  event.preventDefault();
  if (state !== "ready") return;
  mode = Object.keys(commands).find(key => commands[key] === command.value.trim());
  if (mode) show("read");
  else {
    byId("hint").hidden = false;
    command.focus();
  }
});
byId("editor").addEventListener("submit", event => {
  event.preventDefault();
  if (state !== "edit") return;
  if (!payload.value.includes("[INVOICE_ID_1]")) {
    byId("validation").hidden = false;
    payload.focus();
    return;
  }
  draft = payload.value.trim();
  review();
});

for (const sample of samples) {
  sample.addEventListener("click", () => { choose(sample.dataset.mode); command.focus(); });
}
command.addEventListener("input", syncExamples);
byId("reset").addEventListener("click", startOver);
byId("abort").addEventListener("click", () => show("stopped"));
byId("edit").addEventListener("click", () => show("edit"));
byId("discard").addEventListener("click", review);
next.addEventListener("click", event => {
  // A double-click on Fill draft must never cascade into approval.
  if (state !== "review" || event.detail <= 1) advance();
});
document.addEventListener("keydown", event => {
  if (event.isComposing || event.altKey || event.metaKey) return;
  if (event.ctrlKey && event.code === "Space") {
    event.preventDefault();
    if (state === "done" || state === "stopped") startOver();
    else focusStep();
  } else if (event.key === "Escape" && !["stopped", "done"].includes(state)) {
    event.preventDefault();
    show("stopped");
  } else if (state === "review" && !event.ctrlKey && event.key.toLowerCase() === "e") {
    event.preventDefault();
    show("edit");
  } else if (["Enter", " "].includes(event.key) && state !== "edit" && event.repeat) {
    event.preventDefault();
  } else if (state === "review" && event.key === "Enter" && event.target === document.body) {
    event.preventDefault();
    advance();
  }
});

startOver();
