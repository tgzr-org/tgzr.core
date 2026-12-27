// Festive effects for a page (tgzr.libs.nice.tools.juice): one canvas over the whole window for the
// particles, and springs on page elements (bounce, wave). Nothing here takes a click.
//
// Drawing stays cheap: glows and stars are drawn once into small cached images, sparks are stroked in
// a few batches, and the motion follows real time (a slow frame skips ahead, it never stretches the
// effect), within a particle budget. With reduced motion (the system's, unless the page says
// otherwise) every effect is a short glow.

const MAX_PARTS = 1600;
const PAL = ["#FF5D73", "#FFB547", "#FFE066", "#4CD9A0", "#4C8DFF", "#B07CFF"];
const PAIRS = [["#FF5D73", "#FFC2CC"], ["#4C8DFF", "#BBD3FF"], ["#FFC94D", "#FFF1B8"], ["#4CD9A0", "#C2F5DF"], ["#B07CFF", "#E2D2FF"]];
const STARS = ["#FFE066", "#FFFFFF", "#FFC2CC", "#BBD3FF", "#C2F5DF"];
const rnd = (a, b) => a + Math.random() * (b - a);
const pick = (a) => a[(Math.random() * a.length) | 0];

function mix(hex, white, t) {
  const n = parseInt(hex.slice(1), 16), m = white ? 255 : 0;
  const f = (v) => Math.round(v + (m - v) * t);
  return `rgb(${f(n >> 16)},${f((n >> 8) & 255)},${f(n & 255)})`;
}

// A color and its light one, as in PAIRS.
const pair = (hex) => [hex, mix(hex, true, 0.6)];

const SPRITES = {};
function sprite(key, size, paint) {
  if (!SPRITES[key]) {
    const cv = document.createElement("canvas");
    cv.width = cv.height = size;
    paint(cv.getContext("2d"), size);
    SPRITES[key] = cv;
  }
  return SPRITES[key];
}
function glowSprite(rgb) {
  return sprite("glow" + rgb, 128, (g, n) => {
    const gr = g.createRadialGradient(n / 2, n / 2, 0, n / 2, n / 2, n / 2);
    gr.addColorStop(0, `rgba(${rgb},0.9)`);
    gr.addColorStop(1, `rgba(${rgb},0)`);
    g.fillStyle = gr;
    g.fillRect(0, 0, n, n);
  });
}
function starSprite(color) {
  return sprite("star" + color, 64, (g, n) => {
    g.translate(n / 2, n / 2);
    g.shadowColor = color;
    g.shadowBlur = 12;
    g.fillStyle = color;
    g.beginPath();
    for (let i = 0; i < 10; i++) {
      const r = i % 2 ? 7 : 16, a = -Math.PI / 2 + (i * Math.PI) / 5;
      if (i) g.lineTo(Math.cos(a) * r, Math.sin(a) * r);
      else g.moveTo(Math.cos(a) * r, Math.sin(a) * r);
    }
    g.closePath();
    g.fill();
    g.fill();
  });
}

function find(ref) {
  if (ref === null || ref === undefined) return null;
  if (typeof ref === "number") return getHtmlElement(ref);
  return document.querySelector(ref);
}
function findAll(ref) {
  if (Array.isArray(ref)) return ref.map(find).filter(Boolean);
  return Array.from(document.querySelectorAll(ref));
}
function center(el) {
  const r = el.getBoundingClientRect();
  return { x: r.left + r.width / 2, y: r.top + r.height / 2, r: { x: r.left, y: r.top, w: r.width, h: r.height } };
}

