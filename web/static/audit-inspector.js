"use strict";

const filters = document.querySelector(".audit-filters");
if (filters) {
  const search = document.querySelector("#audit-search");
  const route = document.querySelector("#audit-route");
  const risk = document.querySelector("#audit-risk");
  const reset = document.querySelector("#audit-reset");
  const empty = document.querySelector("#audit-no-matches");
  const count = document.querySelector("#audit-count");
  const outside = document.querySelector("#audit-outside-filter");
  const steps = [...document.querySelectorAll("[data-audit-step]")];
  const selected = steps.find(row => row.querySelector("[aria-current]"));

  function update() {
    const terms = search.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
    let visible = 0;
    for (const row of steps) {
      const label = row.querySelector(".step-label").textContent.toLowerCase();
      row.hidden = !terms.every(term => label.includes(term))
        || Boolean(route.value && route.value !== row.dataset.route)
        || Boolean(risk.value && risk.value !== row.dataset.riskTier);
      if (!row.hidden) visible++;
    }
    empty.hidden = visible !== 0;
    outside.hidden = !selected?.hidden;
    reset.hidden = !search.value && !route.value && !risk.value;
    count.textContent = visible === steps.length
      ? visible + (visible === 1 ? " step" : " steps")
      : visible + " of " + steps.length + " steps";
  }

  filters.hidden = false;
  search.addEventListener("input", update);
  route.addEventListener("change", update);
  risk.addEventListener("change", update);
  reset.addEventListener("click", () => {
    search.value = route.value = risk.value = "";
    update();
    search.focus();
  });
  update();
}
