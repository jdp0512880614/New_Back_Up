// The brain: a WebGL point cloud with a site for each agent. A site fires only when told to,
// so everything that lights up on screen is something an agent really did.

const POINTS = 210000;
const STRIDE = 8;
const LIFT = 0.1;
const SITES = 8;
const calm = matchMedia("(prefers-reduced-motion: reduce)");

// Where each agent's thread enters (front, up; the front faces left) and where its label floats, in brain radii.
const SLOTS = [
  { at: [0.1, 0.78], label: [0, -1.12], side: "middle" }, // lead
  { at: [0.62, 0.42], label: [-1.3, -0.72], side: "left" },
  { at: [-0.62, 0.46], label: [1.3, -0.72], side: "right" },
  { at: [0.8, 0.05], label: [-1.45, -0.05], side: "left" },
  { at: [-0.84, 0.05], label: [1.45, -0.05], side: "right" },
  { at: [0.42, -0.42], label: [-1.3, 0.62], side: "left" },
  { at: [-0.5, -0.25], label: [1.3, 0.62], side: "right" },
  { at: [-0.05, -0.3], label: [0, 1.02], side: "middle" }, // reviewer
];

let seed = 7;
const random = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);

const lattice = Float32Array.from({ length: 4096 }, () => random() * 2 - 1);
function noise(x, y, z) {
  const xi = Math.floor(x), yi = Math.floor(y), zi = Math.floor(z);
  const s = (t) => t * t * (3 - 2 * t);
  const u = s(x - xi), v = s(y - yi), w = s(z - zi);
  const g = (a, b, c) => lattice[((xi + a) & 15) | (((yi + b) & 15) << 4) | (((zi + c) & 15) << 8)];
  const mix = (a, b, t) => a + (b - a) * t;
  return mix(
    mix(mix(g(0, 0, 0), g(1, 0, 0), u), mix(g(0, 1, 0), g(1, 1, 0), u), v),
    mix(mix(g(0, 0, 1), g(1, 0, 1), u), mix(g(0, 1, 1), g(1, 1, 1), u), v), w);
}

// z runs back to front, y up, x across. Returns the smooth surface in direction (dx, dy, dz).
function cortex(dx, dy, dz) {
  const front = Math.max(0, dz), low = Math.max(0, -dy);
  let x = dx * 0.72 * (1 - 0.16 * front * front);
  let y = dy * (dy > 0 ? 0.74 : 0.56 - 0.16 * front);
  let z = dz * (1 + 0.04 * dy);
  const temporal = Math.exp(-((dz - 0.3) ** 2) * 7) * low * Math.min(1, Math.abs(dx) * 2.2);
  y -= temporal * 0.2;
  z += temporal * 0.1;
  x *= 1 + temporal * 0.12;
  return [x, y, z];
}

// 0 on the crown of a fold, 1 at the bottom of a groove.
function groove(x, y, z) {
  const side = x < 0 ? 31 : 0; // the hemispheres are not mirror images
  const wx = noise(x * 2.6 + 5 + side, y * 2.6, z * 2.6), wy = noise(x * 2.6 + side, y * 2.6 + 9, z * 2.6);
  const wz = noise(x * 2.6 + side, y * 2.6, z * 2.6 + 4);
  const X = (x + wx * 0.3) * 6.4 + 40 + side, Y = (y + wy * 0.3) * 6.4 + 40, Z = (z + wz * 0.3) * 6.4 + 40;
  const fold = noise(X, Y, Z), e = 0.05;
  // Divided by its slope this is a distance, which keeps every groove about the same width.
  const slope = Math.hypot(noise(X + e, Y, Z) - fold, noise(X, Y + e, Z) - fold, noise(X, Y, Z + e) - fold) / e;
  let g = Math.exp(-((fold / (slope + 0.12) / 0.105) ** 2));
  if (Math.abs(x) > 0.2) { // the long fissure above the temporal lobe
    const line = -0.2 - (z - 0.55) * 0.34;
    const along = Math.min(1, Math.max(0, (z + 0.3) * 6)) * Math.min(1, Math.max(0, (0.86 - z) * 6));
    g = Math.max(g, along * Math.exp(-(((y - line) / 0.035) ** 2)));
  }
  return Math.max(g, Math.exp(-((x / 0.035) ** 2)) * Math.min(1, Math.max(0, y * 4 + 0.6)));
}

