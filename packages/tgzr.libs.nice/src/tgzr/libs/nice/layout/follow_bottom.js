// Vue component for tgzr.libs.nice.layout.follow_bottom.FollowBottom.
// Put inside a ui.scroll_area (after its content): keeps it scrolled to the bottom while the
// content grows or the area resizes (new rows, images that load late, an area that was hidden),
// unless the reader scrolled up. stick() scrolls to the bottom and follows again.
const NEAR = 40; // px from the bottom that still counts as "at the bottom"

export default {
  template: `<div class="tgzr-follow-bottom" style="height:0; width:100%"></div>`,
  mounted() {
    this.box = this.$el.closest(".q-scrollarea__container");
    const content = this.$el.closest(".q-scrollarea__content");
    if (!this.box) return; // not in a scroll area: nothing to follow
    this.following = true;
    this.onScroll = () => {
      if (this.programmatic) return; // our own scroll: stay following
      const left = this.box.scrollHeight - this.box.scrollTop - this.box.clientHeight;
      this.following = left <= NEAR;
    };
    this.box.addEventListener("scroll", this.onScroll, { passive: true });
    this.observer = new ResizeObserver(() => this.following && this.toBottom());
    this.observer.observe(this.box);
    if (content) this.observer.observe(content);
    this.toBottom();
  },
  unmounted() {
    this.observer?.disconnect();
    this.box?.removeEventListener("scroll", this.onScroll);
  },
  methods: {
    toBottom() {
      if (!this.box) return;
      this.programmatic = true;
      this.box.scrollTop = this.box.scrollHeight;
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
