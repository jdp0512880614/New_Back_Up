// The brain: a glass cortex with nerve fibres running through it, and a site on it for each agent.
// Signals only run when told to, so everything that lights up is something an agent really did.
// The shape comes from brain.bin, which tools/make_brain.py grows.

const LEVEL = 6;
const SITES = 8;
const FIBRES = 3400;
const STEPS = 24; // points along a fibre
const CAMERA = 4.2;
const calm = matchMedia("(prefers-reduced-motion: reduce)");

// Where each agent sits on the brain (front, up; the front faces left) and which side its label goes.
const SLOTS = [
  { at: [0.02, 0.66], side: "top" }, // lead
  { at: [0.62, 0.32], side: "left", row: -0.62 },
  { at: [-0.62, 0.36], side: "right", row: -0.62 },
  { at: [0.82, 0.0], side: "left", row: 0.0 },
  { at: [-0.84, 0.04], side: "right", row: 0.0 },
  { at: [0.42, -0.36], side: "left", row: 0.62 },
  { at: [-0.3, -0.16], side: "right", row: 0.62 },
  { at: [0.12, 0.1], side: "bottom" }, // reviewer
];

let seed = 7;
const random = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);
const spread = (k) => (random() + random() + random() - 1.5) * k;
const plus = (a, b, k = 1) => [a[0] + b[0] * k, a[1] + b[1] * k, a[2] + b[2] * k];
const apart = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);

// --- shape ---

// The triangles of a subdivided icosahedron, numbered exactly as sphere() in make_brain.py numbers them.
function triangles(level) {
  let faces = [0, 11, 5, 0, 5, 1, 0, 1, 7, 0, 7, 10, 0, 10, 11, 1, 5, 9, 5, 11, 4, 11, 10, 2, 10, 7, 6, 7, 1, 8,
    3, 9, 4, 3, 4, 2, 3, 2, 6, 3, 6, 8, 3, 8, 9, 4, 9, 5, 2, 4, 11, 6, 2, 10, 8, 6, 7, 9, 8, 1], count = 12;
  for (let l = 0; l < level; l++) {
    const middle = new Map(), split = new Uint32Array(faces.length * 4), size = count;
    let n = 0;
    const between = (a, b) => {
      const key = a < b ? a * size + b : b * size + a;
      let m = middle.get(key);
      if (m === undefined) middle.set(key, (m = count++));
      return m;
    };
    for (let i = 0; i < faces.length; i += 3) {
      const a = faces[i], b = faces[i + 1], c = faces[i + 2], x = between(a, b), y = between(b, c), z = between(c, a);
      split.set([a, x, z, b, y, x, c, z, y, x, y, z], n);
      n += 12;
    }
    faces = split;
  }
  return { faces, count };
}

function shape(raw) {
  const { faces, count } = triangles(LEVEL), parts = raw.length / 4 / count;
  const data = new Float32Array((raw.length / 4) * 7); // position, normal, height
  const index = new Uint32Array(faces.length * parts);
  for (let v = 0; v < raw.length / 4; v++) {
    for (let k = 0; k < 3; k++) data[v * 7 + k] = raw[v * 4 + k] / 16000;
    data[v * 7 + 6] = raw[v * 4 + 3] / 16000;
  }
  for (let part = 0; part < parts; part++) {
    const mirrored = part === 1; // its triangles wind the other way
    for (let i = 0; i < faces.length; i += 3) {
      const at = part * faces.length + i;
      index[at] = faces[i] + part * count;
      index[at + 1] = faces[i + (mirrored ? 2 : 1)] + part * count;
      index[at + 2] = faces[i + (mirrored ? 1 : 2)] + part * count;
    }
  }
  for (let i = 0; i < index.length; i += 3) {
    const a = index[i] * 7, b = index[i + 1] * 7, c = index[i + 2] * 7;
    const ux = data[b] - data[a], uy = data[b + 1] - data[a + 1], uz = data[b + 2] - data[a + 2];
    const vx = data[c] - data[a], vy = data[c + 1] - data[a + 1], vz = data[c + 2] - data[a + 2];
    const nx = uy * vz - uz * vy, ny = uz * vx - ux * vz, nz = ux * vy - uy * vx;
    for (const v of [a, b, c]) { data[v + 3] += nx; data[v + 4] += ny; data[v + 5] += nz; }
  }
  for (let v = 0; v < data.length; v += 7) {
    const l = Math.hypot(data[v + 3], data[v + 4], data[v + 5]) || 1;
    data[v + 3] /= l; data[v + 4] /= l; data[v + 5] /= l;
  }
  return { data, index, count };
}

function curve(points, t) {
  const n = points.length - 1, i = Math.min(n - 1, Math.floor(t * n)), u = t * n - i;
  const p = (k) => points[Math.max(0, Math.min(n, k))], [a, b, c, d] = [p(i - 1), p(i), p(i + 1), p(i + 2)];
  return [0, 1, 2].map((k) => 0.5 * (2 * b[k] + (c[k] - a[k]) * u + (2 * a[k] - 5 * b[k] + 4 * c[k] - d[k]) * u * u + (3 * b[k] - a[k] - 3 * c[k] + d[k]) * u ** 3));
}

