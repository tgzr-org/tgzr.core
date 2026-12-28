// Vue component for tgzr.libs.nice.controls.file_preview.FilePreview.
// A toolbar (name; in the middle the checkered background and annotate toggles; zoom out / reset /
// in, download, close)
// over a stage where an image pans (drag) and zooms (wheel, around the pointer). A pixel image
// starts at its own size, or smaller to fit: never enlarged. An SVG starts fitted to the stage.
// A video plays with the browser's own controls, at its own size or smaller to fit. When the
// browser cannot play it (a codec it does not have), a card says so. Other files show a card.
//
// Annotations (when Python passes on_save_annotated): pen and highlighter strokes (an eraser removes whole strokes) kept in the
// image's own pixels, drawn on an SVG over the image, so they follow pan and zoom. Save annotated
// draws image + strokes on a canvas at the image's size and feeds the result to a hidden
// ui.upload (NiceGUI's HTTP upload: the live connection refuses messages over 1 MB).
const STEP = 1.25;
const MIN_SCALE = 0.02;
const MAX_SCALE = 32;
const CLICK_SLOP = 4; // px: a press that moved less is a click
const MARGIN = 16; // px around an image fitted to the stage
const TOOLS = {
  pen: { width: 3, icon: "edit", title: "Pen" },
  highlighter: { width: 20, icon: "border_color", title: "Highlighter" },
  eraser: { width: 24, icon: "sym_o_ink_eraser", title: "Eraser: removes the strokes it touches" }, // width: its circle
};
const HIGHLIGHT_ALPHA = 0.35; // one layer: overlapping highlights do not darken
const COLORS = ["#ff3b30", "#ff9500", "#ffcc00", "#34c759", "#007aff", "#000000"];
const SVG_EXPORT_WIDTH = 1024; // an SVG has no pixels: it is saved at least this wide
const QUALITY = 0.92; // JPEG and WebP

function stored(key, fallback) {
  try {
    return sessionStorage.getItem(key) || fallback;
  } catch {
    return fallback;
  }
}
function store(key, value) {
  try {
    sessionStorage.setItem(key, value);
  } catch {
    /* private mode: not kept */
  }
}
function pathOf(points) {
  if (!points.length) return "";
  const [x0, y0] = points[0];
  if (points.length === 1) return `M${x0} ${y0} L${x0 + 0.01} ${y0}`; // a dot
  return `M${x0} ${y0} ` + points.slice(1).map(([x, y]) => `L${x} ${y}`).join(" ");
}
function touches(s, x, y, r) {
  // Does the circle (x, y, r) touch the stroke (its line, with its width)?
  const reach = r + s.width / 2;
  const pts = s.points;
  if (pts.length === 1) return Math.hypot(pts[0][0] - x, pts[0][1] - y) <= reach;
  for (let i = 1; i < pts.length; i++) {
    const [ax, ay] = pts[i - 1], [bx, by] = pts[i];
    const dx = bx - ax, dy = by - ay;
    const len2 = dx * dx + dy * dy;
    const t = len2 ? Math.max(0, Math.min(1, ((x - ax) * dx + (y - ay) * dy) / len2)) : 0;
    if (Math.hypot(ax + t * dx - x, ay + t * dy - y) <= reach) return true;
  }
  return false;
}
function strokeOn(g, s, k) {
  g.strokeStyle = s.color;
  g.lineWidth = s.width * k;
  g.lineCap = "round";
  g.lineJoin = "round";
  g.beginPath();
  const [x0, y0] = s.points[0];
  g.moveTo(x0 * k, y0 * k);
  if (s.points.length === 1) g.lineTo(x0 * k + 0.01, y0 * k);
  for (const [x, y] of s.points.slice(1)) g.lineTo(x * k, y * k);
  g.stroke();
}

