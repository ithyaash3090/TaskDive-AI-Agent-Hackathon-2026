// Follow accessibility changes immediately, including while the page is open.
export const still = matchMedia("(prefers-reduced-motion: reduce), (forced-colors: active)");
function sync() {
  document.documentElement.toggleAttribute("data-still", still.matches);
}
still.addEventListener("change", sync);
sync();
