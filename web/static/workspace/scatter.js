// Sample the enamel once, then project only the particles in motion.
const canvas = document.querySelector("#particles");
const image = document.querySelector(".sculpture img");
const ctx = canvas.getContext("2d");
const reduced = matchMedia("(prefers-reduced-motion: reduce), (forced-colors: active)");
const width = 1260, height = 1000, side = 660;
const left = (width - side) / 2, top = (height - side) / 2;
canvas.width = width;
canvas.height = height;
const count = 150000, radius = 182;
let cloud;

function sample() {
  const source = document.createElement("canvas");
  source.width = source.height = side;
  const g = source.getContext("2d", { willReadFrequently: true });
  if (!g) return;
  g.drawImage(image, 0, 0, side, side);
  const pixels = g.getImageData(0, 0, side, side);
  const rgba = new Uint32Array(pixels.data.buffer);
  const surface = [];
  for (let i = 0; i < rgba.length; i++) {
    if (pixels.data[4 * i + 3] > 160) surface.push(i);
  }
  if (!surface.length) return;

  const points = new Float32Array(count * 4);
  const colors = new Uint32Array(count);
  let seed = 341;
  const rand = () => (seed = seed * 16807 % 2147483647) / 2147483647;
  for (let i = 0; i < count; i++) {
    const index = surface[Math.floor(rand() * surface.length)];
    const u = index % side, v = Math.floor(index / side);
    // Distribute the samples through the depth of each beveled piece.
    const bevel = Math.min(1, (u + 1) / 85, (side - u) / 85);
    points[i * 4] = left + u;
    points[i * 4 + 1] = top + v;
    points[i * 4 + 2] = bevel * 54 - rand() ** 3 * 115;
    points[i * 4 + 3] = rand();
    colors[i] = rgba[index];
  }
  const buffer = ctx.createImageData(width, height);
  return { points, colors, pixels, buffer, ink: new Uint32Array(buffer.data.buffer) };
}

let x, y, targetX, targetY, frame, previous;
let power = 0, active = false;
const pieces = [
  { center: 335, speed: 12, offset: 0, velocity: 0 },
  { center: 610, speed: 15, offset: 0, velocity: 0 }
];

// Damped springs let successive clicks add momentum independently.
function advance(piece, dt) {
  const decay = 6, w = piece.speed;
  const a = piece.offset, b = (piece.velocity + decay * a) / w;
  const sin = Math.sin(w * dt), cos = Math.cos(w * dt);
  const scale = Math.exp(-decay * dt);
  piece.offset = scale * (a * cos + b * sin);
  piece.velocity = scale * w * (b * cos - a * sin) - decay * piece.offset;
  piece.sin = Math.sin(piece.offset * .006);
  piece.cos = Math.cos(piece.offset * .006);
}

function rest() {
  ctx.clearRect(0, 0, width, height);
  // Reuse the same raster even if the browser switches rendering backends.
  ctx.putImageData(cloud.pixels, left, top);
}

