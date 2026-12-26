/* TaskDive • Spotlight HUD visual state controller (zero-egress, local-only) */
(() => {
  const STATE_META = {
    listening: { label: "Listening", icon: "status-listening" },
    grounding: { label: "Grounding", icon: "status-grounding" },
    executing: { label: "Executing", icon: "status-executing" },
    interrupted: { label: "Interrupted", icon: "status-interrupted" },
  };

  function setState(hudEl, nextState) {
    if (!hudEl || !(nextState in STATE_META)) return false;
    const meta = STATE_META[nextState];
    hudEl.setAttribute("data-hud-state", nextState);

    const badge = hudEl.querySelector("[data-hud-badge]");
    if (badge) {
      badge.setAttribute("data-state", nextState);
      const labelEl = badge.querySelector("[data-hud-label]");
      if (labelEl) labelEl.textContent = meta.label;
      const iconEl = badge.querySelector("img.icon");
      if (iconEl) iconEl.src = `/static/assets/icons/${meta.icon}.svg`;
    }
    return true;
  }

  window.TaskDiveHud = Object.freeze({
    states: Object.keys(STATE_META),
    setState,
  });
})();