function surface(dx, dy, dz) {
  const l = Math.hypot(dx, dy, dz), p = cortex(dx / l, dy / l, dz / l);
  const g = groove(p[0], p[1], p[2]), k = 1 - 0.085 * g;
  return [p[0] * k, p[1] * k, p[2] * k, g];
}

function cerebellum(dx, dy, dz) {
  const l = Math.hypot(dx, dy, dz);
  const y = dy / l, z = dz / l, ridge = 0.5 + 0.5 * Math.cos((y * 0.24 - z * 0.12) * 105);
  const k = 1 - 0.05 * (1 - ridge);
  return [(dx / l) * 0.5 * k, -0.5 + y * 0.23 * k, -0.56 + z * 0.33 * k, 1 - ridge];
}

function stem(dx, dy, dz) {
  const l = Math.hypot(dx, dz) || 1, t = (dy + 1) / 2, w = 0.1 + 0.035 * t;
  return [(dx / l) * w, -0.95 + t * 0.6, -0.27 + t * 0.12 + (dz / l) * w, 0];
}

function buildPoints() {
  const data = new Float32Array(POINTS * STRIDE); // position, normal, brightness, random
  let n = 0;
  while (n < POINTS) {
    const h = random() * 2 - 1, a = random() * Math.PI * 2, r = Math.sqrt(1 - h * h);
    const dx = r * Math.cos(a), dy = h, dz = r * Math.sin(a), pick = random();
    const shape = pick < 0.86 ? surface : pick < 0.975 ? cerebellum : stem;
    const p = shape(dx, dy, dz);
    if (random() < p[3] * 0.8) continue;
    if (shape === cerebellum && p[1] > -0.4) continue; // tucked under the cortex
    // The normal, from two neighbours on the folded surface, so light catches every ridge.
    const e = 0.012, ux = -Math.sin(a), uz = Math.cos(a);
    const q = shape(dx + ux * e, dy, dz + uz * e), o = shape(dx - h * Math.cos(a) * e, dy + r * e, dz - h * Math.sin(a) * e);
    const A = [q[0] - p[0], q[1] - p[1], q[2] - p[2]], B = [o[0] - p[0], o[1] - p[1], o[2] - p[2]];
    let N = [B[1] * A[2] - B[2] * A[1], B[2] * A[0] - B[0] * A[2], B[0] * A[1] - B[1] * A[0]];
    const size = Math.hypot(...N) || 1;
    const out = N[0] * dx + N[1] * dy + N[2] * dz < 0 ? -1 : 1;
    N = N.map((v) => (v / size) * out);
    const fade = shape === stem ? Math.min(1, Math.max(0, (p[1] + 0.95) * 2.2)) : 1;
    data.set([p[0], p[1] + LIFT, p[2], ...N, (1 - p[3] * 0.85) * fade, random()], n++ * STRIDE);
  }
  return data;
}

const VERTEX = `#version 300 es
layout(location=0) in vec3 position; layout(location=1) in vec3 normal; layout(location=2) in vec2 extra;
uniform mat3 turn; uniform vec2 scale; uniform float size, form, time;
uniform vec4 sites[${SITES}]; // position, heat
uniform float fired[${SITES}]; // seconds since it last fired
out vec3 color; out float alpha;
void main() {
  float glow = extra.x, rnd = extra.y;
  float fire = 0., warm = 0.;
  for (int i = 0; i < ${SITES}; i++) {
    float d = distance(position, sites[i].xyz);
    warm += sites[i].w * exp(-d * d * 26.);
    float age = fired[i];
    float ring = age * .85;
    fire += exp(-pow((d - ring) * 13., 2.)) * exp(-age * 2.1) + exp(-d * d * 70.) * exp(-age * 2.6);
  }
  float late = clamp(form * 1.7 - rnd * .7, 0., 1.);
  late = 1. - pow(1. - late, 4.);
  vec3 p = position * (1. + fire * .045);
  p = mix(p * (2.2 + rnd * 3.5) + vec3(0., 0., rnd - .5), p, late);
  vec3 v = turn * p;
  float persp = 3.6 / (3.6 - v.z);
  gl_Position = vec4(v.xy * scale * persp, 0., 1.);
  vec3 n = turn * normal;
  float facing = smoothstep(-.05, .4, dot(n, normalize(vec3(0., 0., 3.6) - v)));
  float key = max(0., dot(n, normalize(vec3(-.55, .75, .5))));
  float edge = pow(1. - abs(n.z), 3.) * max(0., n.x * .8 - n.y * .3);
  float light = facing * glow * (.07 + .8 * key * key + .3 * edge) + .012;
  gl_PointSize = size * persp * (.85 + .3 * rnd + fire * .9 + warm * .3);
  float hot = clamp(fire * 1.2 + warm * .8, 0., 1.);
  color = mix(vec3(.86, .89, .93), vec3(1., .27, .09), hot);
  color = mix(color, vec3(1., .62, .4), clamp(fire - 1., 0., 1.));
  alpha = (light * (.94 + .06 * sin(time * .9 + rnd * 40.)) * (1. - .45 * hot) + hot * facing * (.05 + .3 * glow)) * late;
}`;
const FRAGMENT = `#version 300 es
precision highp float; in vec3 color; in float alpha; out vec4 pixel;
void main() {
  float a = alpha * smoothstep(.5, .28, length(gl_PointCoord - .5));
  pixel = vec4(color * a, a);
}`;

