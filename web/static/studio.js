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