export default {
  template: `<span style="display: none"></span>`,
  props: { reduced: { type: Boolean, default: null } },
  mounted() {
    this.parts = [];
    this.sched = [];
    this.springs = new Map();
    this.raf = 0;
    this.last = 0;
    this.loop = () => this.frame();
    this.canvas = document.createElement("canvas");
    this.canvas.dataset.tgzrJuice = "";
    this.canvas.setAttribute("aria-hidden", "true");
    Object.assign(this.canvas.style, { position: "fixed", inset: "0", width: "100vw", height: "100vh", pointerEvents: "none", zIndex: "9000" });
    document.body.appendChild(this.canvas);
  },
  unmounted() {
    if (this.raf) cancelAnimationFrame(this.raf);
    for (const el of this.springs.keys()) el.style.transform = "";
    this.canvas?.remove();
  },
  methods: {
    // -- what Python calls ------------------------------------------------------------
    fireworks(rockets = 3) {
      if (this.calm(null)) return;
      const pals = PAIRS.slice().sort(() => Math.random() - 0.5);
      const spots = [[0.24, 0.42], [0.76, 0.36], [0.5, 0.28], [0.36, 0.22], [0.64, 0.46]];
      for (let i = 0; i < rockets; i++) {
        const [fx, fy] = spots[i % spots.length];
        this.later(i * 240, () => this.rocket(this.W * fx + rnd(-40, 40), this.H * fy + rnd(-25, 25), pals[i % pals.length]));
      }
    },
    poppers() {
      if (this.calm(null)) return;
      this.popper(60, this.H - 20, -Math.PI / 2 + 0.6, 1);
      this.later(160, () => this.popper(this.W - 60, this.H - 20, -Math.PI / 2 - 0.6, 1));
    },
    wave(origin, targets) {
      const o = find(origin);
      if (!o || this.calm(o)) return;
      const { x: cx, y: cy } = center(o);
      this.add({ k: "ring", x: cx, y: cy, life: 0.95, r: Math.hypot(this.W, this.H), c: "#FFFFFF", lw: 3, a: 0.3 });
      for (const el of findAll(targets)) {
        const { x, y, r } = center(el), d = Math.hypot(x - cx, y - cy), f = 1 - Math.min(0.55, d / 2200);
        this.later(d / 1.5, () => {
          const s = this.spring(el);
          s.vy -= 230 * f;
          s.vs += 2.2 * f;
          s.vq -= 3 * f;
          this.add({ k: "shine", r, life: 0.55 });
        });
      }
      this.later(520, () => this.stars(cx, cy, 16, 1, false));
    },
    burst(target, kind = "sparks", size = 1, colors = []) {
      const el = find(target);
      if (!el || this.calm(el)) return;
      const { x, y } = center(el);
      if (kind === "stars") this.stars(x, y, Math.round(7 * size), 0.55 * size, true, colors);
      else if (kind === "popper") this.popper(x, y, -Math.PI / 2 + rnd(-0.25, 0.25), 0.38 * size, colors);
      else this.explode(x, y, colors.length ? pair(pick(colors)) : pick(PAIRS), 0.3 * size);
    },
    bounce(target, strength = 1) {
      const el = find(target);
      if (!el || this.isReduced()) return;
      const s = this.spring(el);
      s.vq -= 6 * strength;
      s.vs += 3 * strength;
    },
    hop(target, strength = 1) {
      const el = find(target);
      if (!el || this.isReduced()) return;
      const s = this.spring(el);
      s.vy -= 120 * strength;
      s.vs += 0.5 * strength;
      this.add({ k: "shine", r: center(el).r, life: 0.5 });
    },
    squash(target, strength = 1) {
      const el = find(target);
      if (!el || this.isReduced()) return;
      this.spring(el).vq += 7 * strength;
    },

    // -- engine -----------------------------------------------------------------------
    isReduced() {
      return this.reduced === null ? window.matchMedia("(prefers-reduced-motion: reduce)").matches : this.reduced;
    },
    calm(el) {
      // With reduced motion: a short glow on the element (or the window's center) instead.
      if (!this.isReduced()) return false;
      this.size();
      const p = el ? center(el) : { x: this.W / 2, y: this.H / 2 };
      this.add({ k: "glow", x: p.x, y: p.y, life: 0.8, r: el ? 120 : 220 });
      return true;
    },
    size() {
      const W = window.innerWidth, H = window.innerHeight, d = Math.min(2, window.devicePixelRatio || 1);
      if (W !== this.W || H !== this.H || d !== this.d) {
        this.W = W; this.H = H; this.d = d;
        this.canvas.width = W * d;
        this.canvas.height = H * d;
      }
    },
    kick() {
      this.size();
      if (!this.raf) {
        this.last = performance.now();
        this.raf = requestAnimationFrame(this.loop);
      }
    },
    later(ms, fn) {
      this.sched.push({ at: performance.now() + ms, fn });
      this.kick();
    },
    add(p) {
      p.age = 0;
      if (p.k === "spark" && this.parts.length > MAX_PARTS) return p;
      this.parts.push(p);
      this.kick();
      return p;
    },
    spring(el) {
      let s = this.springs.get(el);
      if (!s) {
        s = { s: 1, vs: 0, q: 0, vq: 0, y: 0, vy: 0 };
        this.springs.set(el, s);
      }
      this.kick();
      return s;
    },
    frame() {
      const now = performance.now();
      let left = Math.min(0.1, (now - this.last) / 1000);
      this.last = now;
      this.size();
      const due = this.sched.filter((e) => e.at <= now);
      this.sched = this.sched.filter((e) => e.at > now);
      due.forEach((e) => e.fn());
      while (left > 1e-6) {
        const dt = Math.min(1 / 60, left);
        left -= dt;
        this.tick(dt);
      }
      for (const [el, s] of this.springs) {
        const e = Math.abs(s.s - 1) + Math.abs(s.q) + Math.abs(s.y) * 0.02 + (Math.abs(s.vs) + Math.abs(s.vq)) * 0.02 + Math.abs(s.vy) * 0.002;
        if (e < 0.002 || !el.isConnected) {
          el.style.transform = "";
          this.springs.delete(el);
        } else {
          el.style.transform = `translate3d(0,${s.y.toFixed(2)}px,0) scale(${(s.s * (1 + s.q)).toFixed(4)},${(s.s * (1 - s.q)).toFixed(4)})`;
        }
      }
      const c = this.canvas.getContext("2d");
      c.setTransform(this.d, 0, 0, this.d, 0, 0);
      c.clearRect(0, 0, this.W, this.H);
      this.drawSparks(c);
      for (const p of this.parts) if (p.k !== "spark") this.draw(c, p);
      c.globalAlpha = 1;
      c.globalCompositeOperation = "source-over";
      if (this.parts.length || this.sched.length || this.springs.size) this.raf = requestAnimationFrame(this.loop);
      else this.raf = 0;
    },
    tick(dt) {
      for (const s of this.springs.values()) {
        s.vs += (-320 * (s.s - 1) - 15 * s.vs) * dt; s.s += s.vs * dt;
        s.vq += (-420 * s.q - 13 * s.vq) * dt; s.q += s.vq * dt;
        s.vy += (-260 * s.y - 14 * s.vy) * dt; s.y += s.vy * dt;
      }
      const keep = [];
      for (const p of this.parts) {
        p.age += dt;
        if (this.step(p, dt) !== false && p.age < p.life) keep.push(p);
        else if (p.onDie) p.onDie(p);
      }
      this.parts = keep; // parts added during the loop were appended to the array it walks
    },
    step(p, dt) {
      if (p.k === "rocket") {
        p.vy += p.g * dt; p.x += p.vx * dt; p.y += p.vy * dt;
        p.trail = (p.trail || 0) + dt * 110;
        for (; p.trail >= 1; p.trail--) {
          this.add({ k: "spark", x: p.x, y: p.y, vx: rnd(-25, 25), vy: rnd(30, 90), life: rnd(0.25, 0.5), c: "#FFD9A0", sz: 1.5, drag: 2, g: 120 });
        }
        if (p.age >= p.t) { this.explode(p.x, p.y, p.pal, 1); return false; }
      } else if (p.k === "spark" || p.k === "shard" || p.k === "star" || p.k === "chip") {
        const dr = Math.exp(-p.drag * dt);
        p.vx *= dr; p.vy *= dr; p.vy += p.g * dt;
        if (p.flut) p.vx += Math.sin(p.age * p.fs + p.ph) * p.flut * dt;
        p.x += p.vx * dt; p.y += p.vy * dt;
        if (p.vr) p.rot += p.vr * dt;
        if (p.vf) p.f += p.vf * dt;
        if (p.k === "star") { p.vs += (-300 * (p.s - 1) - 12 * p.vs) * dt; p.s += p.vs * dt; }
      } else if (p.k === "ribbon") {
        const dr = Math.exp(-p.drag * dt);
        p.vx *= dr; p.vy *= dr; p.vy += p.g * dt;
        p.vx += Math.sin(p.age * p.fs + p.ph) * p.flut * dt;
        const h = p.pts[0];
        h.x += p.vx * dt; h.y += p.vy * dt; p.f += p.vf * dt;
        for (let i = 1; i < p.pts.length; i++) {
          const a = p.pts[i - 1], b = p.pts[i];
          b.y += 30 * dt;
          const dx = b.x - a.x, dy = b.y - a.y, d = Math.hypot(dx, dy) || 1;
          b.x = a.x + (dx / d) * p.seg; b.y = a.y + (dy / d) * p.seg;
        }
      }
    },

    // -- effects ----------------------------------------------------------------------
    explode(x, y, pal, k) {
      this.add({ k: "flash", x, y, life: 0.3, r: 100 * k });
      for (let i = 0, n = Math.round(120 * k); i < n; i++) {
        const a = Math.random() * Math.PI * 2, sp = (0.3 + 0.7 * Math.sqrt(Math.random())) * 400 * k;
        this.add({
          k: "spark", x, y, vx: Math.cos(a) * sp, vy: Math.sin(a) * sp, life: rnd(1.0, 1.8), c: i % 3 ? pal[0] : pal[1],
          sz: rnd(1.8, 2.8) * Math.max(0.75, k), drag: 1.7, g: 150, tw: true,
          onDie: Math.random() < 0.14 * k ? (p) => this.crackle(p.x, p.y) : null,
        });
      }
      for (let i = 0, n = Math.round(28 * k); i < n; i++) {
        const a = Math.random() * Math.PI * 2, sp = rnd(30, 150) * k;
        this.add({ k: "spark", x, y, vx: Math.cos(a) * sp, vy: Math.sin(a) * sp, life: rnd(0.4, 0.8), c: "#FFF6DD", sz: 2.4, drag: 2.5, g: 60 });
      }
    },
    crackle(x, y) {
      for (let i = 0; i < 7; i++) {
        const a = Math.random() * Math.PI * 2, sp = rnd(60, 150);
        this.add({ k: "spark", x, y, vx: Math.cos(a) * sp, vy: Math.sin(a) * sp, life: rnd(0.15, 0.3), c: "#FFFFFF", sz: 1.3, drag: 3, g: 40 });
      }
    },
    rocket(tx, ty, pal) {
      const x0 = tx + rnd(-90, 90), y0 = this.H + 10, T = rnd(0.62, 0.78), vy = (2 * (ty - y0)) / T;
      this.add({ k: "rocket", x: x0, y: y0, vx: (tx - x0) / T, vy, g: -vy / T, t: T, life: 5, pal });
    },
    popper(x, y, ang, k, colors = []) {
      this.add({ k: "flash", x, y, life: 0.22, r: 80 * k });
      for (let i = 0, n = Math.round(26 * k); i < n; i++) {
        const a = ang + rnd(-0.32, 0.32), sp = rnd(900, 1500) * k, pr = colors.length ? pair(pick(colors)) : pick(PAIRS), pts = [];
        for (let j = 0; j < 10; j++) pts.push({ x: x - Math.cos(a) * j * 6 * k, y: y - Math.sin(a) * j * 6 * k });
        this.add({
          k: "ribbon", pts, vx: Math.cos(a) * sp, vy: Math.sin(a) * sp, seg: 7 * k, w: rnd(6, 9) * k, c: pr[0], c2: mix(pr[0], false, 0.35),
          drag: rnd(1.9, 2.6), g: 240, flut: rnd(120, 260), fs: rnd(4, 8), ph: rnd(0, 6), f: rnd(0, 6), vf: rnd(6, 12), life: rnd(2.8, 3.8),
        });
      }
      for (let i = 0, n = Math.round(55 * k); i < n; i++) {
        const a = ang + rnd(-0.45, 0.45), sp = rnd(600, 1400) * k, col = pick(colors.length ? colors : PAL);
        this.add({
          k: "chip", x, y, vx: Math.cos(a) * sp, vy: Math.sin(a) * sp, w: rnd(7, 11) * k, h: rnd(4, 6) * k, c: col, c2: mix(col, false, 0.3),
          rot: rnd(0, 6), vr: rnd(-10, 10), f: rnd(0, 6), vf: rnd(8, 16), drag: rnd(2.4, 3.2), g: 320, flut: rnd(60, 160), fs: rnd(3, 7),
          ph: rnd(0, 6), life: rnd(2.6, 3.6),
        });
      }
    },
    stars(x, y, n, k, round, colors = []) {
      for (let i = 0; i < n; i++) {
        const a = round ? Math.random() * Math.PI * 2 : rnd(0.12, 0.88) * Math.PI, sp = rnd(260, 620) * k;
        this.add({
          k: "star", x, y, vx: Math.cos(a) * sp, vy: Math.sin(a) * sp, sz: rnd(7, 13) * Math.max(0.6, k), c: pick(colors.length ? colors : STARS),
          rot: rnd(0, 6), vr: rnd(-6, 6), s: 0, vs: 14, drag: 2.2, g: 260, life: rnd(1.2, 1.9),
        });
      }
    },

    // -- drawing ----------------------------------------------------------------------
    drawSparks(c) {
      const groups = new Map();
      for (const p of this.parts) {
        if (p.k !== "spark") continue;
        const t = Math.min(1, p.age / p.life);
        let a = 1 - t * t;
        if (p.tw && t > 0.55 && Math.random() < 0.45) a *= 0.25;
        const ab = Math.round(a * 5) / 5;
        if (ab <= 0) continue;
        const key = `${p.c}|${ab}|${p.sz > 2 ? 2.4 : 1.5}`;
        if (!groups.has(key)) groups.set(key, []);
        groups.get(key).push(p);
      }
      c.globalCompositeOperation = "lighter";
      c.lineCap = "round";
      for (const [key, ps] of groups) {
        const [col, a, w] = key.split("|");
        c.globalAlpha = +a;
        c.strokeStyle = col;
        c.lineWidth = +w;
        c.beginPath();
        for (const p of ps) {
          c.moveTo(p.x - p.vx * 0.03, p.y - p.vy * 0.03);
          c.lineTo(p.x, p.y);
        }
        c.stroke();
      }
    },
    draw(c, p) {
      const t = Math.min(1, p.age / p.life);
      if (p.k === "rocket") {
        c.globalCompositeOperation = "lighter"; c.globalAlpha = 1; c.fillStyle = "#FFF3D6";
        c.beginPath(); c.arc(p.x, p.y, 2.8, 0, 7); c.fill();
      } else if (p.k === "flash" || p.k === "glow") {
        const glow = p.k === "glow", rad = glow ? p.r : p.r * (0.6 + t);
        c.globalCompositeOperation = "lighter";
        c.globalAlpha = glow ? Math.sin(Math.PI * t) * 0.8 : 1 - t;
        c.drawImage(glowSprite(glow ? "255,214,120" : "255,250,235"), p.x - rad, p.y - rad, rad * 2, rad * 2);
      } else if (p.k === "ring") {
        const e = 1 - Math.pow(1 - t, 3);
        c.globalCompositeOperation = "lighter"; c.globalAlpha = (p.a || 0.6) * (1 - t);
        c.strokeStyle = p.c; c.lineWidth = (p.lw || 2) * (1 - t) + 0.5;
        c.beginPath(); c.arc(p.x, p.y, Math.max(0.1, p.r * e), 0, 7); c.stroke();
      } else if (p.k === "shine") {
        const r = p.r, bx = r.x - r.w * 0.6 + r.w * 2.2 * t;
        c.save(); c.globalCompositeOperation = "lighter"; c.globalAlpha = 1;
        c.beginPath();
        if (c.roundRect) c.roundRect(r.x, r.y, r.w, r.h, 12); else c.rect(r.x, r.y, r.w, r.h);
        c.clip();
        const g = c.createLinearGradient(bx - 70, r.y, bx + 70, r.y + r.h * 0.5);
        g.addColorStop(0, "rgba(255,255,255,0)"); g.addColorStop(0.5, "rgba(255,255,255,0.3)"); g.addColorStop(1, "rgba(255,255,255,0)");
        c.fillStyle = g; c.fillRect(r.x, r.y, r.w, r.h); c.restore();
      } else if (p.k === "ribbon") {
        const P = p.pts, n = P.length;
        c.globalCompositeOperation = "source-over"; c.globalAlpha = t > 0.8 ? (1 - t) / 0.2 : 1;
        for (let i = 0; i < n - 1; i++) {
          const A = P[i], B = P[i + 1], dx = B.x - A.x, dy = B.y - A.y, d = Math.hypot(dx, dy) || 1, nx = -dy / d, ny = dx / d;
          const t1 = Math.cos(p.f + i * 0.55), t2 = Math.cos(p.f + (i + 1) * 0.55);
          const w1 = (p.w * (0.2 + 0.8 * Math.abs(t1)) * (1 - i / (n * 1.5))) / 2;
          const w2 = (p.w * (0.2 + 0.8 * Math.abs(t2)) * (1 - (i + 1) / (n * 1.5))) / 2;
          c.fillStyle = t1 > 0 ? p.c : p.c2;
          c.beginPath();
          c.moveTo(A.x + nx * w1, A.y + ny * w1); c.lineTo(B.x + nx * w2, B.y + ny * w2);
          c.lineTo(B.x - nx * w2, B.y - ny * w2); c.lineTo(A.x - nx * w1, A.y - ny * w1);
          c.closePath(); c.fill();
        }
      } else if (p.k === "chip") {
        const a = t > 0.8 ? (1 - t) / 0.2 : 1, cf = Math.cos(p.f), sy = Math.abs(cf) < 0.08 ? (cf < 0 ? -0.08 : 0.08) : cf;
        c.save(); c.globalCompositeOperation = "source-over"; c.globalAlpha = a;
        c.translate(p.x, p.y); c.rotate(p.rot); c.scale(1, sy);
        c.fillStyle = cf > 0 ? p.c : p.c2; c.fillRect(-p.w / 2, -p.h / 2, p.w, p.h);
        const gl = Math.pow(Math.max(0, Math.sin(p.f * 0.5 + p.rot)), 12);
        if (gl > 0.02) { c.globalAlpha = a * gl; c.fillStyle = "#FFFFFF"; c.fillRect(-p.w / 2, -p.h / 2, p.w, p.h); }
        c.restore();
      } else if (p.k === "star") {
        let a = 1 - Math.pow(t, 3);
        if (t > 0.5 && Math.random() < 0.35) a *= 0.3;
        const sz = (p.sz / 16) * 64 * Math.max(0, p.s);
        if (sz > 0.5) {
          c.save(); c.globalCompositeOperation = "lighter"; c.globalAlpha = a;
          c.translate(p.x, p.y); c.rotate(p.rot);
          c.drawImage(starSprite(p.c), -sz / 2, -sz / 2, sz, sz); c.restore();
        }
      }
    },
  },
};