function program(gl) {
  const p = gl.createProgram();
  for (const [kind, source] of [[gl.VERTEX_SHADER, VERTEX], [gl.FRAGMENT_SHADER, FRAGMENT]]) {
    const shader = gl.createShader(kind);
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    gl.attachShader(p, shader);
  }
  gl.linkProgram(p);
  if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p) || "shader failed");
  return p;
}

export class Brain {
  constructor(canvas, wires, labels) {
    Object.assign(this, { canvas, wires, labels });
    this.pen = wires.getContext("2d");
    this.sites = SLOTS.map((slot) => {
      const [f, u] = slot.at, a = Math.sqrt(Math.max(0, 1 - f * f - u * u));
      const p = cortex(a, u, f);
      return { ...slot, home: [p[0], p[1] + LIFT, p[2]], heat: 0, goal: 0, fired: 99, label: slot.label, agent: null };
    });
    this.pulses = [];
    this.yaw = this.pitch = this.dragX = this.dragY = 0;
    this.quality = 1;
    this.slow = 0;
    this.form = calm.matches ? 1 : 0;
    this.last = performance.now();
    this.time = 0;
    this.start();
    canvas.addEventListener("webglcontextlost", (e) => { e.preventDefault(); this.gl = null; });
    canvas.addEventListener("webglcontextrestored", () => this.start());
    canvas.addEventListener("pointerdown", (e) => { canvas.setPointerCapture(e.pointerId); this.grab = [e.clientX, e.clientY]; });
    canvas.addEventListener("pointermove", (e) => {
      if (!this.grab) return;
      this.dragX += (e.clientX - this.grab[0]) * 0.006;
      this.dragY = Math.max(-0.9, Math.min(0.9, this.dragY + (e.clientY - this.grab[1]) * 0.005));
      this.grab = [e.clientX, e.clientY];
    });
    for (const end of ["pointerup", "pointercancel"]) canvas.addEventListener(end, () => (this.grab = null));
    requestAnimationFrame((t) => this.frame(t));
  }