// Fibres join one fold to another, cross between the halves, or gather into the brain stem.
// Each point: position, how far along, the sites at both ends, brightness, a random number.
function fibres({ data, count }, sites) {
  const out = new Float32Array(FIBRES * STEPS * 8);
  const crown = (part) => {
    for (;;) {
      const v = (Math.floor(random() * count) + part * count) * 7;
      if (data[v + 6] > 0.7 && Math.abs(data[v]) > 0.07) return { p: [data[v], data[v + 1], data[v + 2]], n: [data[v + 3], data[v + 4], data[v + 5]] };
    }
  };
  const nearest = (p) => {
    let best = -1, far = 0.34;
    sites.forEach((s, i) => { const d = apart(p, s.home); if (d < far) { far = d; best = i; } });
    return best;
  };
  for (let f = 0; f < FIBRES; f++) {
    const half = random() < 0.68 ? 0 : 1, side = half ? -1 : 1, a = crown(half), kind = random();
    let path, end = null, fade = 0;
    if (kind < 0.62) {
      let b = crown(half), tries = 0;
      const want = random() < 0.5 ? [0.2, 0.55] : [0.6, 1.7];
      while (tries++ < 30 && (apart(a.p, b.p) < want[0] || apart(a.p, b.p) > want[1])) b = crown(half);
      const d = apart(a.p, b.p), mid = plus(a.p, b.p).map((v) => v / 2);
      const core = [side * 0.24, 0.06, mid[2] * 0.8], pull = Math.min(0.75, d * 0.62);
      path = [plus(a.p, a.n, -0.02), plus(a.p, a.n, -0.05 - d * 0.14), mid.map((v, k) => v + (core[k] - v) * pull + spread(0.05)), plus(b.p, b.n, -0.05 - d * 0.14), plus(b.p, b.n, -0.02)];
      end = b;
    } else if (kind < 0.76) {
      const b = crown(1 - half), z = Math.max(-0.42, Math.min(0.4, (a.p[2] + b.p[2]) * 0.4)), y = 0.14 - z * z * 0.5;
      path = [plus(a.p, a.n, -0.02), plus(a.p, a.n, -0.16), [side * 0.13, y + spread(0.03), z], [-side * 0.13, y + spread(0.03), z], plus(b.p, b.n, -0.16), plus(b.p, b.n, -0.02)];
      end = b;
    } else {
      const leaf = kind > 0.95 ? crown(2) : null, from = leaf || a;
      const s = leaf ? Math.sign(leaf.p[0]) || 1 : side, w = spread(0.055), q = spread(0.05);
      path = leaf
        ? [plus(from.p, from.n, -0.01), [from.p[0] * 0.6, -0.45 + (from.p[1] + 0.45) * 0.45, from.p[2] * 0.7 - 0.13], [s * 0.08 + w, -0.47 + q, -0.27 + q]]
        : [plus(from.p, from.n, -0.02), plus(from.p, from.n, -0.2), [s * 0.15 + w, 0.03, from.p[2] * 0.22 + q], [s * 0.07 + w, -0.3, -0.12 + q]];
      path.push([s * 0.045 + w * 0.9, -0.62, -0.23 + q * 0.9], [s * 0.035 + w * 0.7, -0.98, -0.32 + q * 0.7]);
      fade = 1;
    }
    const sa = kind > 0.95 ? -1 : nearest(a.p), sb = end ? nearest(end.p) : -1, tone = (0.45 + random() ** 3 * 1.6) * (fade ? 0.42 : 1), r = random();
    for (let i = 0; i < STEPS; i++) {
      const t = i / (STEPS - 1);
      out.set([...curve(path, t), t, sa, sb, tone * (fade ? 1 - Math.max(0, (t - 0.66) / 0.34) ** 1.3 : 1), r], (f * STEPS + i) * 8);
    }
  }
  return out;
}

// --- shaders ---

// GLSL leaves pow() of a negative number and smoothstep() with its edges reversed undefined, and real cards return
// "not a number", which the glow then spreads into black blocks. So: bell() for squares, max(0.) inside every pow().
const SAFE = "vec3 safe(vec3 c) { return any(isnan(c)) || any(isinf(c)) ? vec3(0.) : clamp(c, 0., 64.); }";
const VIEW = `
float bell(float x) { return exp(-x * x); }
uniform mat3 turn; uniform vec4 lens; // scale, centre
vec4 look(vec3 p, out vec3 v) {
  v = turn * p;
  return vec4(v.xy * lens.xy * ${CAMERA.toFixed(1)} / (${CAMERA.toFixed(1)} - v.z) + lens.zw, -v.z * .4, 1.);
}`;

