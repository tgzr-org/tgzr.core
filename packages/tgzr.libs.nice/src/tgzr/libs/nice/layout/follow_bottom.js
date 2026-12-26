// Vue component for tgzr.libs.nice.layout.follow_bottom.FollowBottom.
// Put inside a ui.scroll_area (after its content): keeps it scrolled to the bottom while the
// content grows or the area resizes (new rows, images that load late, an area that was hidden),
// unless the reader scrolled up: then it stays where they are, also when the content is drawn
// again. stick() scrolls to the bottom and follows again.
const NEAR = 40; // px from the bottom that still counts as "at the bottom"

export default {
  template: `<div class="tgzr-follow-bottom" style="height:0; width:100%"></div>`,
  mounted() {
    this.box = this.$el.closest(".q-scrollarea__container");
    const content = this.$el.closest(".q-scrollarea__content");
    if (!this.box) return; // not in a scroll area: nothing to follow
    this.following = true;
    this.last = 0; // where the reader is
    this.onScroll = () => {
      this.last = this.box.scrollTop;
      if (this.programmatic) return; // our own scroll: stay following
      const left = this.box.scrollHeight - this.box.scrollTop - this.box.clientHeight;
      this.following = left <= NEAR;
    };
    this.box.addEventListener("scroll", this.onScroll, { passive: true });
    this.observer = new ResizeObserver(() => this.following && this.toBottom());
    this.observer.observe(this.box);
    if (content) this.observer.observe(content);
    // Drawing the rows again empties the area for a moment, which may send it back to the top:
    // put the reader back where they were (before anything is painted), at the bottom or not.
    // The ResizeObserver cannot do it: rows drawn again with the same height resize nothing.
    this.redrawn = new MutationObserver(() => {
      if (this.box.scrollTop !== this.last) this.box.scrollTop = this.last;
    });
    if (content) this.redrawn.observe(content, { childList: true, subtree: true });
    this.toBottom();
  },
  unmounted() {
    this.observer?.disconnect();
    this.redrawn?.disconnect();
    this.box?.removeEventListener("scroll", this.onScroll);
  },
  methods: {
    toBottom() {
      if (!this.box) return;
      this.programmatic = true;
      this.box.scrollTop = this.box.scrollHeight;
      this.last = this.box.scrollTop;
      requestAnimationFrame(() => (this.programmatic = false));
    },
    stick() {
      this.following = true;
      this.toBottom();
    },
    release() {
      this.following = false;
    },
  },
};
