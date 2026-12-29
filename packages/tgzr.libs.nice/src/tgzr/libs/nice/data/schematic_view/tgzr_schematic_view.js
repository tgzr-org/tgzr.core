// Vue component for tgzr.libs.nice.data.schematic_view.SchematicView.
// The world is one transformed layer holding the content and an SVG with the wires, so panning and
// zooming only change its transform. Ports are measured, in the world's own coordinates, when the
// content changes.
const DRAG = 4; // pixels before a press becomes a pan: below, it is a click
const FIELDS = "input, textarea, select, [contenteditable=true], .q-slider";
const CORNERS = {
  "top-left": "top:0; left:0",
  "top-right": "top:0; right:0",
  "bottom-left": "bottom:0; left:0",
  "bottom-right": "bottom:0; right:0",
};
// Of the ports: put in the page once, by its first view.
const CSS = `
.tgzr-port { display: inline-flex; padding: 0.35em; color: var(--port-color); }
.tgzr-port-dot { width: var(--port-size); height: var(--port-size); border-radius: 50%; border: 1px solid currentColor;
  background: color-mix(in srgb, currentColor 20%, transparent); transition: border-radius .15s, background-color .15s; }
.tgzr-port-clickable { cursor: pointer; }
.tgzr-port-clickable:hover .tgzr-port-dot { background: color-mix(in srgb, currentColor 80%, transparent); }
.tgzr-port-open .tgzr-port-dot { border-radius: 15%; background: currentColor; }
`;
let views = 0;

const clamp = (v, min, max) => Math.max(min, Math.min(max, v));
const reach = (distance, max) => clamp(distance / 2, -max, max);

function path(style, a, b) {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const curve = (x1, y1, x2, y2) => `M ${a.x} ${a.y} C ${x1} ${y1} ${x2} ${y2} ${b.x} ${b.y}`;
  switch (style) {
    case "curved": {
      const length = Math.hypot(dx, dy) || 1;
      const bend = Math.min(50, length / 2);
      const x = (a.x + b.x) / 2 - (dy / length) * bend;
      const y = (a.y + b.y) / 2 + (dx / length) * bend;
      return `M ${a.x} ${a.y} Q ${x} ${y} ${b.x} ${b.y}`;
    }
    case "hbezier":
      return curve(a.x + reach(dx, 200), a.y, b.x - reach(dx, 200), b.y);
    case "vbezier":
      return curve(a.x, a.y + reach(dy, 200), b.x, b.y - reach(dy, 200));
    case "hvbezier":
      return curve(a.x + reach(dx, 100), a.y, b.x, b.y - reach(dy, 100));
    case "vhbezier":
      return curve(a.x, a.y + reach(dy, 100), b.x - reach(dx, 100), b.y);
    default:
      return `M ${a.x} ${a.y} L ${b.x} ${b.y}`;
  }
}