const GLASS_V = `#version 300 es
layout(location=0) in vec3 position; layout(location=1) in vec3 normal; layout(location=2) in float height;
${VIEW}
uniform vec4 sites[${SITES}]; uniform float fired[${SITES}];
out vec3 at, n; out float h, hot;
void main() {
  gl_Position = look(position, at);
  n = turn * normal; h = height; hot = 0.;
  for (int i = 0; i < ${SITES}; i++) {
    float d = distance(position, sites[i].xyz), age = fired[i];
    hot += sites[i].w * .7 * exp(-d * d * 40.) + exp(-d * d * 60.) * exp(-age * 2.2) * .7
         + .5 * bell((d - age * .8) * 14.) * exp(-age * 2.4);
  }
}`;
const GLASS_F = `#version 300 es
precision highp float;
in vec3 at, n; in float h, hot; uniform float solid; out vec4 pixel;
float box(vec3 r, vec3 to, float inner, float outer) { return smoothstep(outer, inner, dot(r, normalize(to))); }
void main() {
  vec3 N = normalize(n), V = normalize(vec3(0., 0., ${CAMERA.toFixed(1)}) - at), R = reflect(-V, N);
  float facing = max(dot(N, V), 0.), rim = pow(max(1. - facing, 0.), 3.2);
  float open = mix(.1, 1., smoothstep(.05, .85, h)); // little light reaches the grooves
  // Three studio lights: a wide one above, a tall strip behind on the right, a dim floor bounce.
  float key = box(R, vec3(-.45, .85, .55), 1., .45), strip = box(R, vec3(.95, .25, -.12), .96, .7);
  float soft = max(0., dot(N, normalize(vec3(-.5, .8, .45))) * .6 + .4);
  float back = max(0., dot(N, normalize(vec3(.85, .3, -.35))));
  vec3 color = vec3(.03, .042, .064) * soft * soft * 1.05;
  color += vec3(.72, .84, 1.) * key * key * (.15 + .5 * rim);
  color += vec3(.45, .68, 1.) * strip * (.13 + 1.3 * rim);
  color += vec3(.42, .6, .95) * (rim * .2 + back * back * .1);
  color *= open;
  // Signals light the tissue from inside, so the thin floor of each groove glows most.
  float glow = min(hot, 2.);
  color = mix(color, color * vec3(1.3, .75, .6), min(glow, 1.));
  color += vec3(1., .2, .045) * glow * (.1 + .62 * pow(max(1. - h, 0.), 1.4) + .2 * rim);
  float cover = mix(.6, .95, rim) * mix(.8, 1., open);
  pixel = vec4(color, cover) * solid;
}`;

const FIBRE_V = `#version 300 es
layout(location=0) in vec4 from; layout(location=1) in vec4 extra; layout(location=2) in vec4 to; layout(location=3) in vec4 extra2;
${VIEW}
uniform vec4 sites[${SITES}]; uniform float fired[${SITES}];
uniform vec2 pixels; uniform float width, time, form, message; // message: how far a message has travelled, or -1
out vec3 color; out float across;
vec2 signal(float site, float t) { // (spike, steady flow) from the site at the t = 0 end
  if (site < 0.) return vec2(0.);
  int i = int(site); float age = fired[i];
  float spike = bell((t - age * .75) * 9.) * exp(-age * .9) * 1.1 + .35 * exp(-age * 3.) * exp(-t * 6.);
  float flow = pow(max(.5 + .5 * sin(t * 9. - time * 2.6 + extra.w * 6.283), 0.), 14.) * exp(-t * 1.6);
  return vec2(spike, sites[i].w * (flow * .75 + .1 * exp(-t * 3.)));
}
void main() {
  vec3 va, vb;
  vec4 a = look(from.xyz, va), b = look(to.xyz, vb);
  vec2 dir = (b.xy - a.xy) * pixels; dir /= max(length(dir), 1e-4);
  float end = float(gl_VertexID & 1), side = float(gl_VertexID >> 1) * 2. - 1.;
  float t = mix(from.w, to.w, end), depth = mix(va.z, vb.z, end);
  float lit = 0., hot = 0.;
  if (message < 0.) {
    vec2 s = signal(extra.x, t) + signal(extra.y, 1. - t);
    hot = min(s.x + s.y, 1.6) * clamp(extra.z * 1.6, 0., 1.);
    lit = extra.z * .04 * smoothstep(-1.1, .75, depth) * smoothstep(0., .08, form * 1.25 - t);
  } else {
    float behind = message - t;
    hot = extra.z * step(0., behind) * (exp(-behind * 5.) * 1. + exp(-behind * 40.) * 3.) * (1. - smoothstep(1., 1.45, message));
  }
  float thick = width * (1. + min(hot, 2.) * .45);
  float fine = min(1., thick); // thinner than a pixel becomes fainter instead
  thick = max(thick, 1.) + 1.;
  vec4 p = mix(a, b, end);
  p.xy += vec2(-dir.y, dir.x) * side * thick / pixels;
  gl_Position = to.w < from.w ? vec4(2., 2., 2., 1.) : p; // the join between two fibres is not drawn
  across = side * thick;
  color = (vec3(.46, .7, 1.) * lit + mix(vec3(1., .17, .035), vec3(1., .5, .26), clamp(hot * .8 - .7, 0., 1.)) * hot * .42) * fine;
}`;
const FIBRE_F = `#version 300 es
precision highp float; in vec3 color; in float across; uniform float width; out vec4 pixel;
void main() { pixel = vec4(color * (1. - smoothstep(max(width, 1.) - .6, max(width, 1.) + .9, abs(across))), 0.); }`;