  start() {
    const gl = (this.gl = this.canvas.getContext("webgl2", { alpha: false, antialias: false, powerPreference: "high-performance" }));
    if (!gl) return; // the wires, labels and panels still work without it
    this.program = program(gl);
    gl.useProgram(this.program);
    this.at = Object.fromEntries(["turn", "scale", "size", "form", "time", "sites", "fired"].map((n) => [n, gl.getUniformLocation(this.program, n)]));
    this.points ||= buildPoints();
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ARRAY_BUFFER, this.points, gl.STATIC_DRAW);
    [[0, 3, 0], [1, 3, 12], [2, 2, 24]].forEach(([i, n, offset]) => {
      gl.enableVertexAttribArray(i);
      gl.vertexAttribPointer(i, n, gl.FLOAT, false, STRIDE * 4, offset);
    });
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE);
    gl.clearColor(0.031, 0.035, 0.043, 1);
  }

  // --- what the app calls ---

  clear() {
    for (const site of this.sites) {
      site.element?.remove();
      Object.assign(site, { agent: null, element: null, goal: 0 });
    }
    this.pulses = [];
  }

  add(name, element) {
    const free = this.sites.slice(1, 7).find((s) => !s.agent);
    const site = name === "lead" ? this.sites[0] : name === "reviewer" ? this.sites[7] : free;
    if (!site) return;
    site.agent = name;
    site.element = element;
    site.grown = calm.matches ? 1 : 0;
    element.classList.add(site.side);
    this.labels.append(element);
  }

  find(name) { return this.sites.find((s) => s.agent === name); }
  busy(name, on) { const s = this.find(name); if (s) s.goal = on ? 0.55 : 0; }
  fire(name) { const s = this.find(name); if (s) s.fired = 0; }
  send(from, to) {
    const a = this.find(from), b = this.find(to);
    if (a && b && a !== b) this.pulses.push({ a, b, t: 0 });
    else this.fire(to);
  }

  // --- drawing ---

  frame(now) {
    requestAnimationFrame((t) => this.frame(t));
    const gap = (now - this.last) / 1000, dt = Math.min(gap, 0.05);
    this.last = now;
    this.time += dt;
    this.adapt(gap);
    this.form = Math.min(1, this.form + dt / 2.6);

    const box = this.wires.getBoundingClientRect(), dpr = devicePixelRatio || 1;
    if (!box.width || !box.height) return;
    const w = Math.round(box.width * dpr), h = Math.round(box.height * dpr);
    if (this.wires.width !== w || this.wires.height !== h) Object.assign(this.wires, { width: w, height: h });
    const gw = Math.round(w * this.quality), gh = Math.round(h * this.quality);
    if (this.canvas.width !== gw || this.canvas.height !== gh) Object.assign(this.canvas, { width: gw, height: gh });

    const home = document.body.dataset.view === "home";
    const small = box.width < 700;
    const goal = home ? Math.min(box.width * 0.4, box.height * 0.34) : Math.min(box.width / 3.9, box.height / 2.8);
    this.radius = this.radius ? this.radius + (goal - this.radius) * Math.min(1, dt * 5) : goal;
    const R = this.radius, cx = box.width / 2, cy = home ? box.height * 0.34 : box.height * 0.5;
    if (!this.grab) { this.dragX *= 1 - dt * 0.5; this.dragY *= 1 - dt * 0.5; }
    // Seen from the side, swaying a little, so the threads always stay in front.
    const sway = calm.matches ? 0 : Math.sin(this.time * 0.22) * 0.3;
    const yaw = -Math.PI / 2 + 0.32 + sway + this.dragX, pitch = 0.16 + this.dragY;
    const c = Math.cos(yaw), s = Math.sin(yaw), cp = Math.cos(pitch), sp = Math.sin(pitch);
    const turn = (p) => {
      const x = c * p[0] + s * p[2], z = -s * p[0] + c * p[2];
      return [x, cp * p[1] - sp * z, sp * p[1] + cp * z];
    };
    for (const site of this.sites) {
      site.heat += (site.goal - site.heat) * Math.min(1, dt * 3);
      site.fired += dt;
    }

    if (this.gl) {
      const gl = this.gl;
      gl.viewport(0, 0, gw, gh);
      gl.clear(gl.COLOR_BUFFER_BIT);
      // Columns are the turned x, y and z axes.
      gl.uniformMatrix3fv(this.at.turn, false, [...turn([1, 0, 0]), ...turn([0, 1, 0]), ...turn([0, 0, 1])]);
      // Shift the centre by drawing into an offset viewport.
      gl.viewport(0, Math.round((box.height / 2 - cy) * dpr * this.quality), gw, gh);
      gl.uniform2f(this.at.scale, (R * 2) / box.width, (R * 2) / box.height);
      gl.uniform1f(this.at.size, Math.max(1.3, R * dpr * this.quality * 0.0062));
      gl.uniform1f(this.at.form, this.form);
      gl.uniform1f(this.at.time, calm.matches ? 0 : this.time);
      gl.uniform4fv(this.at.sites, this.sites.flatMap((x) => [...x.home, x.heat]));
      gl.uniform1fv(this.at.fired, this.sites.map((x) => x.fired));
      gl.drawArrays(gl.POINTS, 0, POINTS);
    }

    const place = (p) => {
      const v = turn(p), k = 3.6 / (3.6 - v[2]);
      return [cx + v[0] * R * k, cy - v[1] * R * k];
    };
    this.threads(place, { cx, cy, R, dt, dpr, small, box });
  }

  threads(place, { cx, cy, R, dt, dpr, small, box }) {
    const pen = this.pen, unit = Math.max(1, R / 330);
    pen.setTransform(dpr, 0, 0, dpr, 0, 0);
    pen.clearRect(0, 0, box.width, box.height);
    for (const site of this.sites) {
      if (!site.agent) continue;
      site.grown = Math.min(1, site.grown + dt * 1.4);
      const [x, y] = (site.now = place(site.home));
      const lx = cx + site.label[0] * R * (small ? 0.95 : 1), ly = cy + site.label[1] * R;
      const reach = 1 - (1 - site.grown) ** 3;
      const hot = Math.max(site.heat, Math.exp(-site.fired * 2));
      pen.strokeStyle = hot > 0.1 ? `rgba(255,120,76,${0.35 + hot * 0.5})` : "rgba(236,235,230,.34)";
      pen.lineWidth = unit;
      pen.beginPath();
      pen.moveTo(lx, ly);
      const mx = site.side === "middle" ? lx : (lx + x) / 2, my = site.side === "middle" ? (ly + y) / 2 : ly;
      for (let i = 1; i <= 24; i++) {
        const t = (i / 24) * reach, u = 1 - t;
        pen.lineTo(u * u * lx + 2 * u * t * mx + t * t * x, u * u * ly + 2 * u * t * my + t * t * y);
      }
      pen.stroke();
      if (reach > 0.95) {
        pen.fillStyle = hot > 0.1 ? "#ff5a2a" : "#ecebe6";
        pen.beginPath();
        pen.arc(x, y, unit * (2.6 + hot * 2.2), 0, 7);
        pen.fill();
      }
      const e = site.element, gap = 8 * unit;
      const ax = site.side === "left" ? lx - e.offsetWidth - gap : site.side === "right" ? lx + gap : lx - e.offsetWidth / 2;
      const ay = site.label[1] < -0.9 ? ly - e.offsetHeight - gap / 2 : site.label[1] > 0.9 ? ly + gap / 2 : ly - 11 * unit;
      const px = Math.max(8, Math.min(box.width - e.offsetWidth - 8, ax));
      const py = Math.max(4, Math.min(box.height - e.offsetHeight - 4, ay));
      e.style.transform = `translate(${px}px, ${py}px)`;
      e.style.opacity = site.grown;
    }

    // Messages: a spark along an arc between two sites.
    this.pulses = this.pulses.filter((p) => {
      p.t += dt / 1.1;
      if (!p.a.now || !p.b.now || !p.a.agent || !p.b.agent) return false;
      const [x0, y0] = p.a.now, [x1, y1] = p.b.now;
      const mx = (x0 + x1) / 2 + (y1 - y0) * 0.22, my = (y0 + y1) / 2 - Math.abs(x1 - x0) * 0.24 - R * 0.12;
      for (let i = 0; i < 26; i++) {
        const t = p.t - i * 0.011;
        if (t < 0 || t > 1) continue;
        const u = 1 - t;
        pen.fillStyle = i < 2 ? "#ffe3d6" : `rgba(255,90,42,${0.8 * (1 - i / 26)})`;
        pen.beginPath();
        pen.arc(u * u * x0 + 2 * u * t * mx + t * t * x1, u * u * y0 + 2 * u * t * my + t * t * y1, unit * 3.6 * (1 - i / 34), 0, 7);
        pen.fill();
      }
      if (p.t >= 1 && !p.landed) { p.landed = true; p.b.fired = 0; }
      return p.t < 1.3;
    });
  }

  // Full resolution unless the graphics card cannot keep up.
  adapt(gap) {
    if (gap > 0.5 || document.hidden) return;
    this.slow = this.slow * 0.96 + gap * 0.04;
    if (this.time > 3 && this.slow > 0.026 && this.quality > 0.5) {
      this.quality = Math.max(0.5, this.quality - 0.125);
      this.slow = 0.012;
    }
  }
}