export default {
  template: `
    <div style="position:relative; width:100%; height:100%; overflow:hidden; touch-action:none; user-select:none"
         :style="{ cursor: panning ? 'grabbing' : 'grab' }"
         @pointerdown="down" @pointermove="move" @pointerup="up" @pointercancel="up" @lostpointercapture.self="up"
         @wheel="wheel" @dragstart="dragstart" @click.capture="click">
      <div ref="world" style="position:absolute; left:0; top:0; transform-origin:0 0"
           :style="{ transform: 'translate(' + x + 'px, ' + y + 'px) scale(' + scale + ')' }">
        <div ref="content" style="cursor:default"><slot></slot></div>
        <svg class="tgzr-schematic-wires" aria-hidden="true"
             style="position:absolute; left:0; top:0; width:1px; height:1px; overflow:visible; pointer-events:none">
          <template v-for="(line, i) in lines" :key="line.key">
            <linearGradient :id="id + '-' + i" gradientUnits="userSpaceOnUse"
                            :x1="line.a.x" :y1="line.a.y" :x2="line.b.x" :y2="line.b.y">
              <stop offset="0.3" :style="{ stopColor: line.from }" /><stop offset="0.7" :style="{ stopColor: line.to }" />
            </linearGradient>
            <path :d="line.d" fill="none" :stroke="'url(#' + id + '-' + i + ')'" stroke-width="2" stroke-linecap="round" />
          </template>
        </svg>
      </div>
      <div v-for="(place, corner) in corners" :key="corner" data-no-pan
           :style="'position:absolute; z-index:1; cursor:default; ' + place"><slot :name="'hud-' + corner"></slot></div>
    </div>`,
  props: {
    wires: Array,
    fit: Boolean,
    minZoom: Number,
    maxZoom: Number,
    zoomSpeed: Number,
  },
  data() {
    return { x: 0, y: 0, scale: 1, panning: false, lines: [], corners: CORNERS };
  },
  created() {
    this.id = `tgzr-schematic-${++views}`;
    if (!document.getElementById("tgzr-schematic-css")) {
      document.head.append(Object.assign(document.createElement("style"), { id: "tgzr-schematic-css", textContent: CSS }));
    }
    this.pointers = new Map(); // pressed ones, id -> {x, y}
    this.frame = null;
    this.waitingFit = this.fit ? [24, 100] : null;
  },
  mounted() {
    const content = this.$refs.content;
    this.sizes = new ResizeObserver(() => this.schedule());
    this.sizes.observe(this.$el);
    this.watched = new Set();
    this.changes = new MutationObserver(() => this.schedule());
    this.changes.observe(content, {
      childList: true,
      subtree: true,
      attributes: true,
      attributeFilter: ["class", "style", "hidden", "data-port-id", "data-port-color"],
    });
    for (const event of ["scroll", "transitionend", "load"]) content.addEventListener(event, this.schedule, true);
    this.schedule();
  },
  beforeUnmount() {
    this.sizes.disconnect();
    this.changes.disconnect();
    cancelAnimationFrame(this.frame);
    clearTimeout(this.telling);
  },
  watch: {
    wires: { deep: true, handler() { this.schedule(); } },
  },
  methods: {
    // -- wires ---------------------------------------------------------------------------------
    schedule() {
      this.frame ??= requestAnimationFrame(() => {
        this.frame = null;
        this.watchNodes();
        this.measure();
        if (this.waitingFit) this.fitNow(...this.waitingFit);
      });
    },
    nodes() {
      // The content's own elements: those of the viewport.
      return [...(this.$refs.content.firstElementChild?.children ?? [])];
    },
    watchNodes() {
      const now = new Set([this.$refs.content, ...this.nodes()]);
      for (const el of this.watched) if (!now.has(el)) this.sizes.unobserve(el);
      for (const el of now) if (!this.watched.has(el)) this.sizes.observe(el);
      this.watched = now;
    },
    toWorld() {
      // From the screen to the world. The real scale is measured: something above may be scaled too.
      const world = this.$refs.world;
      const r = world.getBoundingClientRect();
      const scale = world.offsetWidth ? r.width / world.offsetWidth : this.scale;
      return (x, y) => ({ x: (x - r.left) / (scale || 1), y: (y - r.top) / (scale || 1) });
    },
    clipping() {
      // What the elements of the content let see of what is in them: a function giving the box, on
      // the screen, out of which an element is hidden by what it is in (a list that scrolls).
      const content = this.$refs.content;
      const everything = { left: -Infinity, top: -Infinity, right: Infinity, bottom: Infinity };
      const seen = new Map();
      const around = (el) => {
        let parent = el.parentElement;
        if (getComputedStyle(el).position === "absolute") {
          // Only what it is placed in clips it.
          while (parent !== content && getComputedStyle(parent).position === "static") parent = parent.parentElement;
        }
        return parent === content ? everything : within(parent);
      };
      const within = (el) => {
        if (seen.has(el)) return seen.get(el);
        const { overflowX, overflowY } = getComputedStyle(el);
        const box = { ...around(el) };
        const r = el.getBoundingClientRect();
        if (overflowX !== "visible") [box.left, box.right] = [Math.max(box.left, r.left), Math.min(box.right, r.right)];
        if (overflowY !== "visible") [box.top, box.bottom] = [Math.max(box.top, r.top), Math.min(box.bottom, r.bottom)];
        seen.set(el, box);
        return box;
      };
      return around;
    },
    measure() {
      const world = this.toWorld();
      const around = this.clipping();
      const ports = new Map();
      for (const el of this.$refs.content.querySelectorAll("[data-port-id]")) {
        if (!el.checkVisibility({ visibilityProperty: true })) continue;
        const r = el.getBoundingClientRect();
        const [x, y] = [r.left + r.width / 2, r.top + r.height / 2];
        const box = around(el);
        if (x < box.left || x > box.right || y < box.top || y > box.bottom) continue;
        ports.set(el.dataset.portId, { at: world(x, y), color: el.dataset.portColor });
      }
      this.lines = (this.wires ?? []).flatMap((wire) => {
        const a = ports.get(wire.from_port);
        const b = ports.get(wire.to_port);
        if (!a || !b) return [];
        return {
          key: JSON.stringify([wire.from_port, wire.to_port]),
          a: a.at,
          b: b.at,
          d: path(wire.style, a.at, b.at),
          from: wire.from_color ?? a.color,
          to: wire.to_color ?? b.color,
        };
      });
    },

    // -- pan and zoom --------------------------------------------------------------------------
    panBy(dx, dy) {
      this.x += dx;
      this.y += dy;
      this.waitingFit = null;
    },
    zoomAt(factor, x, y) {
      const scale = clamp(this.scale * factor, this.minZoom / 100, this.maxZoom / 100);
      this.x = x - ((x - this.x) * scale) / this.scale;
      this.y = y - ((y - this.y) * scale) / this.scale;
      this.scale = scale;
      this.waitingFit = null;
      this.tell();
    },
    setZoom(percent) {
      this.zoomAt(percent / 100 / this.scale, this.$el.clientWidth / 2, this.$el.clientHeight / 2);
    },
    zoomStep(steps) {
      this.zoomAt(this.zoomSpeed ** steps, this.$el.clientWidth / 2, this.$el.clientHeight / 2);
    },
    zoomToFit(padding, maxZoom) {
      this.waitingFit = [padding, maxZoom];
      this.schedule();
    },
    fitNow(padding, maxZoom) {
      const { clientWidth: width, clientHeight: height } = this.$el;
      const world = this.toWorld();
      let [left, top, right, bottom] = [Infinity, Infinity, -Infinity, -Infinity];
      for (const el of this.nodes()) {
        const r = el.getBoundingClientRect();
        if (!r.width || !r.height) continue;
        const [a, b] = [world(r.left, r.top), world(r.right, r.bottom)];
        [left, top] = [Math.min(left, a.x), Math.min(top, a.y)];
        [right, bottom] = [Math.max(right, b.x), Math.max(bottom, b.y)];
      }
      if (!width || !height || left === Infinity) return; // hidden or empty: wait
      const room = Math.min(Math.max(width - 2 * padding, 1) / (right - left), Math.max(height - 2 * padding, 1) / (bottom - top));
      this.scale = clamp(Math.min(room, maxZoom / 100), this.minZoom / 100, this.maxZoom / 100);
      this.x = (width - (left + right) * this.scale) / 2;
      this.y = (height - (top + bottom) * this.scale) / 2;
      this.waitingFit = null;
      this.tell();
    },
    tell() {
      // The server is told once the zoom settles.
      clearTimeout(this.telling);
      this.telling = setTimeout(() => {
        const percent = Math.round(this.scale * 1000) / 10;
        if (percent !== (this.told ?? 100)) this.$emit("zoom", (this.told = percent));
      }, 100);
    },

    // -- pointers ------------------------------------------------------------------------------
    local(e) {
      const r = this.$el.getBoundingClientRect();
      return { x: e.clientX - r.left, y: e.clientY - r.top };
    },
    down(e) {
      if (e.isPrimary) {
        this.pointers.clear();
        this.dragged = false;
      }
      if (e.button > 1 || (e.button === 0 && e.target.closest(`[data-no-pan], ${FIELDS}`))) return;
      if (e.button === 1) e.preventDefault(); // no autoscroll
      this.pointers.set(e.pointerId, this.local(e));
      if (this.pointers.size > 1) this.drag();
    },
    drag() {
      this.dragged = this.panning = true;
      for (const id of this.pointers.keys()) this.$el.setPointerCapture(id);
    },
    move(e) {
      const before = this.pointers.get(e.pointerId);
      if (!before) return;
      if (!e.buttons) return this.up(e); // released outside
      const now = this.local(e);
      if (!this.panning) {
        if (Math.hypot(now.x - before.x, now.y - before.y) < DRAG) return;
        this.drag();
      }
      const other = [...this.pointers].find(([id]) => id !== e.pointerId)?.[1];
      this.pointers.set(e.pointerId, now);
      if (!other) return this.panBy(now.x - before.x, now.y - before.y);
      // Two fingers: around their middle, by how much they moved apart.
      const middle = (p) => ({ x: (p.x + other.x) / 2, y: (p.y + other.y) / 2 });
      const apart = (p) => Math.max(Math.hypot(p.x - other.x, p.y - other.y), 1);
      this.panBy(middle(now).x - middle(before).x, middle(now).y - middle(before).y);
      this.zoomAt(apart(now) / apart(before), middle(now).x, middle(now).y);
    },
    up(e) {
      this.pointers.delete(e.pointerId);
      if (!this.pointers.size) this.panning = false;
    },
    click(e) {
      // The end of a pan is not a click on what is under the pointer. Not every pan ends with a click
      // (the middle button, a finger): the next one may come from the keyboard, which counts no click.
      if (!this.dragged || !e.detail) return;
      this.dragged = false;
      e.stopPropagation();
      e.preventDefault();
    },
    dragstart(e) {
      if (!e.target.closest?.("[data-no-pan]")) e.preventDefault(); // images and links pan too
    },
    wheel(e) {
      if (!e.ctrlKey && e.target.closest("[data-no-pan]")) return; // it scrolls
      e.preventDefault();
      const pixels = e.deltaY * [1, 33, 400][e.deltaMode] * (e.ctrlKey ? 10 : 1); // ctrl: a trackpad's pinch, small
      const at = this.local(e);
      this.zoomAt(this.zoomSpeed ** (-clamp(pixels, -100, 100) / 100), at.x, at.y);
    },
  },
};