function paint(split) {
  const { points, colors, buffer, ink } = cloud;
  ink.fill(0);
  // Blend the stationary product back into the particle field as it settles.
  const burst = Math.min(1, split / 12);
  for (let i = 0; i < count; i++) {
    const u = points[4 * i], v = points[4 * i + 1], z = points[4 * i + 2];
    const dx = u - x, dy = v - y;
    const dist2 = dx * dx + dy * dy;
    if (!burst && dist2 > radius * radius) continue;
    const seed = points[4 * i + 3];
    const piece = pieces[v < 467 + .05 * (u - width / 2) ? 0 : 1];
    const localY = v - piece.center;
    const zoom = 960 / (960 - localY * piece.sin - z * burst);
    let px = width / 2 + (u - width / 2) * zoom;
    let py = piece.center + (localY * piece.cos - z * piece.sin) * zoom + piece.offset;
    if (dist2 < radius * radius) {
      const push = power * (radius - Math.sqrt(dist2)) * (.58 + 1.55 * seed ** 2);
      const angle = Math.atan2(dy, dx) + power * .72 * Math.sin(seed * 19);
      px += Math.cos(angle) * push;
      py += Math.sin(angle) * push;
    }
    if (px < 0 || py < 0 || px >= width - 2 || py >= height - 2) continue;
    const k = Math.floor(py) * width + Math.floor(px);
    // Cool highlights catch only on the outward-moving particles.
    const color = dist2 < radius * radius && seed > 1 - .16 * power ? 0xffffbb99 : colors[i];
    ink[k] = color;
    if (seed > .23) ink[k + 1] = ink[k + width] = ink[k + width + 1] = color;
  }
  ctx.putImageData(buffer, 0, 0);
  if (burst >= 1) return;
  ctx.globalCompositeOperation = "destination-over";
  ctx.globalAlpha = 1 - burst;
  // Clip a hole in the still image without erasing the flying particles.
  ctx.save();
  ctx.beginPath();
  ctx.rect(0, 0, width, height);
  ctx.moveTo(x + radius * Math.sqrt(power), y);
  ctx.arc(x, y, radius * Math.sqrt(power), 0, 2 * Math.PI);
  ctx.clip("evenodd");
  ctx.drawImage(image, left, top, side, side);
  ctx.restore();
  ctx.globalCompositeOperation = "source-over";
  ctx.globalAlpha = 1;
}

function tick(now) {
  const dt = Math.max(1, Math.min(50, now - previous)) / 1000;
  previous = now;
  const follow = 1 - Math.exp(-30 * dt);
  x += (targetX - x) * follow;
  y += (targetY - y) * follow;
  power += (Number(active) - power) * (1 - Math.exp(-(active ? 19 : 10) * dt));
  for (const piece of pieces) advance(piece, dt);
  const split = Math.max(...pieces.map(p => Math.hypot(p.offset, p.velocity / p.speed)));
  if (!active && split < .1 && power < .003) return reset();
  paint(split < .1 ? 0 : split);
  const idle = active && power > .997 && Math.hypot(x - targetX, y - targetY) < .2;
  frame = idle && split < .1 ? 0 : requestAnimationFrame(tick);
}
function animate() {
  if (frame) return;
  previous = performance.now();
  frame = requestAnimationFrame(tick);
}
function move(event) {
  if (!cloud || reduced.matches) return;
  const rect = canvas.getBoundingClientRect();
  targetX = (event.clientX - rect.left) * width / rect.width;
  targetY = (event.clientY - rect.top) * height / rect.height;
  if (!power) {
    x = targetX;
    y = targetY;
  }
  active = true;
  animate();
}
function leave() {
  if (!active) return;
  active = false;
  animate();
}
function reset() {
  cancelAnimationFrame(frame);
  frame = power = 0;
  active = false;
  for (const piece of pieces) piece.offset = piece.velocity = 0;
  if (cloud) rest();
}
function setup() {
  if (!ctx || !image.naturalWidth) return;
  if (!reduced.matches) cloud ??= sample();
  canvas.hidden = reduced.matches || !cloud;
  reset();
}
canvas.addEventListener("pointermove", move);
canvas.addEventListener("pointerdown", event => {
  if (!cloud || reduced.matches || event.button !== 0) return;
  move(event);
  pieces[0].velocity = Math.max(-1800, pieces[0].velocity - 1400);
  pieces[1].velocity = Math.min(2100, pieces[1].velocity + 1750);
});
canvas.addEventListener("pointerup", event => { if (event.pointerType === "touch") leave(); });
canvas.addEventListener("pointerleave", leave);
canvas.addEventListener("pointercancel", leave);
window.addEventListener("scroll", leave);
window.addEventListener("blur", reset);
window.addEventListener("resize", reset);
document.addEventListener("visibilitychange", reset);
reduced.addEventListener("change", setup);
image.addEventListener("load", setup);
setup();
