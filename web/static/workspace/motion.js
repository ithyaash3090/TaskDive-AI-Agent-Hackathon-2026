// All effects are driven by input. Never intercept a wheel or a touch scroll.
const quiet = matchMedia("(prefers-reduced-motion: reduce), (forced-colors: active)");
const panel = document.querySelector(".sculpture");
const stage = document.querySelector(".stage");
const tiles = document.querySelectorAll(".tile");
const iris = new Image();
iris.src = "/static/workspace/iris.webp";

function liquidReveal(canvas) {
  const g = canvas.getContext("2d");
  if (!g) return;
  // Solve a damped discrete wave equation at low resolution. Only the alpha
  // mask is upscaled, so the individual veins of the second flower stay sharp.
  const n = 128;
  const mask = document.createElement("canvas");
  mask.width = mask.height = n;
  const grid = mask.getContext("2d");
  if (!grid) return;
  const alpha = grid.createImageData(n, n);
  let field = new Float32Array(n * n), old = new Float32Array(n * n);
  let frame, last, accumulator = 0;
  let tx, ty, x, y, pressure = 0;

  function step() {
    let peak = 0;
    x += (tx - x) * .24;
    y += (ty - y) * .24;
    for (let j = 1; j < n - 1; j++) {
      for (let i = 1; i < n - 1; i++) {
        const k = j * n + i;
        const laplace = field[k - 1] + field[k + 1] + field[k - n] + field[k + n] - 4 * field[k];
        const d = (i - x) ** 2 + (j - y) ** 2;
        const force = pressure * Math.max(0, 1 - d / 160) ** 2;
        const value = .977 * field[k] + .87 * (field[k] - old[k]) + .32 * laplace + force;
        old[k] = value;
        peak = Math.max(peak, Math.abs(value));
        alpha.data[4 * k + 3] = Math.min(245, 420 * Math.abs(value) ** 1.45);
      }
    }
    [field, old] = [old, field];
    pressure *= .88;
    return peak;
  }
  function draw(now) {
    accumulator += Math.min(64, now - last);
    last = now;
    while (accumulator >= 1000 / 60) {
      accumulator -= 1000 / 60;
      if (step() < .006 && pressure < .001) return clear();
    }
    grid.putImageData(alpha, 0, 0);
    const w = canvas.width, h = canvas.height, s = Math.max(w, h);
    g.clearRect(0, 0, w, h);
    g.drawImage(mask, 0, 0, w, h);
    g.globalCompositeOperation = "source-in";
    g.drawImage(iris, (w - s) / 2, (h - s) / 2, s, s);
    g.globalCompositeOperation = "source-over";
    frame = requestAnimationFrame(draw);
  }
  function splash(event) {
    if (quiet.matches || !iris.naturalWidth) return;
    const box = panel.getBoundingClientRect();
    tx = n * (event.clientX - box.left) / box.width;
    ty = n * (event.clientY - box.top) / box.height;
    pressure = event.type === "pointerdown" ? .19 : .048;
    if (frame) return;
    x = tx;
    y = ty;
    canvas.width = Math.min(1100, panel.clientWidth * devicePixelRatio);
    canvas.height = Math.round(canvas.width * panel.clientHeight / panel.clientWidth);
    accumulator = 1000 / 60;
    last = performance.now();
    frame = requestAnimationFrame(draw);
  }
  function clear() {
    cancelAnimationFrame(frame);
    frame = pressure = 0;
    old.fill(0);
    field.fill(0);
    g.clearRect(0, 0, canvas.width, canvas.height);
  }
  panel.addEventListener("pointermove", splash);
  panel.addEventListener("pointerdown", splash);
  window.addEventListener("blur", clear);
  quiet.addEventListener("change", clear);
  document.addEventListener("visibilitychange", clear);
}

// Project slivers of the local artwork at successive depths around a vanishing
// point. Increasing scroll velocity lengthens the streaks and opens the tunnel.
const tunnel = document.querySelector("#tunnel");
const g = tunnel.getContext("2d");
const petals = new Image();
petals.src = "/static/workspace/cobalt.webp";
const media = [petals, iris, document.querySelector(".sculpture img")];
function fly(strength) {
  if (!g) return;
  const w = tunnel.clientWidth, h = tunnel.clientHeight;
  if (tunnel.width !== w || tunnel.height !== h) {
    tunnel.width = w;
    tunnel.height = h;
  }
  g.clearRect(0, 0, w, h);
  if (scrollY >= h + 76) return;
  g.save();
  g.translate(w * (w > 724 ? .72 : .5), h * .53);
  for (let i = 0; i < 176; i++) {
    const angle = i * 2.39996;
    const depth = (i * .0721 + scrollY / 760) % 1;
    const distance = .08 / (1.1 - depth);
    const u = w * Math.cos(angle) * distance;
    const v = h * Math.sin(angle) * distance;
    g.globalAlpha = strength * depth * .65;
    g.strokeStyle = ["#1558c9", "#9abbff", "#d4ff24"][i % 3];
    g.beginPath();
    g.moveTo(u, v);
    g.lineTo(u * (1 + strength), v * (1 + strength));
    g.stroke();
    const photo = media[i % 3];
    if (i % 8 || !photo.naturalWidth) continue;
    g.save();
    g.translate(u, v);
    g.rotate(angle);
    const size = 13 + distance * 100;
    g.drawImage(photo, 0, -size / 2, size * (1 + strength * 1.6), size);
    g.restore();
  }
  g.restore();
}

let lastY = scrollY, speed = 0, lastTime = 0, frame;
function coast(now) {
  const dt = Math.max(1, Math.min(50, now - lastTime));
  lastTime = now;
  const delta = scrollY - lastY;
  lastY = scrollY;
  speed = Math.max(-1, Math.min(1, speed * Math.exp(-dt / 115) + delta / 260));
  const strength = Math.abs(speed);
  if (strength < .004) return stop();
  stage.style.transform = `perspective(1050px) translate3d(0,${strength * 6}%,${-strength * 175}px) rotateX(${speed * 16}deg)`;
  fly(strength);
  // Taper the trailing edge of each card. The pointer target and the actual
  // scroll layout remain in place while the surface stretches back into view.
  for (const [i, tile] of tiles.entries()) {
    const pinch = speed * (1 - i * .12);
    tile.style.setProperty("--pinch", pinch * 17 + "%");
    tile.style.setProperty("--tilt", pinch * 31 + "deg");
  }
  frame = requestAnimationFrame(coast);
}
function stop() {
  cancelAnimationFrame(frame);
  frame = speed = 0;
  lastY = scrollY;
  stage.style.transform = "";
  g?.clearRect(0, 0, tunnel.width, tunnel.height);
  for (const tile of tiles) {
    tile.style.removeProperty("--pinch");
    tile.style.removeProperty("--tilt");
  }
}
window.addEventListener("scroll", () => {
  if (quiet.matches || frame) return;
  lastTime = performance.now();
  frame = requestAnimationFrame(coast);
});
quiet.addEventListener("change", stop);
window.addEventListener("blur", stop);
document.addEventListener("visibilitychange", stop);
liquidReveal(document.querySelector("#liquid"));