const SCREEN_V = `#version 300 es
out vec2 uv; void main() { uv = vec2(gl_VertexID & 1, gl_VertexID >> 1) * 2.; gl_Position = vec4(uv * 2. - 1., 0., 1.); }`;
const DOWN_F = `#version 300 es
precision highp float; in vec2 uv; uniform sampler2D map; uniform vec2 texel; uniform float cut; out vec4 pixel;
${SAFE}
void main() {
  vec3 c = vec3(0.);
  for (int x = -1; x <= 1; x += 2) for (int y = -1; y <= 1; y += 2) c += safe(texture(map, uv + texel * vec2(x, y)).rgb);
  c *= .25;
  float top = max(c.r, max(c.g, c.b));
  pixel = vec4(c * (cut > 0. ? smoothstep(cut * .4, cut * 2.5, top) : 1.), 1.);
}`;
const UP_F = `#version 300 es
precision highp float; in vec2 uv; uniform sampler2D map; uniform vec2 texel; out vec4 pixel;
void main() {
  vec3 c = texture(map, uv).rgb * 4.;
  for (int x = -1; x <= 1; x++) for (int y = -1; y <= 1; y++) c += texture(map, uv + texel * vec2(x, y)).rgb * (x == 0 || y == 0 ? 2. : 1.);
  pixel = vec4(c / 20., 1.);
}`;
const FINISH_F = `#version 300 es
precision highp float; in vec2 uv; uniform sampler2D map, bloom; uniform vec4 room; uniform float glow; out vec4 pixel;
${SAFE}
void main() {
  vec4 scene = texture(map, uv);
  if (isnan(scene.a)) scene = vec4(0.);
  vec2 d = (uv - room.xy) / room.zw; // in brain radii
  vec3 wall = mix(vec3(.0046, .0060, .0090), vec3(.017, .023, .035), exp(-dot(d, d) * .42));
  vec3 c = wall * (1. - clamp(scene.a, 0., 1.)) + safe(scene.rgb) + texture(bloom, uv).rgb * glow;
  c = (c * (2.51 * c + .03)) / (c * (2.43 * c + .59) + .14);
  c = pow(clamp(c, 0., 1.), vec3(1. / 2.2));
  float grain = fract(52.9829189 * fract(dot(gl_FragCoord.xy, vec2(.06711056, .00583715))));
  pixel = vec4(c + (grain - .5) / 255., 1.); // breaks up banding in the dark gradients
}`;

function program(gl, vertex, fragment) {
  const p = gl.createProgram();
  for (const [kind, source] of [[gl.VERTEX_SHADER, vertex], [gl.FRAGMENT_SHADER, fragment]]) {
    const shader = gl.createShader(kind);
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(shader) || "shader failed");
    gl.attachShader(p, shader);
  }
  gl.linkProgram(p);
  if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p) || "shader failed");
  const at = {};
  for (let i = 0; i < gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS); i++) {
    const name = gl.getActiveUniform(p, i).name.replace("[0]", "");
    at[name] = gl.getUniformLocation(p, name);
  }
  return { p, at };
}

// What to give up when the graphics card cannot keep up. Never sharpness below one pixel per CSS pixel.
const TIERS = [
  { scale: 4, fibres: 1, rest: 0 },
  { scale: 1.5, fibres: 1, rest: 0 },
  { scale: 1, fibres: 0.7, rest: 0 },
  { scale: 1, fibres: 0.45, rest: 1 / 30 },
  { scale: 1, fibres: 0.35, rest: 1 / 12 },
];

export class Brain {
  // field: the element whose box the brain should fill. The canvases cover the whole window.
  constructor(canvas, wires, labels, field) {
    Object.assign(this, { canvas, wires, labels, field });
    this.pen = wires.getContext("2d");
    this.sites = SLOTS.map((slot) => ({ ...slot, home: [0.5, slot.at[1], slot.at[0]], heat: 0, goal: 0, fired: 99, agent: null }));
    this.messages = [];
    this.time = this.dragX = this.dragY = this.tier = 0;
    this.gaps = [];
    this.form = calm.matches ? 1 : 0;
    this.last = performance.now();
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
    this.load();
    requestAnimationFrame((t) => this.frame(t));
  }

  async load() {
    try {
      const response = await fetch("/brain.bin");
      this.body = shape(new Int16Array(await response.arrayBuffer()));
      this.settle();
      this.strands = fibres(this.body, this.sites);
      this.start();
    } catch (error) {
      console.error("The brain could not be drawn:", error); // labels, traces and panels still work
      this.gl = null;
    }
  }

