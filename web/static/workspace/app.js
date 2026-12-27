const $ = (selector) => document.querySelector(selector);
const dialog = $("dialog"), prompt = $("#command"), editor = $("#editor");
const storageKey = "taskdive.saved.v1";
const types = {
  task: ["New task", "What should TaskDive do?", "Open File Explorer"],
  note: ["Quick note", "Note text", "Pick up the parcel after work"],
  calc: ["Calculate", "Expression", "24 × 34"],
  windows: ["Arrange windows"]
};
let tasks = [], saved = [], spotlight = {}, view = "recent", limit = 10;
let kind, editing, selected, toastTimer, requestNumber = 0;
// Commands can contain private messages. Keep recall local to this page.
const commands = [];
let historyDepth = 0, draft = "";

function resetRecall() {
  historyDepth = 0;
  draft = "";
}

function recall(event) {
  if (kind !== "task" || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey ||
      prompt.selectionStart !== prompt.selectionEnd || prompt.value.includes("\n")) return;
  const depth = historyDepth + (event.key === "ArrowUp" ? 1 : -1);
  if (!commands.length || depth < 0) return;
  event.preventDefault();
  if (depth > commands.length) return;
  if (!historyDepth) draft = prompt.value;
  prompt.value = depth ? commands.at(-depth) : draft;
  historyDepth = depth;
  prompt.setSelectionRange(prompt.value.length, prompt.value.length);
}

