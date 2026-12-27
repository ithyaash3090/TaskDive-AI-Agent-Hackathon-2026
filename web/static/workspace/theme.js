// Resolve the theme in the head, before the browser paints the workspace.
(() => {
  const key = "taskdive.theme";
  const dark = matchMedia("(prefers-color-scheme: dark)");
  let preference;

  function apply(value) {
    preference = value === "dark" || value === "light" ? value : "system";
    document.documentElement.dataset.theme = preference === "system"
      ? (dark.matches ? "dark" : "light") : preference;
    const radio = document.querySelector(`input[name="theme"][value="${preference}"]`);
    if (radio) radio.checked = true;
  }

  try {
    apply(localStorage.getItem(key));
  } catch {
    apply("system");
  }
  dark.addEventListener("change", () => {
    if (preference === "system") apply("system");
  });
  window.addEventListener("storage", event => {
    if (event.key === key || event.key === null) apply(event.newValue);
  });
  document.addEventListener("DOMContentLoaded", () => {
    apply(preference);
    document.querySelector(".themes")?.addEventListener("change", event => {
      apply(event.target.value);
      try {
        if (preference === "system") localStorage.removeItem(key);
        else localStorage.setItem(key, preference);
      } catch {
        // When the browser blocks storage the choice still lasts for this page.
      }
    });
  });
})();
