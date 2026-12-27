// One preference controls the canvas simulation, scroll effects and CSS motion.
// The operating system takes precedence over this browser's local setting.
const system = matchMedia("(prefers-reduced-motion: reduce), (forced-colors: active)");
const key = "taskdive.motion";
const button = document.querySelector("#effects");
let disabled = false;
try { disabled = localStorage.getItem(key) === "off"; } catch {}

export const still = new EventTarget();
function sync() {
  still.matches = system.matches || disabled;
  document.documentElement.toggleAttribute("data-still", still.matches);
  button.setAttribute("aria-pressed", String(!still.matches));
  still.dispatchEvent(new Event("change"));
}
button.onclick = () => {
  disabled = !disabled;
  try {
    if (disabled) localStorage.setItem(key, "off");
    else localStorage.removeItem(key);
  } catch {}
  sync();
};
system.addEventListener("change", sync);
window.addEventListener("storage", event => {
  if (event.key === key || event.key === null) {
    disabled = event.newValue === "off";
    sync();
  }
});
sync();