  // Put each site on the crown nearest to its slot, on the half that faces the viewer.
  settle() {
    const { data, count } = this.body;
    for (const site of this.sites) {
      let best = Infinity;
      for (let v = 0; v < count * 7; v += 7) {
        if (data[v + 3] < 0.15 && site.side !== "top") continue;
        const d = (data[v + 2] - site.at[0]) ** 2 + (data[v + 1] - site.at[1]) ** 2 + (1 - data[v + 6]) * 0.03;
        if (d < best) { best = d; site.home = [data[v], data[v + 1], data[v + 2]]; }
      }
    }
  }

  start() {
    const gl = this.canvas.getContext("webgl2", { alpha: false, antialias: false, depth: false, powerPreference: "high-performance" });
    if (!gl) return;
    this.float = !!(gl.getExtension("EXT_color_buffer_float") || gl.getExtension("EXT_color_buffer_half_float"));
    const info = gl.getExtension("WEBGL_debug_renderer_info");
    if (info && /swiftshader|llvmpipe|basic render|software/i.test(gl.getParameter(info.UNMASKED_RENDERER_WEBGL))) this.tier = 4;
    this.glass = program(gl, GLASS_V, GLASS_F);
    this.fibre = program(gl, FIBRE_V, FIBRE_F);
    this.down = program(gl, SCREEN_V, DOWN_F);
    this.up = program(gl, SCREEN_V, UP_F);
    this.finish = program(gl, SCREEN_V, FINISH_F);
    this.solidShape = gl.createVertexArray();
    gl.bindVertexArray(this.solidShape);
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ARRAY_BUFFER, this.body.data, gl.STATIC_DRAW);
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, this.body.index, gl.STATIC_DRAW);
    [[0, 3, 0], [1, 3, 12], [2, 1, 24]].forEach(([i, n, offset]) => {
      gl.enableVertexAttribArray(i);
      gl.vertexAttribPointer(i, n, gl.FLOAT, false, 28, offset);
    });
    this.empty = gl.createVertexArray();
    this.gl = gl;
    this.bundle = this.upload(this.strands);
    for (const m of this.messages) m.lines = null;
    this.targets = null;
  }

  // Lines as one stretched rectangle per pair of neighbouring points.
  upload(points) {
    const gl = this.gl, lines = { array: gl.createVertexArray(), buffer: gl.createBuffer(), count: points.length / 8 - 1 };
    gl.bindVertexArray(lines.array);
    gl.bindBuffer(gl.ARRAY_BUFFER, lines.buffer);
    gl.bufferData(gl.ARRAY_BUFFER, points, gl.STATIC_DRAW);
    for (let i = 0; i < 4; i++) {
      gl.enableVertexAttribArray(i);
      gl.vertexAttribPointer(i, 4, gl.FLOAT, false, 32, i * 16);
      gl.vertexAttribDivisor(i, 1);
    }
    return lines;
  }

  // Buffers the size of the canvas: a smoothed-edge HDR scene, then smaller and smaller copies for the glow.
  resize(w, h) {
    const gl = this.gl, format = this.float ? gl.RGBA16F : gl.RGBA8, old = this.targets;
    if (old) {
      for (const t of [old.scene, ...old.glow]) { gl.deleteTexture(t.map); gl.deleteFramebuffer(t.frame); }
      for (const b of [old.color, old.depth]) gl.deleteRenderbuffer(b);
      gl.deleteFramebuffer(old.smooth);
    }
    const target = (tw, th) => {
      const map = gl.createTexture(), frame = gl.createFramebuffer();
      gl.bindTexture(gl.TEXTURE_2D, map);
      gl.texStorage2D(gl.TEXTURE_2D, 1, format, tw, th);
      for (const f of [gl.TEXTURE_MIN_FILTER, gl.TEXTURE_MAG_FILTER]) gl.texParameteri(gl.TEXTURE_2D, f, gl.LINEAR);
      for (const wrap of [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T]) gl.texParameteri(gl.TEXTURE_2D, wrap, gl.CLAMP_TO_EDGE);
      gl.bindFramebuffer(gl.FRAMEBUFFER, frame);
      gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, map, 0);
      return { map, frame, w: tw, h: th };
    };
    const most = gl.getInternalformatParameter(gl.RENDERBUFFER, format, gl.SAMPLES)?.[0] || 0;
    const samples = Math.min(most, w * h > 5e6 ? 2 : 4), smooth = gl.createFramebuffer();
    gl.bindFramebuffer(gl.FRAMEBUFFER, smooth);
    const layer = (kind, slot) => {
      const b = gl.createRenderbuffer();
      gl.bindRenderbuffer(gl.RENDERBUFFER, b);
      gl.renderbufferStorageMultisample(gl.RENDERBUFFER, samples, kind, w, h);
      gl.framebufferRenderbuffer(gl.FRAMEBUFFER, slot, gl.RENDERBUFFER, b);
      return b;
    };
    const color = layer(format, gl.COLOR_ATTACHMENT0), depth = layer(gl.DEPTH_COMPONENT24, gl.DEPTH_ATTACHMENT);
    const glow = [];
    // Half the height of the window or 700 lines, whichever is less, then five halvings.
    for (let i = 0, k = Math.min(0.5, 700 / h); i < 6; i++, k /= 2) glow.push(target(Math.max(2, Math.round(w * k)), Math.max(2, Math.round(h * k))));
    this.targets = { w, h, smooth, color, depth, scene: target(w, h), glow };
  }

  // --- what the app calls ---

  clear() {
    for (const site of this.sites) {
      site.element?.remove();
      Object.assign(site, { agent: null, element: null, goal: 0 });
    }
    this.messages.forEach((m) => this.drop(m));
    this.messages = [];
  }

  add(name, element) {
    const free = this.sites.slice(1, 7).find((s) => !s.agent);
    const site = name === "lead" ? this.sites[0] : name === "reviewer" ? this.sites[7] : free;
    if (!site) return;
    Object.assign(site, { agent: name, element, grown: calm.matches ? 1 : 0 });
    element.classList.add(site.side);
    this.labels.append(element);
  }

  find(name) { return this.sites.find((s) => s.agent === name); }
  busy(name, on) { const s = this.find(name); if (s) s.goal = on ? 0.6 : 0; }
  fire(name) { const s = this.find(name); if (s) s.fired = 0; }
  send(from, to) {
    const a = this.find(from), b = this.find(to);
    if (!a || !b || a === b || !this.body) return this.fire(to);
    if (this.messages.length > 11) this.drop(this.messages.shift());
    this.messages.push({ a, b, t: 0, lines: null });
  }
  drop(message) {
    if (!message.lines || !this.gl) return;
    this.gl.deleteBuffer(message.lines.buffer);
    this.gl.deleteVertexArray(message.lines.array);
  }

  // A message runs through the brain along its own bundle of fibres.
  tract({ a, b }) {
    const strands = 34, steps = 56, out = new Float32Array(strands * steps * 8), d = apart(a.home, b.home);
    for (let s = 0; s < strands; s++) {
      const loose = 0.035 + 0.05 * d, wander = () => [spread(loose), spread(loose), spread(loose)];
      const inward = (p, k) => plus([p[0] * (1 - k), p[1] * (1 - k * 0.6), p[2] * (1 - k * 0.35)], wander());
      const path = [plus(a.home, wander(), 0.35), inward(a.home, 0.25), inward(plus(a.home, b.home).map((v) => v / 2), 0.3), inward(b.home, 0.25), plus(b.home, wander(), 0.35)];
      const tone = 0.15 + random() ** 2 * 0.75;
      for (let i = 0; i < steps; i++) out.set([...curve(path, i / (steps - 1)), i / (steps - 1), -1, -1, tone, random()], (s * steps + i) * 8);
    }
    return this.upload(out);
  }

  // --- drawing ---

  frame(now) {
    requestAnimationFrame((t) => this.frame(t));
    const gap = (now - this.last) / 1000;
    if (gap < TIERS[this.tier].rest) return;
    this.last = now;
    const dt = Math.min(gap, 0.1);
    this.time += dt;
    const width = innerWidth, height = innerHeight, dpr = devicePixelRatio || 1, box = this.field.getBoundingClientRect();
    if (!width || !height || !box.width) return;
    if (this.gl) {
      this.adapt(gap, dpr);
      this.form = Math.min(1, this.form + dt / 3);
    }

    const rem = parseFloat(getComputedStyle(document.documentElement).fontSize);
    const home = document.body.dataset.view === "home", small = width <= 820;
    const flanked = this.sites.some((s) => s.agent && s.row !== undefined), label = small ? 4 * rem : 13 * rem;
    const goal = home ? { r: Math.min(width * 0.36, height * 0.385), x: width / 2, y: height * 0.335 } : {
      r: Math.min(flanked ? Math.max(box.width / 4, (box.width - 2 * label) / 2.3) : box.width / 2.35, (box.height - (small ? 3.5 : 7.5) * rem) / 1.85),
      x: box.left + box.width / 2, y: box.top + box.height * 0.5 - (small ? 0 : 0.5 * rem),
    };
    const ease = this.eye && !calm.matches ? 1 - Math.exp(-dt * 4) : 1;
    this.eye ||= { ...goal };
    for (const k of ["r", "x", "y"]) this.eye[k] += (goal[k] - this.eye[k]) * ease;
    const { r: R, x: cx, y: cy } = this.eye;

    if (!this.grab) { this.dragX *= Math.exp(-dt * 0.5); this.dragY *= Math.exp(-dt * 0.5); }
    // Seen from the side, swaying a little, so the sites always stay in front.
    const sway = calm.matches ? 0 : Math.sin(this.time * 0.2) * 0.22;
    const yaw = -Math.PI / 2 + 0.42 + sway + this.dragX, pitch = 0.24 + (calm.matches ? 0 : Math.sin(this.time * 0.13) * 0.05) + this.dragY;
    const c = Math.cos(yaw), s = Math.sin(yaw), cp = Math.cos(pitch), sp = Math.sin(pitch);
    const turn = (p) => {
      const x = c * p[0] + s * p[2], z = -s * p[0] + c * p[2];
      return [x, cp * p[1] - sp * z, sp * p[1] + cp * z];
    };
    for (const site of this.sites) {
      site.heat += (site.goal - site.heat) * (1 - Math.exp(-dt * 3));
      site.fired += dt;
    }
    this.messages = this.messages.filter((m) => {
      m.t += dt / 1.15;
      if (m.t >= 1 && !m.landed) { m.landed = true; m.b.fired = 0; }
      if (m.t < 1.45 && m.a.agent && m.b.agent) return true;
      this.drop(m);
      return false;
    });
    if (this.gl) this.paint({ width, height, dpr, turn, R, cx, cy });
    const place = (p) => {
      const v = turn(p), k = CAMERA / (CAMERA - v[2]);
      return [cx + v[0] * R * k, cy - v[1] * R * k];
    };
    this.lines(place, { width, height, dpr, dt, rem, small, box, R, cx, cy });
  }

  paint({ width, height, dpr, turn, R, cx, cy }) {
    const gl = this.gl, tier = TIERS[this.tier];
    let scale = Math.min(dpr, tier.scale);
    scale = Math.min(scale, Math.sqrt(8.4e6 / (width * height)));
    const w = Math.round(width * scale), h = Math.round(height * scale);
    if (this.canvas.width !== w || this.canvas.height !== h) Object.assign(this.canvas, { width: w, height: h });
    if (this.targets?.w !== w || this.targets?.h !== h) this.resize(w, h);
    const { smooth, scene, glow } = this.targets;
    const lens = [(R * 2) / width, (R * 2) / height, (cx / width) * 2 - 1, 1 - (cy / height) * 2];
    const axes = [...turn([1, 0, 0]), ...turn([0, 1, 0]), ...turn([0, 0, 1])];
    const use = ({ p, at }) => {
      gl.useProgram(p);
      gl.uniformMatrix3fv(at.turn, false, axes);
      gl.uniform4fv(at.lens, lens);
      gl.uniform4fv(at.sites, this.sites.flatMap((x) => [...x.home, x.heat]));
      gl.uniform1fv(at.fired, this.sites.map((x) => x.fired));
      return at;
    };

    gl.bindFramebuffer(gl.FRAMEBUFFER, smooth);
    gl.viewport(0, 0, w, h);
    gl.depthMask(true);
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    gl.enable(gl.BLEND);

    const wide = Math.max(0.55, (R * scale) / 620);
    const strands = (lines, count, message) => {
      const at = use(this.fibre);
      gl.uniform2f(at.pixels, w / 2, h / 2);
      gl.uniform1f(at.width, message < 0 ? wide : wide * 1.25);
      gl.uniform1f(at.time, calm.matches ? 0 : this.time);
      gl.uniform1f(at.form, this.form);
      gl.uniform1f(at.message, message);
      gl.bindVertexArray(lines.array);
      gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, count);
    };
    gl.disable(gl.DEPTH_TEST);
    gl.blendFunc(gl.ONE, gl.ONE);
    strands(this.bundle, Math.floor(FIBRES * tier.fibres) * STEPS - 1, -1);

    // Only the nearest layer of glass: depth first, then colour where the depth matches.
    const at = use(this.glass);
    gl.uniform1f(at.solid, Math.max(0, Math.min(1, this.form * 2.2 - 1.2)));
    gl.bindVertexArray(this.solidShape);
    gl.enable(gl.DEPTH_TEST);
    gl.depthFunc(gl.LEQUAL);
    gl.colorMask(false, false, false, false);
    gl.drawElements(gl.TRIANGLES, this.body.index.length, gl.UNSIGNED_INT, 0);
    gl.colorMask(true, true, true, true);
    gl.depthMask(false);
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    gl.drawElements(gl.TRIANGLES, this.body.index.length, gl.UNSIGNED_INT, 0);

    gl.disable(gl.DEPTH_TEST);
    gl.blendFunc(gl.ONE, gl.ONE);
    for (const m of this.messages) {
      m.lines ||= this.tract(m);
      strands(m.lines, m.lines.count, m.t);
    }

    gl.bindFramebuffer(gl.READ_FRAMEBUFFER, smooth);
    gl.bindFramebuffer(gl.DRAW_FRAMEBUFFER, scene.frame);
    gl.blitFramebuffer(0, 0, w, h, 0, 0, w, h, gl.COLOR_BUFFER_BIT, gl.NEAREST);
    gl.disable(gl.BLEND);
    gl.bindVertexArray(this.empty);
    const pass = (from, to, { p, at }, cut) => {
      gl.bindFramebuffer(gl.FRAMEBUFFER, to.frame);
      gl.viewport(0, 0, to.w, to.h);
      gl.useProgram(p);
      gl.bindTexture(gl.TEXTURE_2D, from.map);
      gl.uniform2f(at.texel, 1 / from.w, 1 / from.h);
      if (at.cut) gl.uniform1f(at.cut, cut);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    };
    gl.activeTexture(gl.TEXTURE0);
    glow.forEach((to, i) => pass(i ? glow[i - 1] : scene, to, this.down, i ? 0 : 0.22));
    gl.enable(gl.BLEND);
    for (let i = glow.length - 1; i > 0; i--) pass(glow[i], glow[i - 1], this.up);
    gl.disable(gl.BLEND);

    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    gl.viewport(0, 0, w, h);
    gl.useProgram(this.finish.p);
    gl.bindTexture(gl.TEXTURE_2D, scene.map);
    gl.activeTexture(gl.TEXTURE1);
    gl.bindTexture(gl.TEXTURE_2D, glow[0].map);
    gl.uniform1i(this.finish.at.map, 0);
    gl.uniform1i(this.finish.at.bloom, 1);
    gl.uniform4f(this.finish.at.room, cx / width, 1 - cy / height, R / width, R / height);
    gl.uniform1f(this.finish.at.glow, 0.3);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    gl.activeTexture(gl.TEXTURE0);
  }

  // The thread from each site to its label.
  lines(place, { width, height, dpr, dt, rem, small, box, R, cx, cy }) {
    const w = Math.round(width * dpr), h = Math.round(height * dpr), pen = this.pen, unit = rem / 16;
    if (this.wires.width !== w || this.wires.height !== h) Object.assign(this.wires, { width: w, height: h });
    pen.setTransform(dpr, 0, 0, dpr, 0, 0);
    pen.clearRect(0, 0, width, height);
    for (const site of this.sites) {
      if (!site.agent) continue;
      site.grown = Math.min(1, site.grown + dt * 1.2);
      const [x, y] = place(site.home), e = site.element, gap = 12 * unit, ew = e.offsetWidth, eh = e.offsetHeight;
      const clampX = (v) => Math.max(box.left + 0.75 * rem, Math.min(box.right - ew - 0.75 * rem, v));
      let lx, ly, ex, ey; // where the thread ends, and the label's corner
      if (site.row === undefined) {
        const up = site.side === "top";
        lx = cx + (up ? 0 : R * 0.12);
        ly = up ? Math.max(box.top + eh + 0.75 * rem, cy - R * 0.92) : Math.min(box.bottom - eh - 0.5 * rem, cy + R * 0.98);
        ex = clampX(lx - ew / 2);
        ey = up ? ly - eh - gap * 0.6 : ly + gap * 0.6;
      } else {
        const left = site.side === "left";
        ex = clampX(left ? cx - R * 1.1 - gap - ew : cx + R * 1.1 + gap);
        lx = left ? ex + ew + gap : ex - gap;
        ly = cy + site.row * R * (small ? 0.85 : 0.95);
        ey = ly - 0.8 * rem;
      }
      e.style.transform = `translate(${Math.round(ex)}px, ${Math.round(ey)}px)`;
      e.style.opacity = site.grown;

      const reach = 1 - (1 - site.grown) ** 3, hot = Math.min(1, Math.max(site.heat * 1.2, Math.exp(-site.fired * 1.6)));
      const upright = site.row === undefined, mx = upright ? lx : lx + (x - lx) * 0.62, my = upright ? ly + (y - ly) * 0.62 : ly;
      const shade = pen.createLinearGradient(lx, ly, x, y), ink = hot > 0.05 ? "255,122,74" : "190,208,235";
      shade.addColorStop(0, `rgba(${ink},${0.22 + hot * 0.25})`);
      shade.addColorStop(1, `rgba(${ink},${0.6 + hot * 0.4})`);
      pen.strokeStyle = shade;
      pen.lineWidth = Math.max(1, unit);
      pen.beginPath();
      pen.moveTo(lx, ly);
      for (let i = 1; i <= 28; i++) {
        const t = (i / 28) * reach, u = 1 - t;
        pen.lineTo(u * u * lx + 2 * u * t * mx + t * t * x, u * u * ly + 2 * u * t * my + t * t * y);
      }
      pen.stroke();
      if (reach < 0.97) continue;
      pen.fillStyle = hot > 0.05 ? "#fff1ea" : "#dbe6f6";
      pen.beginPath();
      pen.arc(x, y, 2.3 * unit, 0, 7);
      pen.fill();
      pen.strokeStyle = `rgba(${ink},${0.35 + hot * 0.5})`;
      pen.beginPath();
      pen.arc(x, y, (6 + hot * 2) * unit, 0, 7);
      pen.stroke();
    }
  }

  // Judge by the typical frame over a couple of seconds, so one hiccup while loading changes nothing.
  adapt(gap, dpr) {
    if (gap > 0.6 || document.hidden || this.form < 1) { this.gaps = []; return; }
    this.gaps.push(gap);
    if (this.gaps.length < 70) return;
    const usual = this.gaps.sort((a, b) => a - b)[35];
    this.gaps = [];
    if (usual < Math.max(0.024, TIERS[this.tier].rest * 1.6) || this.tier === TIERS.length - 1) return;
    this.tier += this.tier === 0 && dpr <= 1.5 ? 2 : 1; // the first step only helps on dense screens
  }
}