export default {
  template: `
    <div class="tgzr-file-preview" :style="rootStyle" tabindex="0" @keydown="key" @keyup="keyUp">
      <div class="tgzr-fp-bar" :style="barStyle">
        <span class="tgzr-fp-name" :title="name" :style="nameStyle">{{ name }}</span>
        <div style="flex:none; display:flex; justify-content:center; gap:4px">
          <q-btn v-if="isImage" flat dense round :icon="checker ? 'grid_on' : 'grid_off'" @click="checker = !checker"
                 class="tgzr-fp-checker" :color="checker ? 'primary' : undefined" />
          <q-btn v-if="annotatable && isImage" flat dense round icon="draw" class="tgzr-fp-annotate"
                 :color="annotating ? 'primary' : undefined" :disable="!readable" @click="toggleAnnotate()" />
        </div>
        <div :style="rightStyle">
          <q-btn v-if="isImage" flat dense round icon="zoom_out" @click="zoomBy(1 / STEP)" class="tgzr-fp-zoom-out" />
          <q-btn v-if="isImage" flat dense no-caps @click="reset()" class="tgzr-fp-zoom-reset" :label="percent">
            <q-tooltip>Reset the zoom</q-tooltip></q-btn>
          <q-btn v-if="isImage" flat dense round icon="zoom_in" @click="zoomBy(STEP)" class="tgzr-fp-zoom-in" />
          <q-btn flat dense round icon="download" @click="$emit('download')" class="tgzr-fp-download">
            <q-tooltip>Download</q-tooltip></q-btn>
          <q-btn v-if="closable" flat dense round icon="close" @click="requestClose()" class="tgzr-fp-close">
            <q-tooltip>Close (Esc)</q-tooltip></q-btn>
        </div>
      </div>
      <div v-if="annotating" class="tgzr-fp-tools" :style="barStyle">
        <q-btn v-for="name in TOOL_NAMES" :key="name" flat dense round :icon="TOOLS[name].icon"
               @click="setTool(name)" :class="'tgzr-fp-tool-' + name" :color="tool === name ? 'primary' : undefined">
          <q-tooltip>{{ TOOLS[name].title }}</q-tooltip></q-btn>
        <div style="width:1px; height:20px; background:#555; margin:0 4px"></div>
        <button v-for="c in COLORS" :key="c" type="button" @click="setColor(c)" :class="'tgzr-fp-swatch'"
                :title="c" :style="swatchStyle(c)"></button>
        <q-btn flat dense round icon="palette" class="tgzr-fp-palette" :style="'color:' + color">
          <q-tooltip>Another color</q-tooltip>
          <q-menu><q-color :model-value="color" @update:model-value="setColor" no-header no-footer default-view="palette" /></q-menu>
        </q-btn>
        <div style="width:1px; height:20px; background:#555; margin:0 4px"></div>
        <q-btn flat dense round icon="undo" :disable="!history.length" @click="undo()" class="tgzr-fp-undo">
          <q-tooltip>Undo (Ctrl+Z)</q-tooltip></q-btn>
        <q-btn flat dense round icon="delete_sweep" :disable="!strokes.length" @click="clearStrokes()" class="tgzr-fp-clear">
          <q-tooltip>Clear</q-tooltip></q-btn>
        <div style="flex:1"></div>
        <span style="opacity:0.6; font-size:0.8em; margin-right:8px">Drag draws; middle button or Space + drag pans</span>
        <q-btn unelevated dense no-caps color="primary" icon="save" label="Save annotated" class="tgzr-fp-save"
               :loading="saving" :disable="!strokes.length" @click="save()" />
      </div>
      <div ref="stage" class="tgzr-fp-stage" :style="stageStyle"
           @pointerdown="down" @pointermove="move" @pointerup="up" @pointercancel="up" @pointerleave="hover = null" @wheel.prevent="wheel"
           @auxclick.prevent>
        <div v-if="isImage" ref="frame" :style="frameStyle">
          <img ref="img" :src="src" :alt="name" draggable="false" @load="loaded" class="tgzr-fp-image" :style="imgStyle" />
          <svg v-if="strokes.length || current" :viewBox="'0 0 ' + nw + ' ' + nh" :width="nw" :height="nh"
               style="position:absolute; left:0; top:0; overflow:hidden; pointer-events:none" class="tgzr-fp-strokes">
            <g :opacity="HIGHLIGHT_ALPHA">
              <path v-for="(s, i) in layer('highlighter')" :key="'h' + i" :d="pathOf(s.points)" :stroke="s.color"
                    :stroke-width="s.width" fill="none" stroke-linecap="round" stroke-linejoin="round" />
            </g>
            <path v-for="(s, i) in layer('pen')" :key="'p' + i" :d="pathOf(s.points)" :stroke="s.color"
                  :stroke-width="s.width" fill="none" stroke-linecap="round" stroke-linejoin="round" />
          </svg>
        </div>
        <div v-else-if="isVideo && !unplayable" :style="videoBoxStyle">
          <video :src="src" :key="src" controls playsinline preload="metadata" class="tgzr-fp-video"
                 style="max-width:100%; max-height:100%; pointer-events:auto"
                 @loadedmetadata="videoLoaded" @error="unplayable = true" @pointerdown.stop @wheel.stop></video>
        </div>
        <div v-else class="tgzr-fp-other" :style="otherStyle">
          <q-icon :name="isVideo ? 'videocam_off' : 'description'" size="64px" />
          <div>{{ name || "File" }}</div>
          <div v-if="isVideo" class="tgzr-fp-unplayable" style="opacity: 0.6; font-size: 0.8em">
            This video cannot be played here: download it to watch it</div>
          <div v-else style="opacity: 0.6; font-size: 0.8em">{{ contentType || "No preview for this file" }}</div>
        </div>
        <div v-if="eraserCircle" class="tgzr-fp-eraser-circle" :style="eraserCircle"></div>
        <div v-if="confirm" class="tgzr-fp-confirm" :style="confirmStyle" @pointerdown.stop>
          <div>{{ confirm.text }}</div>
          <div style="display:flex; gap:8px; justify-content:flex-end; margin-top:12px">
            <q-btn flat dense no-caps label="Keep annotating" @click="confirm = null" class="tgzr-fp-confirm-no" />
            <q-btn unelevated dense no-caps color="negative" label="Discard" @click="confirmed()" class="tgzr-fp-confirm-yes" />
          </div>
        </div>
      </div>
      <div style="display:none"><slot></slot></div>
    </div>`,
  props: {
    src: String,
    name: String,
    contentType: String,
    closable: Boolean,
    annotatedName: String, // set by Python with on_save_annotated
    annotatedType: String,
    maxAnnotatedBytes: Number,
    uploaderId: Number,
  },
  emits: ["download", "close", "too_large", "save_failed"],
  data() {
    return {
      scale: 1, x: 0, y: 0, nw: 0, nh: 0, ready: false, press: null, checker: false,
      readable: true, annotating: false, tool: stored("tgzr-fp-tool", "pen"), color: stored("tgzr-fp-color", COLORS[0]),
      unplayable: false,
      strokes: [], history: [], current: null, erasing: null, hover: null, confirm: null, space: false, saving: false,
      STEP, TOOLS, TOOL_NAMES: Object.keys(TOOLS), COLORS, HIGHLIGHT_ALPHA,
    };
  },
  computed: {
    annotatable() {
      return Boolean(this.annotatedName && this.uploaderId != null);
    },
    isImage() {
      return (this.contentType || "").startsWith("image/");
    },
    isVideo() {
      return (this.contentType || "").startsWith("video/");
    },
    isSvg() {
      return this.contentType === "image/svg+xml";
    },
    percent() {
      return `${Math.round(this.scale * 100)}%`;
    },
    rootStyle() {
      return "display:flex; flex-direction:column; min-height:12rem; background:#111; color:#eee; outline:none;"; // size: the classes
    },
    barStyle() {
      return "display:flex; align-items:center; gap:4px; padding:4px 8px; background:rgba(0,0,0,0.6); flex:none;";
    },
    nameStyle() {
      return "flex:1; min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; padding-left:4px;";
    },
    rightStyle() {
      return "flex:1; display:flex; justify-content:flex-end; align-items:center; gap:4px;";
    },
    stageStyle() {
      let cursor = "default";
      if (this.isImage) {
        const panning = this.press && this.press.pan;
        if (this.annotating && !this.space && !panning) cursor = "crosshair";
        else cursor = panning && this.press.moved ? "grabbing" : "grab";
      }
      return `position:relative; flex:1; overflow:hidden; touch-action:none; cursor:${cursor};`;
    },
    frameStyle() {
      return [
        "position:absolute; left:0; top:0; transform-origin:0 0;",
        `width:${this.nw}px; height:${this.nh}px;`,
        `transform:translate(${this.x}px, ${this.y}px) scale(${this.scale});`,
        this.ready ? "" : "visibility:hidden;",
      ].join(" ");
    },
    imgStyle() {
      return [
        "position:absolute; left:0; top:0; width:100%; height:100%; max-width:none; max-height:none; user-select:none;",
        // pixels stay sharp when zoomed in past their size
        this.scale > 1 && !this.isSvg ? "image-rendering:pixelated;" : "",
        // the checkers stay 8 screen pixels whatever the zoom
        this.checker
          ? `background: repeating-conic-gradient(#bbb 0 25%, #eee 0 50%) 0 0 / ${16 / this.scale}px ${16 / this.scale}px;`
          : "",
      ].join(" ");
    },
    videoBoxStyle() {
      // clicks beside the video reach the stage: they close a closable preview
      return `position:absolute; inset:${MARGIN}px; display:flex; align-items:center; justify-content:center; pointer-events:none;`;
    },
    otherStyle() {
      return "position:absolute; inset:0; display:flex; flex-direction:column; align-items:center; justify-content:center; gap:8px;";
    },
    eraserCircle() {
      if (!this.annotating || this.tool !== "eraser" || !this.hover || this.space) return null;
      const d = TOOLS.eraser.width;
      return `position:absolute; left:${this.hover[0] - d / 2}px; top:${this.hover[1] - d / 2}px; width:${d}px; height:${d}px; border:1.5px solid #fff; border-radius:50%; box-shadow:0 0 0 1px #000; pointer-events:none;`;
    },
    confirmStyle() {
      return "position:absolute; left:50%; top:50%; transform:translate(-50%,-50%); background:#222; color:#eee; padding:16px; border-radius:8px; box-shadow:0 4px 24px rgba(0,0,0,0.6); cursor:default;";
    },
  },
  mounted() {
    this.observer = new ResizeObserver(() => this.ready && this.fitIfUntouched());
    this.observer.observe(this.$refs.stage);
    if (this.closable) this.$el.focus({ preventScroll: true }); // full window: Escape and Space reach it
  },
  unmounted() {
    this.observer?.disconnect();
  },
  watch: {
    src() {
      this.ready = false;
      this.unplayable = false;
      this.strokes = [];
      this.history = [];
    },
  },
  methods: {
    pathOf,
    layer(tool) {
      const all = this.current ? [...this.strokes, this.current] : this.strokes;
      return all.filter((s) => s.tool === tool);
    },
    swatchStyle(c) {
      const ring = c === this.color ? "box-shadow:0 0 0 2px #111, 0 0 0 4px #eee;" : "";
      return `width:18px; height:18px; border-radius:50%; border:1px solid #888; margin:0 2px; cursor:pointer; background:${c}; ${ring}`;
    },
    stageSize() {
      const s = this.$refs.stage;
      return { w: s.clientWidth, h: s.clientHeight };
    },
    loaded() {
      const img = this.$refs.img;
      const { w, h } = this.stageSize();
      // An SVG without its own size has none: it takes the stage's.
      this.nw = img.naturalWidth || w;
      this.nh = img.naturalHeight || h;
      this.readable = this.canRead(img);
      this.ready = true;
      this.reset();
    },
    videoLoaded(e) {
      // Sound without a picture: the browser has the container's codecs but not the video's.
      if (!e.target.videoWidth) this.unplayable = true;
    },
    canRead(img) {
      // An image from another site (no CORS) taints a canvas: it could not be saved annotated.
      try {
        const g = document.createElement("canvas").getContext("2d");
        g.drawImage(img, 0, 0, 1, 1);
        g.getImageData(0, 0, 1, 1);
        return true;
      } catch {
        return false;
      }
    },
    initialScale() {
      const { w, h } = this.stageSize();
      if (!this.nw || !this.nh || !w || !h) return 1;
      const fit = Math.min(Math.max(w - 2 * MARGIN, 1) / this.nw, Math.max(h - 2 * MARGIN, 1) / this.nh);
      return this.isSvg ? fit : Math.min(1, fit); // pixels are never enlarged to fit
    },
    reset() {
      this.touched = false;
      this.scale = this.initialScale();
      this.center();
    },
    fitIfUntouched() {
      if (!this.touched) this.reset();
    },
    center() {
      const { w, h } = this.stageSize();
      this.x = (w - this.nw * this.scale) / 2;
      this.y = (h - this.nh * this.scale) / 2;
    },
    zoomAt(factor, px, py) {
      const next = Math.min(MAX_SCALE, Math.max(MIN_SCALE, this.scale * factor));
      const k = next / this.scale;
      this.x = px - (px - this.x) * k;
      this.y = py - (py - this.y) * k;
      this.scale = next;
      this.touched = true;
    },
    zoomBy(factor) {
      const { w, h } = this.stageSize();
      this.zoomAt(factor, w / 2, h / 2);
    },
    wheel(e) {
      if (!this.isImage || !this.ready) return;
      const r = this.$refs.stage.getBoundingClientRect();
      this.zoomAt(e.deltaY < 0 ? STEP : 1 / STEP, e.clientX - r.left, e.clientY - r.top);
    },
    toImage(e) {
      const r = this.$refs.stage.getBoundingClientRect();
      return [(e.clientX - r.left - this.x) / this.scale, (e.clientY - r.top - this.y) / this.scale];
    },
    down(e) {
      if (this.confirm) return;
      const draw = this.annotating && this.ready && e.button === 0 && !this.space;
      if (!draw && e.button !== 0 && e.button !== 1) return;
      if (e.button === 1) e.preventDefault(); // no autoscroll
      this.$refs.stage.setPointerCapture(e.pointerId);
      if (draw && this.tool === "eraser") {
        this.history.push(this.strokes.slice());
        this.erasing = { changed: false };
        this.eraseAt(e);
        return;
      }
      if (draw) {
        const width = TOOLS[this.tool].width / this.scale; // screen pixels now, image pixels kept
        this.current = { tool: this.tool, color: this.color, width, points: [this.toImage(e)] };
        return;
      }
      const onImage = Boolean(this.$refs.frame && this.$refs.frame.contains(e.target));
      this.press = { sx: e.clientX, sy: e.clientY, x: this.x, y: this.y, moved: false, onImage, pan: true };
    },
    move(e) {
      if (this.annotating) {
        const r = this.$refs.stage.getBoundingClientRect();
        this.hover = [e.clientX - r.left, e.clientY - r.top];
      }
      if (this.erasing) {
        this.eraseAt(e);
        return;
      }
      if (this.current) {
        const [x, y] = this.toImage(e);
        const [lx, ly] = this.current.points[this.current.points.length - 1];
        if (Math.hypot(x - lx, y - ly) * this.scale >= 1) this.current.points.push([x, y]);
        return;
      }
      const p = this.press;
      if (!p) return;
      const dx = e.clientX - p.sx, dy = e.clientY - p.sy;
      if (!p.moved && Math.hypot(dx, dy) < CLICK_SLOP) return;
      p.moved = true;
      if (!this.isImage) return;
      this.x = p.x + dx;
      this.y = p.y + dy;
      this.touched = true;
    },
    up(e) {
      if (this.erasing) {
        if (!this.erasing.changed) this.history.pop(); // nothing erased: nothing to undo
        this.erasing = null;
        return;
      }
      if (this.current) {
        if (e.type !== "pointercancel") {
          this.history.push(this.strokes.slice());
          this.strokes.push(this.current);
        }
        this.current = null;
        return;
      }
      const p = this.press;
      this.press = null;
      if (!p || e.type === "pointercancel") return;
      // A click beside the image (not a drag) closes a closable preview.
      if (!p.moved && !p.onImage && this.closable && !this.annotating) this.requestClose();
    },
    key(e) {
      if (e.key === "Escape") {
        e.stopPropagation();
        if (this.confirm) this.confirm = null;
        else if (this.closable) this.requestClose();
      } else if (e.key === " " && this.annotating) {
        e.preventDefault();
        this.space = true;
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z" && this.annotating) {
        e.preventDefault();
        this.undo();
      }
    },
    keyUp(e) {
      if (e.key === " ") this.space = false;
    },
    ask(text, then) {
      this.confirm = { text, then };
    },
    confirmed() {
      const then = this.confirm && this.confirm.then;
      this.confirm = null;
      if (then) then();
    },
    requestClose() {
      if (this.strokes.length) this.ask("Discard the annotations?", () => this.$emit("close"));
      else this.$emit("close");
    },
    toggleAnnotate() {
      if (!this.annotating) {
        this.annotating = true;
        return;
      }
      const leave = () => {
        this.strokes = [];
        this.history = [];
        this.annotating = false;
      };
      if (this.strokes.length) this.ask("Discard the annotations?", leave);
      else leave();
    },
    setTool(tool) {
      this.tool = tool;
      store("tgzr-fp-tool", tool);
    },
    setColor(color) {
      if (!color) return;
      this.color = color;
      store("tgzr-fp-color", color);
    },
    undo() {
      // every change (a stroke, an erase, a clear) kept the strokes before it
      if (this.history.length) this.strokes = this.history.pop();
    },
    clearStrokes() {
      if (!this.strokes.length) return;
      this.history.push(this.strokes.slice());
      this.strokes = [];
    },
    eraseAt(e) {
      const [x, y] = this.toImage(e);
      const r = TOOLS.eraser.width / 2 / this.scale; // image pixels
      const keep = this.strokes.filter((s) => !touches(s, x, y, r));
      if (keep.length !== this.strokes.length) {
        this.strokes = keep;
        this.erasing.changed = true;
      }
    },
    async render() {
      const k = this.isSvg ? Math.max(1, SVG_EXPORT_WIDTH / this.nw) : 1;
      const w = Math.round(this.nw * k), h = Math.round(this.nh * k);
      const canvas = document.createElement("canvas");
      canvas.width = w;
      canvas.height = h;
      const g = canvas.getContext("2d");
      const type = this.annotatedType || "image/png";
      if (type === "image/jpeg") {
        g.fillStyle = "#fff"; // no transparency in a JPEG
        g.fillRect(0, 0, w, h);
      }
      g.drawImage(this.$refs.img, 0, 0, w, h);
      const marks = document.createElement("canvas"); // the highlights, as one layer
      marks.width = w;
      marks.height = h;
      const m = marks.getContext("2d");
      this.strokes.filter((s) => s.tool === "highlighter").forEach((s) => strokeOn(m, s, k));
      g.globalAlpha = HIGHLIGHT_ALPHA;
      g.drawImage(marks, 0, 0);
      g.globalAlpha = 1;
      this.strokes.filter((s) => s.tool === "pen").forEach((s) => strokeOn(g, s, k));
      return await new Promise((resolve, reject) =>
        canvas.toBlob((b) => (b ? resolve(b) : reject(new Error("the browser could not encode it"))), type, QUALITY),
      );
    },
    async save() {
      if (this.saving || !this.strokes.length) return;
      this.saving = true;
      try {
        const blob = await this.render();
        if (this.maxAnnotatedBytes && blob.size > this.maxAnnotatedBytes) {
          this.$emit("too_large", blob.size);
          return;
        }
        const file = new File([blob], this.annotatedName, { type: blob.type || this.annotatedType });
        const uploader = getElement(this.uploaderId).$refs.qRef;
        uploader.reset();
        uploader.addFiles([file]); // auto-upload: Python's on_save_annotated gets it
      } catch (err) {
        this.$emit("save_failed", String(err && err.message ? err.message : err));
      } finally {
        this.saving = false;
      }
    },
    zoomIn() { this.zoomBy(STEP); },
    zoomOut() { this.zoomBy(1 / STEP); },
  },
};
