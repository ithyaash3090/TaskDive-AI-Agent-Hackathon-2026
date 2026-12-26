import { SampleQueue, messageError, modes } from "./workflow-queue.js";

const byId = id => document.getElementById(id);
const mode = byId("mode");
const message = byId("message");
const revision = byId("revision");
const checkpoint = byId("checkpoint");
const queue = new SampleQueue(render);
let displayed = null;

function validateCommand() {
  const read = mode.value === "read";
  message.readOnly = read;
  message.setAttribute("aria-label", read ? "Sample invoice" : "Masked message");
  const error = read ? "" : messageError(message.value);
  message.setAttribute("aria-invalid", String(Boolean(error)));
  byId("enqueue").disabled = queue.full || Boolean(error);
  byId("command-note").textContent = queue.full ? "Queue full. Finish or cancel a run to add another."
    : error || (read ? "Sample document · PDF viewer" : "Sample recipient · [EMAIL_1]");
}

let draft = message.value;
mode.addEventListener("change", () => {
  if (!message.readOnly) draft = message.value;
  message.value = mode.value === "read" ? "[INVOICE_ID_1]" : draft;
  byId("spotlight-launch").elements.mode.value = mode.value;
  validateCommand();
  if (!queue.runs.length) showPlan();
});
message.addEventListener("input", validateCommand);
byId("command-form").addEventListener("submit", event => {
  event.preventDefault();
  queue.enqueue(mode.value, message.value);
});

function showPlan(job) {
  const action = job?.mode ?? mode.value;
  byId("review-title").textContent = job ? "Run progress" : "Workflow preview";
  byId("run-id").textContent = job?.id ?? "";
  [...byId("steps").children].forEach((step, index) => {
    step.hidden = index >= modes[action].steps;
    const current = job?.step === index + 1;
    if (current) step.setAttribute("aria-current", "step");
    else step.removeAttribute("aria-current");
    step.querySelector(".index").textContent = job?.step > index + 1 ? "✓" : index + 1;
  });
  const verifying = job?.state === "Verifying";
  byId("final-step").textContent = verifying ? "Verify send" : "Review send";
  byId("final-risk").hidden = verifying;
  byId("draft-preview").hidden = job?.state !== "Preparing draft";
  byId("draft-preview").textContent = byId("draft-preview").hidden ? "" : job.message;
  byId("plan-note").textContent = verifying ? "Checking the simulated result…" : {
    read: "Reads the total from the sample PDF.",
    draft: "Stops at the draft. No approval needed.",
    send: "You can edit or abort the message at the final step.",
  }[action];
}

function row(job, finished) {
  const item = byId("run-item").content.firstElementChild.cloneNode(true);
  const read = job.mode === "read";
  item.classList.toggle("read", read);
  item.querySelector(".tile").classList.toggle("sheet", read);
  item.querySelector("h3").textContent = job.title;
  const detail = finished ? job.detail : job.state;
  item.querySelector("p").textContent = [job.id, detail].filter(Boolean).join(" · ");
  const stop = item.querySelector(".stop");
  stop.hidden = finished || Boolean(job.review);
  if (!stop.hidden) {
    stop.textContent = job.step ? "Stop" : "Cancel";
    stop.setAttribute("aria-label", stop.textContent + " " + job.id);
    stop.addEventListener("click", () => queue.cancel(job.id));
  }
  item.querySelector(".review-link").hidden = !job.review;
  const status = item.querySelector(".status");
  status.hidden = !finished;
  status.dataset.state = job.state;
  status.textContent = job.state;
  return item;
}

function validateEdit() {
  const error = messageError(revision.value);
  revision.setAttribute("aria-invalid", String(Boolean(error)));
  byId("edit-note").textContent = error || revision.value.length + " / 500 · Changes need fresh approval.";
  byId("resubmit").disabled = Boolean(error) || revision.value === displayed.payload;
}

function setEditing(editing) {
  byId("edit-panel").hidden = !editing;
  byId("resubmit").hidden = !editing;
  byId("approve").hidden = editing;
  byId("payload").hidden = editing;
  byId("edit").textContent = editing ? "Discard" : "Edit";
  revision.value = editing ? displayed.payload : "";
  if (editing) {
    validateEdit();
    revision.focus();
  }
}

function render(announcement) {
  const active = queue.runs[0];
  const review = active?.review ?? null;
  const hadFocus = byId("runs").contains(document.activeElement) ||
    checkpoint.contains(document.activeElement);
  byId("count").textContent = queue.runs.length;
  const status = byId("queue-state");
  status.textContent = review ? "Needs approval" : active ? "Running" : "Idle";
  status.dataset.state = status.textContent;
  byId("simulation-progress").hidden = !active;
  if (active) {
    const total = modes[active.mode].steps;
    byId("simulation-step").textContent = "Step " + active.step + " of " + total;
    byId("simulation-state").textContent = active.state;
    const meter = byId("simulation-meter");
    meter.max = total;
    meter.value = active.step - 1;
  }
  byId("empty").hidden = Boolean(active || queue.history.length);
  byId("temporary").hidden = !active;
  byId("runs").replaceChildren(...queue.runs.map(job => row(job, false)));
  byId("history").hidden = queue.history.length === 0;
  byId("results").replaceChildren(...queue.history.map(job => row(job, true)));
  byId("plan").hidden = Boolean(review);
  checkpoint.hidden = !review;
  if (!review) showPlan(active);
  else byId("draft-preview").textContent = "";
  // Enqueuing or canceling another job must preserve any in-progress edit.
  if (review !== displayed) {
    displayed = review;
    setEditing(false);
    byId("payload").textContent = review?.payload ?? "";
    byId("recipient").textContent = review?.recipient ?? "";
    byId("destination").textContent = review?.target ?? "";
    if (review) {
      byId("review-title").textContent = "Approval checkpoint";
      byId("run-id").textContent = review.id + " · v" + review.revision;
    }
  }
  if (hadFocus && document.activeElement === document.body) byId("review-title").focus();
  validateCommand();
  byId("announcement").textContent = announcement;
}

byId("edit").addEventListener("click", () => setEditing(byId("edit-panel").hidden));
revision.addEventListener("input", validateEdit);
byId("resubmit").addEventListener("click", () => queue.decide(displayed, "edit", revision.value));
byId("abort").addEventListener("click", () => queue.decide(displayed, "abort"));
byId("approve").addEventListener("click", event => {
  if (event.detail < 2 && byId("edit-panel").hidden) queue.decide(displayed, "approve");
});
byId("clear-history").addEventListener("click", () => {
  queue.clearHistory();
  mode.focus();
});

document.addEventListener("keydown", event => {
  if (event.isComposing) return;
  if (event.repeat && event.key === "Enter") event.preventDefault();
  if (event.ctrlKey && event.code === "Space" && event.target !== revision) {
    event.preventDefault();
    if (!event.repeat) byId("spotlight-launch").requestSubmit();
  }
});
checkpoint.addEventListener("keydown", event => {
  if (event.isComposing || event.repeat) return;
  if (event.key === "Escape") byId("abort").click();
  if (event.target === revision && event.key === "Enter" && event.ctrlKey) {
    event.preventDefault();
    byId("resubmit").click();
  }
});
render("");
