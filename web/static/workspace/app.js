import { still } from "./effects.js";

const $ = (selector) => document.querySelector(selector);
const dialog = $("dialog"), prompt = $("#command"), editor = $("#editor");
const split = matchMedia("(min-width: 900px)");
const inspector = $("#inspector"), panel = $("#panel");
const storageKey = "taskdive.saved.v1";
const staticHosted = !["127.0.0.1", "localhost", ""].includes(location.hostname);
const demoTasks = [
  {
    id: "demo-bodmas",
    run: "demo-bodmas",
    name: "Open Calculator and calculate 24*34*(65-55)+43",
    status: "COMPLETED",
    created: new Date(Date.now() - 180000).toISOString(),
    demoSteps: [
      { name: "Parse BODMAS expression (24*34*(65-55)+43)", ms: 2 },
      { name: "Open Calculator and switch to Scientific mode", ms: 410 },
      { name: "Enter expression and verify display: 8,203", ms: 620 }
    ]
  },
  {
    id: "demo-note-wa",
    run: "demo-note-wa",
    name: "type any context in notepad and save it and send it to Alex Smith through whatsapp",
    status: "COMPLETED",
    created: new Date(Date.now() - 420000).toISOString(),
    demoSteps: [
      { name: "Create unique note in Documents/TaskDive", ms: 190 },
      { name: "Insert text in Notepad editor and save via File menu", ms: 460 },
      { name: "Attach verified saved file in WhatsApp chat", ms: 940 }
    ]
  },
  {
    id: "demo-shortcut",
    run: "demo-shortcut",
    name: "Open Notepad and press Ctrl+S",
    status: "COMPLETED",
    created: new Date(Date.now() - 900000).toISOString(),
    demoSteps: [
      { name: "Focus Notepad window cleanly", ms: 85 },
      { name: "Dispatch verified hotkey CTRL+S", ms: 32 }
    ]
  }
];
const types = {
  task: ["New task", "What should TaskDive do?", "Describe a task or choose an example"],
  note: ["Quick note", "Note text", "Pick up the parcel after work"],
  calc: ["Calculate", "Expression", "24 × 34"],
  apps: ["Open Apps"],
  whatsapp: ["WhatsApp", "Message", "Write your message"],
  email: ["Send Email", "Email body", "Write your email"],
  media: ["Play Media", "Song or video", "Search YouTube by title or artist"]
};
let tasks = [], saved = [], spotlight = {}, view = "recent", limit = 10;
let kind, editing, toastTimer, requestNumber = 0;
let visibleRuns = [], selected, detailRequest, inspectionTarget;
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
  if (/whatsapp/i.test(name)) return "whatsapp";
  if (/gmail/i.test(name)) return "email";
  if (/youtube/i.test(name)) return "media";
  if (/\b(snap|move|restore|left|right|maximize|minimize|arrange)\b/i.test(name)) return "windows";
  if (/note ?pad|text editor/i.test(name)) return "note";
  if (/calc|(?:\d|\))\s*(?:[*/+×÷-]|x\s*[\d(])/i.test(name)) return "calc";
  return "task";
}
function status(task) {
  const state = task.status.toUpperCase();
  if (state === "COMPLETED") return ["Completed", "completed"];
  if (state === "FAILED") return ["Failed", "failed"];
  if (["UPCOMING", "MISSED", "DELIVERED", "PRESENTED", "EXPIRED", "DISPATCHED", "REPLACED", "SAVED"].includes(state))
    return [state[0] + state.slice(1).toLowerCase(), state.toLowerCase()];
  if (["CANCELLED", "CANCELED"].includes(state)) return ["Cancelled", "cancelled"];
  if (state === "INTERRUPTED") return ["Stopped", "stopped"];
  if (state === "AWAITING_APPROVAL") return ["Needs approval", "running"];
  return [state.charAt(0) + state.slice(1).toLowerCase().replaceAll("_", " "), "running"];
}
function badge(task, className = "badge") {
  const [label, tone] = status(task);
  const el = node("span", label, className + " " + tone);
  const icons = {saved: "bookmark", upcoming: "calendar", missed: "clock", expired: "clock",
    cancelled: "stopped", replaced: "cycle", dispatched: "clock", presented: "trace", delivered: "completed"};
  el.prepend(icon(task.status === "AWAITING_APPROVAL" ? "clock" : icons[tone] || tone));
  return el;
}
function dayLabel(date) {
  const today = new Date(), yesterday = new Date();
  yesterday.setDate(today.getDate() - 1);
  if (date.toDateString() === today.toDateString()) return "Today";
  if (date.toDateString() === yesterday.toDateString()) return "Yesterday";
  return date.toLocaleDateString(undefined, {
    month: "short", day: "numeric", year: date.getFullYear() === today.getFullYear() ? undefined : "numeric"
  });
}
function stamp(created, compact = false) {
  const date = new Date(created);
  const clock = date.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit", second: "2-digit" });
  const time = node("time", compact ? clock : dayLabel(date) + " · " + clock);
  time.dateTime = created;
  time.title = date.toLocaleString();
  return time;
}
function row(task) {
  const isSaved = view === "saved";
  const el = button("", () => isSaved ? compose("task", task) : inspect(task), "row");
  el.dataset.taskId = task.id;
  const type = isSaved ? "bookmark" : task.repeat ? "cycle" : task.scheduled ? "calendar" : taskType(task.name);
  const app = node("span", "", "app-icon " + type);
  app.append(icon(type));
  const title = node("span", "", "title");
  const sub = node("small", typeLabel(task) + " · ");
  sub.append(stamp(displayDate(task), !isSaved));
  title.append(node("span", task.name), sub);
  if (task.repeat || task.next) {
    const text = task.queue && view !== "recent" ? task.repeat : timing(task);
    if (text) title.append(node("small", text));
  }
  el.append(app, title);
  el.append(badge(task));
  el.append(icon("next"));
  return el;
}
const labels = {recent: "Recent", now: "Do Now", scheduled: "Scheduled", recurring: "Recurring", saved: "Saved"};
function typeLabel(item) {
  if (!item.scheduled) return item.kind;
  return (item.repeat ? "Recurring " : "Scheduled ") + item.kind.toLowerCase();
}
function timing(item) {
  return [item.repeat, item.next && "Next " + new Date(item.next).toLocaleString(),
    item.end && "Through " + item.end].filter(Boolean).join(" · ");
}
function tabItems(tab) {
  if (tab === "saved") return saved.map(item => ({...item, status: "SAVED", kind: "Saved"}));
  if (tab === "recent") return tasks;
  const items = tasks.filter(item => item.category === tab || (tab === "scheduled" && item.scheduled));
  if (tab === "now") return items;
  // Put the next scheduled item first, then show past occurrences newest first.
  return items.sort((a, b) => a.queue && b.queue ? Date.parse(a.scheduled) - Date.parse(b.scheduled)
    : Number(!!b.queue) - Number(!!a.queue));
}
function displayDate(item) {
  return view !== "recent" && item.queue ? item.scheduled : item.created;
}
function localDay(stamp) {
  const date = new Date(stamp);
  return new Date(date - date.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
}
function filteredItems() {
  const query = $("#query").value.trim().toLowerCase(), filter = $("#status").value;
  const start = $("#from").value, end = $("#to").value;
  return tabItems(view).filter(item => {
    const day = start || end ? localDay(displayDate(item)) : "";
    return (!query || [item.name, typeLabel(item), item.repeat].join(" ").toLowerCase().includes(query))
      && (!filter || status(item)[1] === filter) && (!start || day >= start) && (!end || day <= end);
  });
}
function render() {
  const isSaved = view === "saved", filter = $("#status").value;
  for (const tab of Object.keys(labels)) $("#" + tab + " span").textContent = tabItems(tab).length;
  $(".filter").hidden = isSaved;
  $(".filter").classList.toggle("active", !!filter);
  $(".filter").title = filter ? $("#status").selectedOptions[0].text : "Filter by status";
  $("#filter-name").textContent = $("#status").selectedOptions[0].text;
  const matches = filteredItems();
  const filtered = $("#query").value.trim() || filter || $("#from").value || $("#to").value;
  $(".results").hidden = !filtered || !matches.length;
  $("#result-count").textContent = matches.length + (matches.length === 1 ? " match" : " matches");
  // Incoming tasks can reorder the list during keyboard navigation.
  const focused = document.activeElement?.dataset.taskId;
  const items = matches.slice(0, limit);
  visibleRuns = isSaved ? [] : items;
  const list = document.createDocumentFragment();
  let day;
  const rows = items.map(task => {
    const label = dayLabel(new Date(displayDate(task)));
    if (!isSaved && day !== label) {
      day = label;
      list.append(node("h3", day, "day"));
    }
    const entry = row(task);
    list.append(entry);
    return entry;
  });
  $("#list").replaceChildren(list);
  syncInspection();
  if (focused) {
    const restore = rows.find(el => el.dataset.taskId === focused);
    (restore || $("#query")).focus({ preventScroll: true });
  }
  $("#more").hidden = matches.length <= limit;
  $(".empty").hidden = matches.length > 0;
  if (matches.length) return;
  const empty = {saved: "No saved tasks", recent: "No tasks yet", now: "No immediate tasks yet",
    scheduled: "No scheduled tasks", recurring: "No recurring tasks"};
  $(".empty h2").textContent = filtered ? "No matching tasks" : empty[view];
  $(".empty use").setAttribute("href", $("#" + view + " use").getAttribute("href"));
  $(".empty p").textContent = filtered ? "Try another search or clear the filters." : isSaved
    ? "Save a task on this device to use it again." : view === "recurring"
    ? "Choose Repeat in New task to schedule a draft." : view === "scheduled"
    ? "Use Schedule for Later in Spotlight or choose Repeat in New task."
    : "Choose a workflow or start with your own task.";
  $(".empty button").textContent = filtered ? "Clear filters" : "New task";
  $(".empty button").onclick = filtered ? resetFilters : () => compose();
}
function resetFilters() {
  switchView(view);
  $("#query").focus({ preventScroll: true });
}
function switchView(next) {
  view = next;
  for (const el of document.querySelectorAll(".views button")) el.setAttribute("aria-pressed", el.id === view);
  $("#query").value = $("#status").value = $("#from").value = $("#to").value = "";
  limit = 10;
  render();
}

async function refresh() {
  const current = ++requestNumber;
  if (staticHosted) {
    tasks = demoTasks;
    spotlight = { connected: false, shortcut: false, limit: 800 };
    message("#notice");
    render();
    $("#spotlight").classList.add("online");
    $(".keys").hidden = true;
    $("#connection").textContent = "Web Preview";
    $("#spotlight").title = "Hosted GitHub Pages preview — run locally on Windows for live control";
    return;
  }
  try {
    const response = await fetch("/api/workflows", { headers: {"X-TaskDive": "workflows"}, signal: AbortSignal.timeout(4500) });
    if (!response.ok) throw new Error();
    const data = await response.json();
    if (current !== requestNumber) return;
    const changed = JSON.stringify(data.tasks) !== JSON.stringify(tasks);
    tasks = data.tasks;
    spotlight = data.spotlight;
    message("#notice");
    if (changed || !$("#list").children.length && $(".empty").hidden) render();
  } catch {
    if (current !== requestNumber) return;
    spotlight = {};
    message("#notice", "Can’t update tasks. Reconnecting to TaskDive…");
  }
  $("#spotlight").classList.toggle("online", !!spotlight.connected);
  $(".keys").hidden = !spotlight.shortcut;
  $("#connection").textContent = spotlight.connected ? "Open TaskDive" : "TaskDive offline";
  $("#spotlight").title = spotlight.connected ? "Open TaskDive" : "How to connect TaskDive";
}

function show(title, type, form = false) {
  if (inspectionTarget === panel && !dialog.open) clearInspection();
  message("#error");
  $("#dialog-title").textContent = title;
  $("dialog .app-icon").className = "app-icon " + type;
  $("dialog .app-icon").replaceChildren(icon(type));
  editor.hidden = !form;
  panel.hidden = form;
  panel.replaceChildren();
  if (!dialog.open) dialog.showModal();
  dialog.scrollTop = 0;
}
function compose(type = "task", task = null) {
  kind = type;
  editing = task;
  const [title, label, example] = types[type];
  editor.reset();
  const next = new Date(Date.now() + 3600000);
  const local = new Date(next - next.getTimezoneOffset() * 60000).toISOString();
  $("#start").value = local.slice(0, 10);
  $("#at").value = local.slice(11, 16);
  updateTiming();
  $("#save-info").open = false;
  $("#remove").hidden = !editing;
  $("#save").textContent = editing ? "Save changes" : "Save task";
  for (const group of editor.querySelectorAll(".widget-fields")) {
    group.hidden = group.disabled = group.id !== type + "-fields";
  }
  $("#recipient-label").textContent = "Contact name";
  $("#shortcut-tools").open = false;
  $("#prompt").hidden = prompt.hidden = prompt.disabled = type === "apps";
  prompt.rows = type === "media" ? 1 : 3;
  if (type === "apps") loadApps();
  $("#prompt").textContent = label || "";
  prompt.placeholder = example || "";
  prompt.value = task?.name || "";
  $("#hint").textContent = type === "whatsapp" || type === "email"
    ? "Check the recipient in TaskDive. Pressing Enter there sends the message."
    : "Review the command in TaskDive and press Enter to start.";
  show(task ? "Saved task" : title, type, true);
  updatePreview();
  ($("#editor .widget-fields:not([hidden]) input") || prompt).focus();
}
function normalizeCalculation(text) {
  let expr = text.replace(/−/g, "-").replace(/×/g, "*").replace(/÷/g, "/")
    .replace(/[\[{]/g, "(").replace(/[\]}]/g, ")")
    .replace(/\bplus\b/gi, "+").replace(/\bminus\b/gi, "-")
    .replace(/\b(?:times|multiplied\s+by)\b/gi, "*")
    .replace(/\b(?:divided\s+by|over)\b/gi, "/")
    .replace(/([\d)])\s*\bof\b\s*(?=[\d(])/gi, "$1*")
    .replace(/([\d)])\s*x\s*(?=[\d(+-])/gi, "$1*")
    .replace(/(\d)\s*(?=\()/g, "$1*").replace(/\)\s*(?=[\d(])/g, ")*")
    .replace(/\s+/g, "");
  return expr;
}
function evaluateCalculation(expression) {
  if (!expression || expression.length > 128 || !/^[0-9+\-*/().]+$/.test(expression))
    throw new Error("Enter an arithmetic expression such as 24 × 34 or 24 × (65 - 55) + 43.");
  const tokens = expression.match(/\d+(?:\.\d+)?|[+\-*/()]|./g) || [];
  if (tokens.join("") !== expression)
    throw new Error("Enter an arithmetic expression such as 24 × 34 or 24 × (65 - 55) + 43.");
  let pos = 0, binaryOps = 0;
  function parseExpr() {
    let val = parseTerm();
    while (pos < tokens.length && (tokens[pos] === "+" || tokens[pos] === "-")) {
      const op = tokens[pos++];
      binaryOps++;
      const rhs = parseTerm();
      val = op === "+" ? val + rhs : val - rhs;
    }
    return val;
  }
  function parseTerm() {
    let val = parseFactor();
    while (pos < tokens.length && (tokens[pos] === "*" || tokens[pos] === "/")) {
      const op = tokens[pos++];
      binaryOps++;
      const rhs = parseFactor();
      if (op === "*") val *= rhs;
      else {
        if (rhs === 0) throw new Error("Can’t divide by zero.");
        val /= rhs;
      }
    }
    return val;
  }
  function parseFactor() {
    if (pos < tokens.length && (tokens[pos] === "+" || tokens[pos] === "-")) {
      const sign = tokens[pos++];
      const val = parseFactor();
      return sign === "-" ? -val : val;
    }
    return parsePrimary();
  }
  function parsePrimary() {
    const tok = tokens[pos];
    if (tok === "(") {
      pos++;
      const val = parseExpr();
      if (tokens[pos] !== ")")
        throw new Error("Enter an arithmetic expression such as 24 × 34 or 24 × (65 - 55) + 43.");
      pos++;
      return val;
    }
    if (tok && /^\d{1,12}(?:\.\d{1,10})?$/.test(tok)) {
      pos++;
      return Number(tok);
    }
    throw new Error("Enter an arithmetic expression such as 24 × 34 or 24 × (65 - 55) + 43.");
  }
  parseExpr();
  if (pos !== tokens.length || binaryOps < 1 || binaryOps > 24)
    throw new Error("Enter an arithmetic expression such as 24 × 34 or 24 × (65 - 55) + 43.");
}
function updatePreview() {
  const freeform = kind === "task";
  $(".draft-tools").hidden = !freeform;
  $(".preview").hidden = freeform;
  if (freeform) {
    const showExamples = !editing && !prompt.value;
    $("#examples").hidden = !showExamples;
    $("#draft-info").hidden = showExamples;
    $("#recall-hint").hidden = !commands.length;
    const length = prompt.value.trim().length, limit = spotlight.limit || 800;
    $("#length").textContent = length + " / " + limit;
    $("#length").classList.toggle("over", length > limit);
    return;
  }
  // Use the same validator and formatter as the actual handoff.
  let value = "";
  try {
    value = command();
  } catch (error) {
    $("#placeholder").textContent = prompt.value.trim() || !["note", "calc"].includes(kind) ? error.message :
      kind === "note" ? "Enter a note to preview the command." : "Enter a calculation to preview the command.";
  }
  $("#placeholder").hidden = !!value;
  $("#preview").hidden = !value;
  $("#preview").textContent = value;
}
function command() {
  const text = prompt.value.trim();
  let value = text;
  if (kind !== "apps" && !text) throw new Error({
    whatsapp: "Enter a recipient and message.", email: "Enter an email address and body.",
    media: "Enter a title or artist to play on YouTube."
  }[kind] || "Enter a task first.");
  if (["whatsapp", "email", "media"].includes(kind) && text.includes('"'))
    throw new Error("Remove double quotes from the text.");
  if (["whatsapp", "email"].includes(kind) && text.length > 512)
    throw new Error("Use up to 512 characters for the message.");
  if (/[\r\n\t]/.test(text)) throw new Error("Use a single line of text for TaskDive.");
  if (kind === "note") {
    if (text.length > 512 || text.includes('"')) throw new Error("Use up to 512 characters without double quotes.");
    value = 'Open Notepad and type "' + text + '"';
  } else if (kind === "calc") {
    const expression = normalizeCalculation(text);
    evaluateCalculation(expression);
    value = "Open Calculator and calculate " + expression;
  } else if (kind === "apps") {
    if (!selectedApps.size) throw new Error("Choose one to eight installed apps.");
    value = "Open " + [...selectedApps].join(" and ");
  } else if (kind === "whatsapp") {
    const name = $("#recipient").value.trim(), group = $("#chat-type").value === "Group";
    if (!/^[\p{L}\p{N}_ .’'-]{2,80}$/u.test(name) || /\b(and|or|then|everyone|them|him|her|somebody)\b/i.test(name))
      throw new Error("Use one saved contact or group name.");
    value = 'Send "' + text + '" ' + (group ? "in " : "to ") + name + " on " + $("#chat-app").value;
  } else if (kind === "email") {
    const address = $("#address").value.trim(), subject = $("#subject").value.trim();
    if (!$("#address").validity.valid || !address.split("@")[1]?.includes("."))
      throw new Error("Enter a valid recipient email address.");
    if (subject.includes('"')) throw new Error("Remove double quotes from the subject.");
    value = 'Open Gmail and send "' + text + '" to ' + address + (subject ? ' with subject "' + subject + '"' : "");
  } else if (kind === "media") {
    if (text.length > 240) throw new Error("Use up to 240 characters for the title.");
    value = 'Open YouTube and play "' + text + '"';
  }
  if (value.length > (spotlight.limit || 800)) throw new Error("Shorten the task to fit in TaskDive.");
  return value;
}

function widgetKind() {
  return ["apps", "whatsapp", "email", "media"].includes(kind) ? kind : undefined;
}
async function present(value = "", widget = value ? widgetKind() : undefined) {
  const trigger = value ? $("#editor .primary") : $("#spotlight");
  if (trigger.disabled) return;
  if (staticHosted) {
    if (!value) {
      show("TaskDive Web Preview", "task");
      panel.append(
        node("p", "You are viewing the hosted TaskDive Workflows showcase on GitHub Pages. All workflow tiles, BODMAS calculator validation, search, filters, and saved tasks run interactively here."),
        node("p", "To control real Windows desktop apps locally (100% offline with Qwen3-VL-4B), clone the repository and run `python -m web --open` and `python -m taskdive.hud`.")
      );
      return;
    }
    if (widget === "apps") rememberApps();
    dialog.close();
    const id = "demo-" + Date.now();
    demoTasks.unshift({
      id,
      run: id,
      name: value,
      status: "COMPLETED",
      created: new Date().toISOString(),
      demoSteps: [
        { name: "Validated local desktop command & safety policy", ms: 3 },
        { name: "Simulated execution in GitHub Pages preview", ms: 18 }
      ]
    });
    if (commands.at(-1) !== value) {
      commands.push(value);
      if (commands.length > 50) commands.shift();
    }
    switchView("recent");
    toast("Previewed in Web Showcase (run TaskDive on Windows to execute live).");
    return;
  }
  trigger.disabled = true;
  try {
    const response = await fetch("/api/spotlight", {
      method: "POST", headers: { "Content-Type": "application/json", "X-TaskDive": "workflows" },
      body: JSON.stringify({ command: value, widget }), signal: AbortSignal.timeout(4800)
    });
    if (response.status === 503) {
      if (!value) {
        show("Connect TaskDive", "task");
        panel.append(node("p", "Open TaskDive from the Windows tray. On a new PC, run the Windows setup script in the project folder first."),
          button("Reconnect", () => present()));
        return;
      }
      throw new Error("TaskDive is offline. Start it on this PC, then try again or save your task for later.");
    }
    if (!response.ok) {
      const { detail } = await response.json();
      throw new Error(typeof detail === "string" ? detail : "Check the task and try again.");
    }
    if (widget === "apps") rememberApps();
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
function clearInspection() {
  detailRequest?.abort();
  selected = null;
  inspectionTarget = null;
  $("#details").replaceChildren();
}

// The desktop inspector can stay selected behind an unrelated editor. Only
// the mobile run view owns the dialog, even if resize events arrive together.
function runDialogOpen() {
  return dialog.open && inspectionTarget === panel && !panel.hidden;
}

function syncInspection() {
  inspector.hidden = !split.matches || !visibleRuns.length;
  if (split.matches && visibleRuns.length) {
    const current = visibleRuns.find(task => task.id === selected?.id);
    inspect(current || visibleRuns[0]);
  } else if (!split.matches && runDialogOpen()) {
    const current = tasks.find(task => task.id === selected.id);
    if (current) inspect(current);
    else dialog.close();
  } else {
    clearInspection();
  }
}

function inspect(task) {
  if (split.matches) {
    const index = visibleRuns.indexOf(task);
    $("#newer").disabled = index <= 0;
    $("#older").disabled = index === visibleRuns.length - 1;
    for (const entry of $("#list").querySelectorAll(".row")) {
      entry.setAttribute("aria-pressed", String(entry.dataset.taskId === task.id));
      entry.setAttribute("aria-controls", "inspector");
    }
  }
  // Polling and filter changes should not reload an unchanged run.
  const target = split.matches ? $("#details") : panel;
  if ((split.matches || runDialogOpen()) && inspectionTarget === target &&
      selected?.id === task.id && selected.status === task.status &&
      selected.live === task.live && selected.name === task.name && selected.next === task.next && selected.repeat === task.repeat) return;
  if (!split.matches) show("Task details", taskType(task.name));
  selected = task;
  inspectionTarget = target;
  const meta = node("div", "", "metadata");
  meta.append(stamp(task.created), badge(task, "run-state"));
  target.replaceChildren(node("h3", task.name, "run-name"), meta);
  target.scrollTop = 0;
  detailRequest?.abort();
  if (task.scheduled) {
    const details = node("div", "", "schedule-info");
    details.append(node("p", typeLabel(task) + " · " + (task.source === "web" ? "Workflows" : "Spotlight")),
      node("p", "Scheduled for " + new Date(task.scheduled).toLocaleString()), node("p", timing(task)));
    if (task.queue && task.source === "web") {
      details.append(node("p", "Review this draft in TaskDive and press Enter to run it."),
        button(task.repeat ? "Stop repeating" : "Cancel schedule", async () => {
          try {
            await schedules("/" + task.queue + "/remove");
            if (!split.matches) dialog.close();
            await refresh();
            toast("Schedule stopped.");
          } catch (error) { toast(error.message); }
        }));
    } else if (task.queue) {
      details.append(node("p", "Manage this item in Spotlight under Schedule for Later."));
    }
    target.append(details);
  }
  if (task.live) {
    target.append(button("Open TaskDive", () => present()));
    return;
  }
  if (!task.run) return;
  const info = node("div", "", "run-info");
  target.append(info);
  loadSteps(task, info);
}

async function loadSteps(task, info) {
  const request = new AbortController();
  detailRequest = request;
  info.replaceChildren(node("p", "Loading steps…", "caption"));
  if (staticHosted) {
    const stepItems = task.demoSteps || [];
    info.replaceChildren();
    const elapsed = stepItems.reduce((sum, s) => sum + (s.ms || 0), 0);
    if (elapsed) {
      const total = node("div", "Duration", "duration");
      total.append(duration(elapsed));
      info.append(total);
    }
    const steps = node("ol", "", "timeline");
    steps.setAttribute("aria-label", "Recorded steps");
    for (const step of stepItems) {
      const item = node("li");
      item.append(node("span", step.name));
      if (step.ms) item.append(duration(step.ms));
      steps.append(item);
    }
    info.append(node("h4", "Preview steps"), steps);
    return;
  }
  try {
    const response = await fetch("/api/workflows/" + encodeURIComponent(task.run), {
      signal: AbortSignal.any([request.signal, AbortSignal.timeout(5000)])
    });
    if (!response.ok) throw new Error();
    const detail = await response.json();
    if (request.signal.aborted) return;
    info.replaceChildren();
    if (detail.elapsed_ms) {
      const total = node("div", "Duration", "duration");
      total.append(duration(detail.elapsed_ms));
      info.append(total);
    }
    if (!detail.steps.length) {
      info.append(node("p", "No steps recorded for this run.", "caption"));
      return;
    }
    const steps = node("ol", "", "timeline");
    steps.setAttribute("aria-label", "Recorded steps");
    for (const step of detail.steps) {
      const item = node("li");
      item.append(node("span", step.name));
      if (step.ms) item.append(duration(step.ms));
      steps.append(item);
    }
    info.append(node("h4", "Recorded steps"), steps);
  } catch {
    if (request.signal.aborted) return;
    info.replaceChildren(node("p", "Couldn’t load task details.", "caption"),
      button("Retry", () => loadSteps(task, info)));
  }
}

function selectAt(index, focus = false) {
  const task = visibleRuns[index];
  if (!task) return;
  inspect(task);
  const entry = $("#list [aria-pressed=true]");
  if (focus) entry.focus({ preventScroll: true });
  entry.scrollIntoView({ block: "nearest", behavior: "instant" });
}
function selectedIndex() {
  return visibleRuns.findIndex(task => task.id === selected?.id);
}
$("#newer").onclick = () => selectAt(selectedIndex() - 1);
$("#older").onclick = () => selectAt(selectedIndex() + 1);
$("#list").addEventListener("keydown", event => {
  if (inspector.hidden || !["ArrowUp", "ArrowDown"].includes(event.key)) return;
  event.preventDefault();
  const rows = [...$("#list").querySelectorAll(".row")];
  const index = rows.indexOf(event.target);
  selectAt(index + (event.key === "ArrowUp" ? -1 : 1), true);
});
split.addEventListener("change", () => {
  if (split.matches && runDialogOpen()) dialog.close();
  clearInspection();
  render();
});

$("#new").onclick = () => compose();
$("#add-task").onclick = () => compose();
$("#reset").onclick = resetFilters;
for (const example of ["Open File Explorer", "Maximize Notepad", "Open Calculator"]) {
  const suggestion = button(example, () => {
    prompt.value = example;
    resetRecall();
    updatePreview();
    prompt.focus();
  }, "example");
  suggestion.type = "button";
  $("#examples").append(suggestion);
}
$("#guide").onclick = () => {
  show("How it works", "task");
  const steps = node("ol");
  for (const text of [
    "Choose a workflow or use New task to describe what you want in plain English.",
    "Select Open in TaskDive to send a draft to the desktop bar on this PC.",
    "Review the command and press Enter to start. Keep the app visible and press Esc to interrupt.",
    "Select a recent task to see its status and recorded steps."
  ]) steps.append(node("li", text));
  panel.append(steps);
};
$("#shortcuts").onclick = () => {
  show("Keyboard shortcuts", "task");
  const list = node("dl", "", "key-guide");
  for (const [action, ...keys] of [
    ["New task", "Ctrl", "K"],
    ["Search tasks", "Ctrl", "/"],
    ["Open TaskDive", "Ctrl", "Space"],
    ["Recall drafts in New task", "↑", "↓"],
    ["Send draft to TaskDive", "Enter"],
    ["Close dialog or menu", "Esc"]
  ]) {
    const group = node("div"), shortcuts = node("dd");
    shortcuts.append(...keys.map(key => node("kbd", key)));
    group.append(node("dt", action), shortcuts);
    list.append(group);
  }
  panel.append(list);
};
$("#spotlight").onclick = () => present();
$("#dismiss").onclick = () => dialog.close();
dialog.addEventListener("close", () => {
  // A queued close may belong to a previous use of this shared dialog.
  if (dialog.open) return;
  editor.reset();
  prompt.value = "";
  $("#preview").textContent = "";
  resetRecall();
  panel.replaceChildren();
  editing = null;
  if (!split.matches) clearInspection();
});
for (const el of document.querySelectorAll(".tile")) el.onclick = () => compose(el.dataset.kind);
for (const el of document.querySelectorAll(".views button")) el.onclick = () => switchView(el.id);
for (const id of ["#query", "#status", "#from", "#to"]) $(id).oninput = () => { limit = 10; render(); };
$("#more").onclick = () => {
  const firstNew = limit;
  limit += 10;
  render();
  $("#list").querySelectorAll(".row")[firstNew]?.focus({ preventScroll: true });
};
$("#save").onclick = () => {
  try {
    const item = { name: command(), id: editing?.id || crypto.randomUUID(), created: new Date().toISOString() };
    if (!persist([item, ...saved.filter(task => task.id !== item.id)])) return;
    dialog.close();
    switchView("saved");
    $("#activity").scrollIntoView({ block: "nearest" });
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
  try {
    const value = command();
    if ($("#when").value === "later") saveSchedule(value);
    else present(value);
  }
  catch (error) { message("#error", error.message); }
};
editor.oninput = () => {
  message("#error");
  resetRecall();
  updatePreview();
};
prompt.onkeydown = (event) => {
  if (event.isComposing) return;
  if (event.key === "ArrowUp" || event.key === "ArrowDown") {
    recall(event);
    updatePreview();
  } else if (event.key === "Enter") {
    event.preventDefault();
    editor.requestSubmit();
  }
};
document.addEventListener("keydown", (event) => {
  if (dialog.open || event.repeat || event.isComposing || !event.ctrlKey ||
      event.altKey || event.shiftKey || event.metaKey) return;
  if (!["Space", "KeyK", "Slash"].includes(event.code)) return;
  event.preventDefault();
  if (event.code === "Space") present();
  else if (event.code === "KeyK") compose();
  else {
    $("#activity").scrollIntoView({ block: "start" });
    $("#query").focus({ preventScroll: true });
    $("#query").select();
  }
});
window.addEventListener("storage", event => {
  if (event.key === storageKey || event.key === null) { readSaved(); render(); }
});
document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
readSaved();
refresh();
setInterval(() => { if (!document.hidden) refresh(); }, 2500);

// The rail is a mouse shortcut. Keep native scrolling and real anchor links.
const rail = $(".rail");
const links = [...document.querySelectorAll("nav a")];
const menu = $("#menu-toggle");
function toggleMenu(open) {
  menu.setAttribute("aria-expanded", String(open));
  menu.querySelector("use").setAttribute("href", open ? "#close" : "#menu");
}
menu.onclick = () => toggleMenu(menu.getAttribute("aria-expanded") !== "true");
function dismissMenu(event) {
  if (menu.getAttribute("aria-expanded") !== "true") return;
  const outside = !event.target.closest("#navigation, #menu-toggle");
  // Focus moves to the link before click. Keep it visible until activation.
  if (outside || (event.type === "click" && event.target.closest("nav a"))) toggleMenu(false);
}
document.addEventListener("click", dismissMenu);
document.addEventListener("focusin", dismissMenu);
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && menu.getAttribute("aria-expanded") === "true") {
    toggleMenu(false);
    menu.focus();
  }
});
matchMedia("(max-width: 820px)").addEventListener("change", () => toggleMenu(false));
for (const button of document.querySelectorAll(".cta > *, .tile, .foot .secondary")) {
  button.addEventListener("pointermove", event => {
    if (still.matches || event.pointerType === "touch") return;
    const box = button.getBoundingClientRect();
    button.style.setProperty("--pitch", 9 * (.5 - (event.clientY - box.top) / box.height) + "deg");
    button.style.setProperty("--yaw", 7 * ((event.clientX - box.left) / box.width - .5) + "deg");
  });
}
function trackScroll() {
  const range = document.documentElement.scrollHeight - innerHeight;
  const threshold = $(".bar").offsetHeight + Math.min(155, innerHeight * .22);
  const atEnd = range > 0 && scrollY >= range - 1;
  let current = "#overview";
  if ($("#workflows").getBoundingClientRect().top <= threshold || atEnd) current = "#workflows";
  if ($("#activity").getBoundingClientRect().top <= threshold ||
      (atEnd && location.hash === "#activity")) current = "#activity";
  rail.hidden = range <= 0;
  rail.style.setProperty("--progress", (range > 0 ? 100 * scrollY / range : 0) + "%");
  for (const link of links) {
    if (link.hash !== current) link.removeAttribute("aria-current");
    else if (!link.hasAttribute("aria-current")) link.setAttribute("aria-current", "location");
  }
}
function scrub(event) {
  const rect = rail.getBoundingClientRect();
  const progress = Math.max(0, Math.min(1, (event.clientY - rect.top) / rect.height));
  scrollTo({ top: progress * (document.documentElement.scrollHeight - innerHeight), behavior: "instant" });
}
rail.onpointerdown = event => {
  if (event.button || !event.isPrimary) return;
  rail.setPointerCapture(event.pointerId);
  scrub(event);
};
rail.onpointermove = event => {
  if (rail.hasPointerCapture(event.pointerId)) scrub(event);
};
window.addEventListener("scroll", trackScroll);
window.addEventListener("resize", trackScroll);
window.addEventListener("hashchange", trackScroll);
new ResizeObserver(trackScroll).observe(document.body);

function updateTiming() {
  const repeat = $("#repeat").value, later = $("#when").value === "later";
  $("#timing").disabled = $("#timing").hidden = $("#schedule-info").hidden = !later;
  $("#interval").hidden = $("#days").disabled = repeat !== "custom";
  $("#end").parentElement.hidden = $("#end").disabled = !repeat;
  $("#hint").hidden = $("#save-info").hidden = later;
  $("#editor .primary span").textContent = later ? "Schedule task" : "Open in TaskDive";
  $("#end").min = $("#start").value;
}
$("#repeat").onchange = () => {
  if ($("#repeat").value) $("#when").value = "later";
  updateTiming();
};
$("#when").onchange = () => {
  if ($("#when").value === "now") $("#repeat").value = "";
  updateTiming();
};
$("#start").onchange = updateTiming;
$("#chat-type").onchange = () => {
  $("#recipient-label").textContent = $("#chat-type").value + " name";
};

async function schedules(path, body = {}) {
  const response = await fetch("/api/schedules" + path, {
    method: "POST", body: JSON.stringify(body),
    headers: {"Content-Type": "application/json", "X-TaskDive": "workflows"}
  });
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Check the command and schedule.");
  return data;
}

async function saveSchedule(command) {
  const submit = $("#editor .primary");
  if (submit.disabled) return;
  submit.disabled = true;
  try {
    const {due} = await schedules("", {
      command, widget: widgetKind(), repeat: $("#repeat").value || "once", days: $("#days").disabled ? 1 : Number($("#days").value),
      start: $("#start").value + "T" + $("#at").value, end: $("#end").disabled ? null : $("#end").value || null
    });
    if (kind === "apps") rememberApps();
    dialog.close();
    await refresh();
    toast("Scheduled for " + new Date(due).toLocaleString());
  } catch (error) { message("#error", error.message); }
  finally { submit.disabled = false; }
}

function chooser(container, label, choices) {
  const field = node("label", label), select = node("select");
  select.setAttribute("aria-label", label);
  for (const [value, text] of Object.entries(choices)) select.add(new Option(text, value));
  field.append(select);
  container.append(field);
  return select;
}

function historyDialog(clear) {
  show(clear ? "Clear History" : "Download activity", clear ? "trash" : "download-icon");
  const box = node("div", "", "history-options");
  panel.append(box);
  // Freeze the selection while the dialog is open so incoming runs are never cleared.
  const sets = {tab: tabItems(view), filtered: filteredItems(), all: [...tasks]};
  const scopes = {tab: labels[view] + " tab"};
  if (!clear) scopes.filtered = "Filtered results";
  scopes.all = "All activity history";
  const scope = chooser(box, "Include", scopes);
  const format = clear ? null : chooser(box, "File format", {csv: "CSV", xlsx: "Excel (.xlsx)", json: "JSON"});
  const description = node("p", "", "caption"), actions = node("div", "", "actions");
  const confirm = button(clear ? "Confirm clear" : "Download file", async () => {
    confirm.disabled = true;
    try {
      const rows = selection();
      if (clear) {
        const response = await postActivity("clear", rows.map(item => item.id));
        const ids = new Set((await response.json()).cleared);
        requestNumber++;
        tasks = tasks.filter(item => !ids.has(item.id));
        render();
        toast(ids.size + (ids.size === 1 ? " record cleared." : " records cleared."));
      } else {
        await download(rows, format.value, scope.value === "all" ? "all" : view);
      }
      if (box.isConnected) dialog.close();
    } catch (error) {
      message("#error", error.message);
      confirm.disabled = false;
    }
  }, clear ? "danger" : "primary");
  function selection() {
    const items = sets[scope.value];
    return clear ? items.filter(item => !item.live && !item.queue && item.status !== "SAVED"
      && status(item)[1] !== "running") : items;
  }
  scope.onchange = () => {
    const count = selection().length;
    confirm.disabled = !count;
    description.textContent = (clear ? "Remove " : "Download ") + count + (count === 1 ? " record" : " records")
      + (clear ? " from Activity and future exports? Saved tasks, pending schedules and the audit ledger stay intact."
        : " to this device. The file can contain private task descriptions.");
  };
  scope.onchange();
  actions.append(button("Cancel", () => dialog.close()), confirm);
  box.append(description, actions);
  scope.focus();
}
$("#clear").onclick = () => historyDialog(true);
$("#download").onclick = () => historyDialog(false);

async function postActivity(path, data) {
  const response = await fetch("/api/activity/" + path, {
    method: "POST", body: JSON.stringify(data),
    headers: {"Content-Type": "application/json", "X-TaskDive": "workflows"}
  });
  if (!response.ok) throw new Error("Could not process activity. Check the local connection and try again.");
  return response;
}

async function download(items, format, scope) {
  const records = items.map(item => ({
    Description: item.name, Timestamp: item.created, Executed: item.run ? item.created : "",
    Status: status(item)[0], Type: typeLabel(item), Frequency: item.repeat || "",
    Scheduled: item.scheduled || "", Next: item.next || ""
  }));
  const rows = [Object.keys(records[0]), ...records.map(Object.values)];
  let file;
  if (format === "xlsx") file = await (await postActivity("xlsx", rows)).blob();
  else if (format === "json") file = new Blob([JSON.stringify(records, null, 2)], {type: "application/json"});
  else {
    function quote(value) {
      const text = /^\s*[=+@-]|^[\t\r\n]/.test(value) ? "'" + value : value;
      return '"' + text.replaceAll('"', '""') + '"';
    }
    file = new Blob(["\uFEFF", rows.map(row => row.map(quote).join(",")).join("\r\n")], {type: "text/csv;charset=utf-8"});
  }
  const link = node("a");
  link.download = "TaskDive-" + scope + "-" + localDay(Date.now()) + "." + format;
  link.href = URL.createObjectURL(file);
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 30000);
}

const selectedApps = new Set();
const usageKey = "taskdive.apps.v1";
let installed = [], loadingApps = 0;

function appUsage() {
  try { return JSON.parse(localStorage.getItem(usageKey)) || {}; }
  catch { return {}; }
}
function rememberApps() {
  const usage = appUsage();
  for (const name of selectedApps) usage[name] = (usage[name] || 0) + 1;
  try { localStorage.setItem(usageKey, JSON.stringify(usage)); } catch {}
}
function drawApps() {
  const query = $("#app-search").value.trim().toLowerCase();
  const options = $("#app-options"), selection = $("#app-selection");
  const usage = appUsage();
  options.replaceChildren();
  selection.replaceChildren();
  for (const name of selectedApps) {
    const chip = button(name + " ×", () => {
      selectedApps.delete(name);
      drawApps();
      updatePreview();
      $("#app-search").focus();
    }, "app-chip");
    chip.type = "button";
    chip.setAttribute("aria-label", "Remove " + name);
    selection.append(chip);
  }
  const matches = installed.filter(name => name.toLowerCase().includes(query));
  matches.sort((a, b) => (usage[b] || 0) - (usage[a] || 0));
  const symbols = {Notepad:"note", Calculator:"calc", WhatsApp:"whatsapp", Outlook:"email",
    Spotify:"media", "File Explorer":"folder", Chrome:"globe", Edge:"globe", Firefox:"globe",
    Paint:"brush", "Visual Studio Code":"code", "Snipping Tool":"crop"};
  for (const name of matches) {
    const item = button("", () => {
      if (selectedApps.has(name)) selectedApps.delete(name);
      else if (selectedApps.size < 8) selectedApps.add(name);
      else { message("#error", "Choose up to eight apps."); return; }
      message("#error");
      drawApps();
      updatePreview();
      options.children[matches.indexOf(name)]?.focus({preventScroll:true});
    }, "app-choice");
    item.type = "button";
    item.setAttribute("aria-pressed", String(selectedApps.has(name)));
    item.append(symbols[name] ? icon(symbols[name]) : node("b", name[0]), node("span", name));
    options.append(item);
  }
  $("#app-info").textContent = !installed.length ? "No supported desktop apps found on this PC."
    : !matches.length ? "No matches. Try a different app name."
    : selectedApps.size + " of 8 selected" + (usage[matches[0]] ? " · Frequently used first" : "");
}

async function loadApps() {
  const ticket = ++loadingApps;
  selectedApps.clear();
  installed = [];
  $("#app-options").replaceChildren();
  $("#app-selection").replaceChildren();
  $("#app-info").textContent = "Finding installed apps…";
  $("#app-options").setAttribute("aria-busy", "true");
  if (staticHosted) {
    $("#app-options").removeAttribute("aria-busy");
    installed = ["Calculator", "Google Chrome", "Microsoft Edge", "Microsoft Excel", "Microsoft PowerPoint", "Microsoft Word", "Notepad", "Visual Studio Code", "WhatsApp"];
    drawApps();
    return;
  }
  try {
    const response = await fetch("/api/apps", {
      method:"POST", headers:{"X-TaskDive":"workflows","Content-Type":"application/json"},
      body:"{}", signal:AbortSignal.timeout(15000)
    });
    if (!response.ok) throw new Error();
    const names = await response.json();
    if (ticket !== loadingApps) return;
    $("#app-options").removeAttribute("aria-busy");
    installed = names;
    drawApps();
  } catch {
    if (ticket === loadingApps) {
      $("#app-options").removeAttribute("aria-busy");
      $("#app-info").textContent = "Could not load apps. Reopen Open Apps to retry.";
    }
  }
}
$("#app-search").oninput = () => {
  if (!$("#app-options").hasAttribute("aria-busy")) drawApps();
};
$("#app-search").onkeydown = event => {
  if (event.key === "Enter") {
    event.preventDefault();
    $("#app-options button")?.click();
  }
};
$("#make-shortcut").onclick = () => {
  const name = $("#shortcut-name").value.trim();
  try {
    if (!/^\w[\w -]{0,47}$/.test(name) || /\b(to|for|as|open)\b/i.test(name))
      throw new Error("Use a short name such as Study mode.");
    present("When I say " + name + ", " + command(), null);
  } catch (error) { message("#error", error.message); }
};
$("#shortcut-name").onkeydown = event => {
  if (event.key === "Enter") {
    event.preventDefault();
    $("#make-shortcut").click();
  }
};