function node(tag, text, className) {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  if (className) el.className = className;
  return el;
}
function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const use = document.createElementNS(svg.namespaceURI, "use");
  use.setAttribute("href", "#" + name);
  svg.setAttribute("aria-hidden", "true");
  svg.append(use);
  return svg;
}
function button(label, action, name = "secondary") {
  const el = node("button", label, name);
  el.onclick = action;
  return el;
}
function message(selector, text = "") {
  $(selector).textContent = text;
  $(selector).hidden = !text;
}
function toast(text) {
  clearTimeout(toastTimer);
  message(".toast", text);
  toastTimer = setTimeout(() => message(".toast"), 3900);
}
function readSaved() {
  try {
    const data = JSON.parse(localStorage.getItem(storageKey) || "[]");
    saved = data.filter(item => typeof item?.name === "string" && item.id);
  } catch {
    saved = [];
  }
}
function persist(items) {
  try {
    localStorage.setItem(storageKey, JSON.stringify(items));
  } catch {
    message("#error", "This browser could not save your changes. Check local storage.");
    return false;
  }
  saved = items;
  return true;
}
function taskType(name) {
  if (/\b(snap|move|restore|left|right|maximize|minimize|arrange)\b/i.test(name)) return "windows";
  if (/note ?pad|text editor/i.test(name)) return "note";
  if (/calc|\d\s*[*/+×÷-]\s*\d/i.test(name)) return "calc";
  return "task";
}
function status(task) {
  const state = task.status.toUpperCase();
  if (state === "COMPLETED") return ["Completed", "completed"];
  if (state === "FAILED") return ["Failed", "failed"];
  if (["INTERRUPTED", "CANCELLED", "CANCELED"].includes(state)) return ["Stopped", "stopped"];
  if (state === "AWAITING_APPROVAL") return ["Needs approval", "running"];
  return [state.charAt(0) + state.slice(1).toLowerCase().replaceAll("_", " "), "running"];
}
function badge(task) {
  const [label, tone] = status(task);
  const el = node("span", label, "badge " + tone);
  el.prepend(icon(task.status === "AWAITING_APPROVAL" ? "clock" : tone));
  return el;
}
function stamp(created) {
  const date = new Date(created), today = new Date(), yesterday = new Date();
  yesterday.setDate(today.getDate() - 1);
  let day = date.toLocaleDateString(undefined, {
    month: "short", day: "numeric", year: date.getFullYear() === today.getFullYear() ? undefined : "numeric"
  });
  if (date.toDateString() === today.toDateString()) day = "Today";
  if (date.toDateString() === yesterday.toDateString()) day = "Yesterday";
  const time = node("time", day + " · " + date.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" }));
  time.dateTime = created;
  return time;
}
const inspector = $("#run-inspector");
const wide = matchMedia("(min-width: 861px)");

function syncInspector() {
  for (const item of $("#list").children) {
    if (!inspector.hidden && item.dataset.taskId === selected?.id) item.setAttribute("aria-current", "true");
    else item.removeAttribute("aria-current");
  }
}

function closeInspector(restoreFocus = false) {
  if (inspector.hidden) return;
  const source = [...$("#list").children].find(item => item.dataset.taskId === selected?.id);
  inspector.hidden = true;
  $("#run-details").replaceChildren();
  selected = null;
  syncInspector();
  if (restoreFocus) (source || $("#recent")).focus();
}

function row(task) {
  const isSaved = view === "saved";
  const el = button("", () => isSaved ? compose("task", task) : inspect(task), "row");
  el.dataset.taskId = task.id;
  const type = taskType(task.name);
  const app = node("span", "", "app-icon " + type);
  app.append(icon(type));
  const title = node("span", "", "title");
  title.append(node("span", task.name), stamp(task.created));
  el.append(app, title);
  if (!isSaved) el.append(badge(task));
  el.append(icon("next"));
  return el;
}
function render() {
  const isSaved = view === "saved", query = $("#query").value.trim().toLowerCase();
  const filter = $("#status").value;
  message("#count", saved.length || "");
  $(".filter").hidden = isSaved;
  $(".filter").classList.toggle("active", !!filter);
  $(".filter").title = filter ? $("#status").selectedOptions[0].text : "Filter by status";
  const matches = (isSaved ? saved : tasks).filter(task =>
    task.name.toLowerCase().includes(query) && (!filter || status(task)[1] === filter));
  const focused = $("#list").contains(document.activeElement) ? document.activeElement.dataset.taskId : null;
  const visible = matches.slice(0, limit);
  $("#list").replaceChildren(...visible.map(row));
  if (!inspector.hidden && !visible.some(task => task.id === selected?.id)) {
    closeInspector(inspector.contains(document.activeElement));
  } else {
    syncInspector();
  }
  if (focused) ([...$("#list").children].find(item => item.dataset.taskId === focused) || $("#query")).focus({ preventScroll: true });
  $("#more").hidden = matches.length <= limit;
  $(".empty").hidden = matches.length > 0;
  if (matches.length) return;
  const filtered = query || filter;
  $(".empty h2").textContent = filtered ? "No matching tasks" : isSaved ? "No saved tasks" : "No tasks yet";
  $(".empty p").textContent = filtered ? "Try another search or clear the filters." : isSaved
    ? "Save a task on this device to use it again." : "Choose a workflow or start with your own task.";
  $(".empty button").hidden = !filtered;
  $(".empty button").textContent = "Clear filters";
  $(".empty button").onclick = () => switchView(view);
}
function switchView(next) {
  closeInspector();
  view = next;
  for (const el of document.querySelectorAll(".views button")) el.setAttribute("aria-pressed", el.id === view);
  $("#query").value = $("#status").value = "";
  limit = 10;
  render();
}

async function refresh() {
  const current = ++requestNumber;
  try {
    const response = await fetch("/api/workflows", { signal: AbortSignal.timeout(4500) });
    if (!response.ok) throw new Error();
    const data = await response.json();
    if (current !== requestNumber) return;
    const changed = JSON.stringify(data.tasks) !== JSON.stringify(tasks);
    tasks = data.tasks;
    spotlight = data.spotlight;
    message("#notice");
    if (changed || !$("#list").children.length && $(".empty").hidden) render();
    if (changed && selected && (dialog.open || !inspector.hidden)) {
      const currentTask = tasks.find(item => item.id === selected.id);
      if (currentTask && JSON.stringify(currentTask) !== JSON.stringify(selected)) inspect(currentTask, false);
    }
  } catch {
    if (current !== requestNumber) return;
    spotlight = {};
    message("#notice", "Can’t update tasks. Reconnecting to TaskDive…");
  }
  $("#spotlight").classList.toggle("online", !!spotlight.connected);
  $(".keys").hidden = !spotlight.shortcut;
  $("#connection").textContent = spotlight.connected ? "Open TaskDive" : "TaskDive offline";
  $("#handoff-status").hidden = !!spotlight.connected;
  $("#spotlight").title = spotlight.connected ? "Open TaskDive" : "How to connect TaskDive";
}

function show(title, type, form = false) {
  message("#error");
  $("#dialog-title").textContent = title;
  $("dialog .app-icon").className = "app-icon " + type;
  $("dialog .app-icon").replaceChildren(icon(type));
  editor.hidden = !form;
  $("#details").hidden = form;
  $("#details").replaceChildren();
  if (!dialog.open) dialog.showModal();
}
function compose(type = "task", task = null) {
  closeInspector();
  kind = type;
  editing = task;
  const [title, label, example] = types[type];
  editor.reset();
  $("#save-info").open = false;
  $("#remove").hidden = !editing;
  $("#save").textContent = editing ? "Save changes" : "Save task";
  const windows = type === "windows";
  $("#arrange").hidden = !windows;
  $("#prompt").hidden = prompt.hidden = prompt.disabled = windows;
  $("#prompt").textContent = label || "";
  prompt.placeholder = example || "";
  prompt.value = task?.name || "";
  $("#hint").textContent = windows ? "Choose an app that’s already open. Review the command in TaskDive."
    : "Review the command in TaskDive and press Enter to start.";
  show(task ? "Saved task" : title, type, true);
  (windows ? $("#application") : prompt).focus();
}
function command() {
  const text = prompt.value.trim();
  let value = text;
  if (kind !== "windows" && !text) throw new Error("Enter a task first.");
  if (/[\r\n\t]/.test(text)) throw new Error("Use a single line of text for TaskDive.");
  if (kind === "note") {
    if (text.length > 512 || text.includes('"')) throw new Error("Use up to 512 characters without double quotes.");
    value = 'Open Notepad and type "' + text + '"';
  } else if (kind === "calc") {
    const expression = text.replace(/[×x]/gi, "*").replaceAll("÷", "/").replace(/\s*([+*/-])\s*/g, "$1");
    if (!/^\d{1,12}(?:\.\d{1,10})?(?:[+*/-]\d{1,12}(?:\.\d{1,10})?){1,5}$/.test(expression))
      throw new Error("Enter a simple calculation such as 24 × 34.");
    if (/\/0+(?:\.0+)?(?=[+*/-]|$)/.test(expression)) throw new Error("Can’t divide by zero.");
    value = "Open Calculator and calculate " + expression;
  } else if (kind === "windows") {
    const app = $("#application").value, mode = $("#position").value;
    value = ["left", "right"].includes(mode) ? "Move " + app + " to the " + mode
      : (mode === "restore" ? "Restore " : "Maximize ") + app;
  }
  if (value.length > (spotlight.limit || 800)) throw new Error("Shorten the task to fit in TaskDive.");
  return value;
}

async function present(value = "") {
  const trigger = value ? $("#editor .primary") : $("#spotlight");
  if (trigger.disabled) return;
  trigger.disabled = true;
  try {
    const response = await fetch("/api/spotlight", {
      method: "POST", headers: { "Content-Type": "application/json", "X-TaskDive": "workflows" },
      body: JSON.stringify({ command: value }), signal: AbortSignal.timeout(4800)
    });
    if (response.status === 503) {
      if (!value) {
        closeInspector();
        show("Connect TaskDive", "task");
        $("#details").append(node("p", "Open TaskDive from the Windows tray. On a new PC, run the Windows setup script in the project folder first."),
          button("Reconnect", () => present()));
        return;
      }
      throw new Error("TaskDive is offline. Start it on this PC, then try again or save your task for later.");
    }
    if (!response.ok) {
      const { detail } = await response.json();
      throw new Error(typeof detail === "string" ? detail : "Check the task and try again.");
    }
    dialog.close();
    if (value) {
      if (commands.at(-1) !== value) {
        commands.push(value);
        if (commands.length > 50) commands.shift();
      }
      switchView("recent");
      toast("Review the task in TaskDive and press Enter to start.");
    }
  } catch (error) {
    const text = error.name === "Error" ? error.message : "Can’t reach TaskDive. Check the local app and try again.";
    if (dialog.open) message("#error", text);
    else toast(text);
  } finally {
    trigger.disabled = false;
    refresh();
  }
}
function duration(ms) {
  return node("span", ms < 1000 ? ms + " ms" : (ms / 1000).toFixed(2) + " s", "caption");
}
async function inspect(task, focus = true) {
  selected = task;
  const inline = wide.matches && !dialog.open;
  const panel = inline ? $("#run-details") : $("#details");
  if (inline) {
    inspector.hidden = false;
    panel.replaceChildren();
    syncInspector();
    if (focus) $("#run-title").focus({ preventScroll: true });
  } else {
    show("Task details", taskType(task.name));
  }
  const meta = node("div", "", "metadata");
  meta.append(stamp(task.created), badge(task));
  const name = node("p", task.name);
  panel.append(meta, name);
  if (task.live) {
    panel.append(button("Open TaskDive", () => present()));
    return;
  }
  const info = node("div");
  panel.append(info);
  try {
    const response = await fetch("/api/workflows/" + encodeURIComponent(task.id));
    if (!response.ok) throw new Error();
    const detail = await response.json();
    if (detail.steps.length) {
      const steps = node("ol");
      for (const step of detail.steps) {
        const item = node("li");
        item.append(node("span", step.name));
        if (step.ms) item.append(duration(step.ms));
        steps.append(item);
      }
      info.append(steps);
    }
    if (detail.elapsed_ms) {
      const total = node("div", "Duration", "duration");
      total.append(duration(detail.elapsed_ms));
      info.append(total);
    }
  } catch {
    info.append(node("p", "Couldn’t load task details."), button("Retry", () => inspect(task)));
  }
}

$("#close-inspector").onclick = () => closeInspector(true);
wide.addEventListener("change", () => {
  if (!wide.matches) closeInspector(inspector.contains(document.activeElement));
});
inspector.addEventListener("keydown", event => {
  if (event.key === "Escape") closeInspector(true);
});
$("#new").onclick = () => compose();
$("#spotlight").onclick = () => present();
$("#dismiss").onclick = () => dialog.close();
dialog.addEventListener("close", () => {
  prompt.value = "";
  resetRecall();
  $("#details").replaceChildren();
  editing = selected = null;
});
for (const el of document.querySelectorAll(".tile")) el.onclick = () => compose(el.dataset.kind);
for (const el of document.querySelectorAll(".views button")) el.onclick = () => switchView(el.id);
for (const id of ["#query", "#status"]) $(id).oninput = () => { limit = 10; render(); };
$("#more").onclick = () => { limit += 10; render(); };
$("#save").onclick = () => {
  try {
    const item = { name: command(), id: editing?.id || crypto.randomUUID(), created: new Date().toISOString() };
    if (!persist([item, ...saved.filter(task => task.id !== item.id)])) return;
    dialog.close();
    switchView("saved");
    toast("Task saved on this device.");
  } catch (error) {
    message("#error", error.message);
  }
};
$("#remove").onclick = () => {
  if (!persist(saved.filter(item => item.id !== editing.id))) return;
  dialog.close();
  render();
  toast("Saved task removed.");
};
editor.onsubmit = (event) => {
  event.preventDefault();
  message("#error");
  try { present(command()); }
  catch (error) { message("#error", error.message); }
};
prompt.oninput = resetRecall;
prompt.onkeydown = (event) => {
  if (event.isComposing) return;
  if (event.key === "ArrowUp" || event.key === "ArrowDown") {
    recall(event);
  } else if (event.key === "Enter") {
    event.preventDefault();
    editor.requestSubmit();
  }
};
document.addEventListener("keydown", (event) => {
  if (event.ctrlKey && event.code === "Space" && !dialog.open && !event.repeat) {
    event.preventDefault();
    present();
  }
});
window.addEventListener("storage", event => {
  if (event.key === storageKey || event.key === null) { readSaved(); render(); }
});
document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
readSaved();
refresh();
setInterval(() => { if (!document.hidden) refresh(); }, 2500);
