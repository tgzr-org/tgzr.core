// Vue component for tgzr.edge.nice_apps.home_screen.grid.HomeArea: the home's
// dock and visible screen. It only handles gestures; the server validates and
// saves every change.
//
// Markup it reads (built by grid.py):
//   [data-grid="<grid>"]                  a grid (the dock or a screen)
//   [data-cell][data-col][data-row]       a free cell of a grid
//   [data-tile="<id>"][data-col][data-row][data-cs][data-rs]   a placed widget
//   [data-swipe-area]                     where a swipe (touch, pen or mouse) switches screens
//
// It also sizes itself to the window's bottom, so the page never scrolls.
//
// Events: "tile_drop" {id, grid, col, row}, "swipe" {direction: -1 | 1}, "escape".
const NO_SWIPE = "input, textarea, select, [contenteditable], [data-no-swipe], .q-slider, .q-scrollarea";
const DRAG_START = 8; // px before a press becomes a drag
const SWIPE_MIN = 60; // px

export default {
  template: `<div><slot></slot></div>`,
  props: {
    editing: Boolean,
    // {"<grid>": {"cols": n, "rows": n, "taken": {"c,r": "<placement id>"}}}
    grids: Object,
  },
  mounted() {
    this.onDown = (e) => this.pointerDown(e);
    this.onMove = (e) => this.pointerMove(e);
    this.onUp = (e) => this.pointerUp(e);
    this.onKey = (e) => this.keyDown(e);
    this.onDragStart = (e) => {
      // A mouse swipe must not start the browser's own drag of a link or an image.
      if (!this.editing && e.target.closest?.("[data-swipe-area]") && e.target.closest("a, img")) e.preventDefault();
    };
    this.onFit = () => this.fit();
    this.$el.addEventListener("pointerdown", this.onDown);
    this.$el.addEventListener("dragstart", this.onDragStart);
    window.addEventListener("resize", this.onFit);
    // The header or a drawer can be shown or hidden without a resize: check the area's top regularly.
    this.fitTimer = setInterval(() => this.fitIfMoved(), 300);
    this.fit();
    window.addEventListener("pointermove", this.onMove);
    window.addEventListener("pointerup", this.onUp);
    window.addEventListener("pointercancel", this.onUp);
    window.addEventListener("keydown", this.onKey);
  },
  unmounted() {
    this.$el.removeEventListener("pointerdown", this.onDown);
    window.removeEventListener("pointermove", this.onMove);
    window.removeEventListener("pointerup", this.onUp);
    window.removeEventListener("pointercancel", this.onUp);
    window.removeEventListener("keydown", this.onKey);
    window.removeEventListener("resize", this.onFit);
    clearInterval(this.fitTimer);
    this.endDrag();
  },
  methods: {
    pointerDown(e) {
      if (e.button !== 0) return;
      if (this.editing) {
        const tile = e.target.closest("[data-tile]");
        if (!tile || e.target.closest("button")) return;
        this.press = { kind: "drag", tile, x: e.clientX, y: e.clientY, started: false };
      } else if (e.target.closest("[data-swipe-area]") && !this.noSwipe(e.target)) {
        this.press = { kind: "swipe", x: e.clientX, y: e.clientY, mouse: e.pointerType === "mouse" };
      }
    },
    // The area's height: from its top to the window's bottom, less what still overflows (paddings).
    fit() {
      const el = this.$el;
      if (!el?.isConnected) return;
      const top = el.getBoundingClientRect().top + window.scrollY;
      let height = Math.max(0, Math.floor(window.innerHeight - top));
      if (el.style.height !== `${height}px`) el.style.height = `${height}px`;
      const overflow = document.documentElement.scrollHeight - window.innerHeight;
      if (overflow > 0) {
        height = Math.max(0, height - overflow);
        el.style.height = `${height}px`;
      }
      this.fitted = this.fitInputs();
    },
    // Regular check: only reads. Writing the height lays out the whole page again, and doing that
    // several times a second fills the memory (gigabytes in a day), so fit() runs on a change only.
    fitIfMoved() {
      if (this.$el?.isConnected && this.fitInputs() !== this.fitted) this.fit();
    },
    fitInputs() {
      const top = this.$el.getBoundingClientRect().top + window.scrollY;
      return `${top} ${window.innerHeight} ${document.documentElement.scrollHeight}`;
    },
    noSwipe(el) {
      if (el.closest(NO_SWIPE)) return true;
      for (let n = el; n && n !== this.$el; n = n.parentElement) {
        const style = getComputedStyle(n);
        if ((style.overflowX === "auto" || style.overflowX === "scroll") && n.scrollWidth > n.clientWidth) return true;
      }
      return false;
    },
    pointerMove(e) {
      const p = this.press;
      if (!p || p.kind !== "drag") return;
      const dx = e.clientX - p.x;
      const dy = e.clientY - p.y;
      if (!p.started) {
        if (Math.hypot(dx, dy) < DRAG_START) return;
        p.started = true;
        this.startDrag(p);
      }
      e.preventDefault();
      p.ghost.style.transform = `translate(${dx}px, ${dy}px)`;
      this.highlight(this.target(e));
    },
    pointerUp(e) {
      const p = this.press;
      this.press = null;
      if (!p) return;
      if (p.kind === "swipe") {
        if (e.type === "pointercancel") return;
        const dx = e.clientX - p.x;
        const dy = e.clientY - p.y;
        if (Math.abs(dx) >= SWIPE_MIN && Math.abs(dx) > 2 * Math.abs(dy)) {
          if (p.mouse) {
            // The button is released over a widget: its click must not open anything.
            const eat = (c) => { c.stopPropagation(); c.preventDefault(); };
            window.addEventListener("click", eat, { capture: true, once: true });
            setTimeout(() => window.removeEventListener("click", eat, { capture: true }), 300);
            setTimeout(() => window.getSelection()?.removeAllRanges(), 0);
          }
          this.$emit("swipe", { direction: dx < 0 ? 1 : -1 });
        }
        return;
      }
      if (!p.started) return;
      const t = e.type === "pointercancel" ? null : this.target(e);
      this.endDrag();
      if (t) this.$emit("tile_drop", { id: p.tile.dataset.tile, grid: t.grid, col: t.col, row: t.row });
    },
    startDrag(p) {
      const rect = p.tile.getBoundingClientRect();
      const ghost = p.tile.cloneNode(true);
      Object.assign(ghost.style, {
        position: "fixed", left: `${rect.left}px`, top: `${rect.top}px`, width: `${rect.width}px`,
        height: `${rect.height}px`, margin: "0", opacity: "0.7", pointerEvents: "none", zIndex: "9999",
      });
      ghost.removeAttribute("id");
      document.body.appendChild(ghost);
      p.ghost = ghost;
      // Where the grabbed point is inside the tile, in cells: the drop target is the tile's top-left cell.
      const cs = parseInt(p.tile.dataset.cs), rs = parseInt(p.tile.dataset.rs);
      p.offset = {
        col: Math.min(cs - 1, Math.floor(((p.x - rect.left) / rect.width) * cs)),
        row: Math.min(rs - 1, Math.floor(((p.y - rect.top) / rect.height) * rs)),
      };
      p.span = [cs, rs];
      p.tile.style.opacity = "0.3";
      this.drag = p;
    },
    endDrag() {
      const p = this.drag;
      this.drag = null;
      if (!p) return;
      p.ghost?.remove();
      p.tile.style.opacity = "";
      this.highlight(null);
    },
    // The grid and top-left cell the dragged tile would land on, or null.
    target(e) {
      const p = this.drag;
      const under = document.elementFromPoint(e.clientX, e.clientY);
      const gridEl = under?.closest("[data-grid]");
      if (!p || !gridEl || !this.$el.contains(gridEl)) return null;
      const grid = gridEl.dataset.grid;
      const info = this.grids?.[grid];
      if (!info) return null;
      const rect = gridEl.getBoundingClientRect();
      const col = Math.floor(((e.clientX - rect.left) / rect.width) * info.cols) - p.offset.col;
      const row = Math.floor(((e.clientY - rect.top) / rect.height) * info.rows) - p.offset.row;
      return { grid, gridEl, info, col: Math.max(0, col), row: Math.max(0, row) };
    },
    highlight(t) {
      this.marker?.remove();
      this.marker = null;
      if (!t) return;
      const id = this.drag.tile.dataset.tile;
      const [cs, rs0] = this.drag.span;
      const rs = t.info.rows === 1 ? 1 : rs0; // into the dock, one row
      let ok = t.col + cs <= t.info.cols && t.row + rs <= t.info.rows;
      for (let c = t.col; ok && c < t.col + cs; c++) {
        for (let r = t.row; ok && r < t.row + rs; r++) {
          const owner = t.info.taken[`${c},${r}`];
          if (owner && owner !== id) ok = false;
        }
      }
      const marker = document.createElement("div");
      marker.className = ok ? "home-drop-ok" : "home-drop-bad";
      Object.assign(marker.style, {
        gridColumn: `${t.col + 1} / span ${Math.min(cs, t.info.cols - t.col)}`,
        gridRow: `${t.row + 1} / span ${Math.min(rs, t.info.rows - t.row)}`,
      });
      t.gridEl.appendChild(marker);
      this.marker = marker;
    },
    keyDown(e) {
      if (e.target.closest?.("input, textarea, select, [contenteditable]")) return;
      if (document.querySelector(".q-dialog, .q-menu")) return; // a dialog or a menu has the keys
      if (e.key === "Escape" && this.editing) this.$emit("escape");
      else if (!this.editing && e.key === "ArrowLeft") this.$emit("swipe", { direction: -1 });
      else if (!this.editing && e.key === "ArrowRight") this.$emit("swipe", { direction: 1 });
    },
  },
};
