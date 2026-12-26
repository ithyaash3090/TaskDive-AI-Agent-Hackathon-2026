"use strict";

const browser = document.getElementById("workflow-browser");
const snapshot = document.getElementById("workflow-snapshot");
const details = document.getElementById("run-detail");
const search = document.getElementById("workflow-search");
const filter = document.getElementById("filter");
const source = document.getElementById("workflow-source");
const table = snapshot.querySelector(".workflow-table");
const empty = document.getElementById("workflow-empty");
const clear = document.getElementById("clear-workflow-filters");
const refresh = document.getElementById("refresh-workflows");

const rows = () => [...table.tBodies[0].rows];
const activeSource = () => source?.value || snapshot.dataset.source;
let selected = table.querySelector("[aria-current]");

function updateStatusOptions() {
  const previous = filter.value;
  const statuses = new Set(rows().filter(row => row.dataset.source === activeSource())
    .map(row => row.dataset.status));
  if (previous) statuses.add(previous);
  filter.replaceChildren(new Option("All statuses", ""),
    ...[...statuses].sort().map(status => new Option(status, status)));
  filter.value = previous;
}

function selectRun(link, { focus = false, updateUrl = true } = {}) {
  if (link !== selected) {
    selected?.removeAttribute("aria-current");
    selected = link;
    if (link) {
      const trace = [...snapshot.querySelectorAll("template")].find(
        item => item.dataset.trace === link.dataset.run);
      details.replaceChildren(trace.content.cloneNode(true));
      link.setAttribute("aria-current", "true");
    } else {
      details.replaceChildren();
    }
  }
  details.hidden = !link;

  const url = new URL(location.href);
  const chosenRun = link?.dataset.run;
  if (updateUrl && chosenRun && (url.searchParams.get("run") !== chosenRun || focus)) {
    if (url.searchParams.get("run") !== chosenRun) url.searchParams.delete("step");
    url.searchParams.set("run", chosenRun);
    url.hash = focus ? "run-detail" : "";
    history.replaceState(null, "", url);
  }
  if (chosenRun) {
    for (const view of document.querySelectorAll("[data-view]")) {
      const target = new URL(view.href);
      target.searchParams.set("run", chosenRun);
      const step = url.searchParams.get("step") || link.dataset.stepCount;
      if (Number(step) > 0) target.searchParams.set("step", step);
      else target.searchParams.delete("step");
      view.href = target.href;
    }
  }
  if (focus) details.focus();
}

function applyFilters({ updateUrl = true, preferred = selected?.dataset.run } = {}) {
  const terms = search.value.toLowerCase().trim().split(/\s+/).filter(Boolean);
  const matching = [];
  let sourceCount = 0;
  for (const row of rows()) {
    const inSource = row.dataset.source === activeSource();
    if (inSource) sourceCount++;
    const link = row.querySelector(".workflow-link");
    const searchable = link.textContent.toLowerCase();
    row.hidden = !inSource || Boolean(filter.value && row.dataset.status !== filter.value) ||
      !terms.every(term => searchable.includes(term));
    if (!row.hidden) matching.push(link);
  }
  table.hidden = matching.length === 0;
  empty.hidden = !table.hidden;
  const ledgerSource = activeSource() === "ledger";
  if (table.hidden) {
    empty.querySelector("h3").textContent = sourceCount ? "No matching runs"
      : ledgerSource ? "No ledger runs yet" : "No recorded examples";
    empty.querySelector("p").textContent = sourceCount ? "Try a different search or clear the filters."
      : ledgerSource ? "Runs appear here after they are written to the local audit ledger."
        : "There are no sample traces to inspect.";
  }
  clear.hidden = !search.value && !filter.value;
  document.getElementById("workflow-count").textContent =
    matching.length + (matching.length === 1 ? " run" : " runs");
  selectRun(matching.find(link => link.dataset.run === preferred) || matching[0] || null, { updateUrl });
}

updateStatusOptions();
if (new URL(location.href).searchParams.has("filtered") && selected) {
  filter.value = selected.closest("tr").dataset.status;
}
applyFilters({ updateUrl: false });
snapshot.querySelector(".workflow-filters").hidden = false;
search.addEventListener("input", () => applyFilters());
filter.addEventListener("change", () => applyFilters());
source?.addEventListener("change", () => {
  filter.value = "";
  updateStatusOptions();
  applyFilters();
});
clear.addEventListener("click", () => {
  search.value = "";
  filter.value = "";
  updateStatusOptions();
  applyFilters();
  search.focus();
});

table.addEventListener("click", event => {
  const row = event.target.closest("[data-workflow-row]");
  if (!row || event.ctrlKey || event.shiftKey || event.metaKey || event.altKey) return;
  event.preventDefault();
  selectRun(row.querySelector(".workflow-link"), { focus: true });
});

if (refresh) {
  const feedback = document.getElementById("workflow-refresh-message");
  refresh.hidden = false;
  refresh.addEventListener("click", async () => {
    if (refresh.getAttribute("aria-disabled") === "true") return;
    refresh.setAttribute("aria-disabled", "true");
    snapshot.setAttribute("aria-busy", "true");
    feedback.hidden = false;
    feedback.dataset.error = "false";
    feedback.textContent = "Refreshing runs…";
    try {
      const response = await fetch(location.pathname + location.search, {
        cache: "no-store", mode: "same-origin", redirect: "error", signal: AbortSignal.timeout(8000),
      });
      if (!response.ok) throw new Error("Workflow refresh failed");
      const incoming = new DOMParser().parseFromString(await response.text(), "text/html")
        .getElementById("workflow-snapshot");
      const incomingRows = incoming?.querySelector(".workflow-table tbody");
      const incomingDetail = incoming?.querySelector("#run-detail");
      if (!incomingRows || !incomingDetail) throw new Error("Workflow snapshot missing");
      const preferred = selected?.dataset.run;
      const focused = table.contains(document.activeElement) ? document.activeElement.dataset.run : null;
      for (const item of snapshot.querySelectorAll("template")) item.remove();
      snapshot.append(...incoming.querySelectorAll("template"));
      table.tBodies[0].replaceChildren(...incomingRows.rows);
      selected = table.querySelector("[aria-current]");
      details.replaceChildren(...incomingDetail.childNodes);
      updateStatusOptions();
      applyFilters({ preferred });
      if (focused) {
        const link = rows().filter(row => !row.hidden).map(row => row.querySelector(".workflow-link"))
          .find(item => item.dataset.run === focused);
        (link || search).focus();
      }
      feedback.textContent = "Runs updated.";
    } catch {
      feedback.dataset.error = "true";
      feedback.textContent = "Couldn’t refresh runs. The last snapshot is still shown. Try Refresh runs again.";
    } finally {
      snapshot.removeAttribute("aria-busy");
      refresh.removeAttribute("aria-disabled");
    }
  });
}
