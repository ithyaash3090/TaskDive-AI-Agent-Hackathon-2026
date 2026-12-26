// Keep the vector artwork at rest. Sample its own colors only on interaction.
const reduced = matchMedia("(prefers-reduced-motion: reduce)");

function illustration(art, img) {
  const box = art.getBoundingClientRect();
  const rect = img.getBoundingClientRect();
  const scale = Math.min(devicePixelRatio, 2);
  const source = document.createElement("canvas");
  const layer = document.createElement("canvas");
  layer.setAttribute("aria-hidden", "true");
  source.width = layer.width = Math.round(box.width * scale);
  source.height = layer.height = Math.round(box.height * scale);
  // Avoid a synchronous GPU readback on first hover. The visible layer
  // keeps its normal accelerated context for frame-by-frame rendering.
  const base = source.getContext("2d", { willReadFrequently: true });
  const ctx = layer.getContext("2d");
  if (!base || !ctx || !source.width || !source.height) return;

  base.scale(scale, scale);
  // Canvas stretches SVGs with only a viewBox. Match the centered 200×180
  // viewport shared by the three icons so they stay registered on hover.
  const fit = Math.min(rect.width / 200, rect.height / 180);
  base.drawImage(img, rect.left - box.left + rect.width / 2 - fit * 100,
    rect.top - box.top + rect.height / 2 - fit * 90, fit * 200, fit * 180);
  const { data } = base.getImageData(0, 0, source.width, source.height);
  const dots = [];
  const step = box.width < 150 ? 2 : 3;
  for (let y = 1; y < box.height; y += step) {
    for (let x = 1; x < box.width; x += step) {
      const i = (Math.floor(y * scale) * source.width + Math.floor(x * scale)) * 4;
      if (data[i + 3] < 32) continue;
      const color = "rgb(" + data[i] + " " + data[i + 1] + " " + data[i + 2] + ")";
      // Keep the same scattering pattern on re-entry, even after a resize.
      const noise = Math.sin(x * 12.9898 + y * 78.233) * 43758.5453;
      dots.push({ x, y, color, opacity: data[i + 3] / 255, seed: noise - Math.floor(noise) });
    }
  }
  if (!dots.length) return;

  const radius = Math.min(59, box.height * .37, box.width * .38);
  ctx.scale(scale, scale);
  function draw(cx, cy, power) {
    ctx.clearRect(0, 0, box.width, box.height);
    ctx.drawImage(source, 0, 0, box.width, box.height);
    // Feather the untouched edges into the cloud. Keep the card and text intact.
    const mask = ctx.createRadialGradient(cx, cy, 0, cx, cy, radius);
    mask.addColorStop(.42, "black");
    mask.addColorStop(1, "transparent");
    ctx.globalAlpha = power;
    ctx.globalCompositeOperation = "destination-out";
    ctx.fillStyle = mask;
    ctx.fillRect(cx - radius, cy - radius, radius * 2, radius * 2);
    ctx.globalCompositeOperation = "source-over";
    for (const dot of dots) {
      const dx = dot.x - cx, dy = dot.y - cy;
      const distance = Math.sqrt(dx * dx + dy * dy);
      if (distance >= radius) continue;
      const weight = 1 - distance / radius;
      const push = power * weight * radius * (.38 + 1.16 * dot.seed ** 2);
      const angle = Math.atan2(dy, dx) + .7 * Math.sin(dot.seed * 19) * power;
      ctx.globalAlpha = power * dot.opacity * Math.min(1, weight / .58);
      ctx.fillStyle = dot.color;
      ctx.beginPath();
      ctx.arc(dot.x + Math.cos(angle) * push, dot.y + Math.sin(angle) * push,
        step * (.29 + dot.seed * .29), 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.globalAlpha = 1;
  }
  return { layer, draw };
}

function attach(tile) {
  const art = tile.querySelector(".art");
  const img = art.querySelector("img");
  let field, frame, previous, x, y, targetX, targetY;
  let power = 0, velocity = 0, active = false;

  function reset() {
    cancelAnimationFrame(frame);
    field?.layer.remove();
    frame = power = velocity = 0;
    active = false;
    field = null;
  }

  function tick(now) {
    const dt = Math.min(32, Math.max(1, now - previous)) / 1000;
    previous = now;
    const follow = 1 - Math.exp(-32 * dt);
    x += (targetX - x) * follow;
    y += (targetY - y) * follow;
    // Critically damped spring, integrated exactly so refresh rate doesn't change the feel.
    const goal = active ? 1 : 0;
    const speed = active ? 23 : 17;
    const offset = power - goal;
    const impulse = velocity + speed * offset;
    const decay = Math.exp(-speed * dt);
    power = goal + (offset + impulse * dt) * decay;
    velocity = (velocity - speed * impulse * dt) * decay;
    if (!active && power < .004) return reset();
    field.draw(x, y, power);
    if (!field.layer.isConnected) art.append(field.layer);
    const settled = Math.abs(power - goal) < .004 && Math.hypot(targetX - x, targetY - y) < .1;
    frame = settled ? 0 : requestAnimationFrame(tick);
  }

  function animate() {
    if (frame) return;
    previous = performance.now();
    frame = requestAnimationFrame(tick);
  }

  function move(event) {
    if (reduced.matches || !img.naturalWidth || event.pointerType === "touch") return;
    const rect = art.getBoundingClientRect();
    targetX = event.clientX - rect.left;
    targetY = event.clientY - rect.top;
    if (!field) {
      field = illustration(art, img);
      if (!field) return;
      x = targetX;
      y = targetY;
    }
    active = true;
    animate();
  }

  function leave() {
    if (!field) return;
    active = false;
    animate();
  }

  tile.addEventListener("pointerenter", move);
  tile.addEventListener("pointermove", move);
  tile.addEventListener("pointerleave", leave);
  tile.addEventListener("pointercancel", leave);
  tile.addEventListener("click", reset);
  reduced.addEventListener("change", reset);
  window.addEventListener("blur", reset);
  document.addEventListener("visibilitychange", reset);
  window.addEventListener("resize", reset);
}

document.querySelectorAll(".tile").forEach(attach);
