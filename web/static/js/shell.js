/* TaskDive • Progressive enhancement for the responsive navigation shell */
(() => {
  const sidebar = document.querySelector(".app-sidebar");
  const toggle = document.querySelector(".nav-toggle");
  if (!sidebar || !toggle) return;

  const mq = window.matchMedia("(max-width: 960px)");
  const sync = () => {
    if (mq.matches) {
      const expanded = toggle.getAttribute("aria-expanded") === "true";
      sidebar.setAttribute("data-collapsed", expanded ? "false" : "true");
    } else {
      sidebar.removeAttribute("data-collapsed");
    }
  };

  toggle.addEventListener("click", () => {
    const next = toggle.getAttribute("aria-expanded") !== "true";
    toggle.setAttribute("aria-expanded", String(next));
    sync();
  });

  mq.addEventListener("change", sync);
  sync();
})();
