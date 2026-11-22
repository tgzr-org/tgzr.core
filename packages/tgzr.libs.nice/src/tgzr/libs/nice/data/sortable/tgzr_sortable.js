// Vue component for tgzr.libs.nice.data.sortable.Sortable.
// The element itself is the flex container; SortableJS (vendored in ./sortablejs) reorders its children.
export default {
  template: `<div><slot></slot></div>`,
  props: {
    options: Object,
  },
  async mounted() {
    const { default: Sortable } = await import("tgzr.libs.nice-sortablejs");
    if (this.$el === undefined || !this.$el.isConnected) return; // unmounted while loading
    this.sortable = Sortable.create(this.$el, {
      ...this.options,
      onEnd: (evt) => this.onEnd(evt),
    });
  },
  unmounted() {
    this.sortable?.destroy();
    this.sortable = null;
  },
  methods: {
    elementId(el) {
      // NiceGUI renders element <id> with the html id "c<id>"
      const id = parseInt(el?.id?.substring(1));
      return isNaN(id) ? null : id;
    },
    onEnd(evt) {
      const fromId = this.elementId(evt.from);
      const toId = this.elementId(evt.to);
      const itemId = this.elementId(evt.item);
      if (fromId === null || toId === null || itemId === null) return;
      if (fromId === toId && evt.oldIndex === evt.newIndex) return;
      // SortableJS already moved the DOM node: update the client-side slot ids the same way,
      // so that Vue's virtual DOM agrees with the DOM before the server confirms the move.
      const fromSlot = mounted_app?.elements?.[fromId]?.slots?.default;
      const toSlot = mounted_app?.elements?.[toId]?.slots?.default;
      if (fromSlot?.ids && toSlot?.ids) {
        const index = fromSlot.ids.indexOf(itemId);
        if (index >= 0) fromSlot.ids.splice(index, 1);
        toSlot.ids.splice(evt.newIndex, 0, itemId);
      }
      this.$emit("sortend", {
        item_id: itemId,
        from_id: fromId,
        to_id: toId,
        old_index: evt.oldIndex,
        new_index: evt.newIndex,
      });
    },
  },
  watch: {
    options: {
      deep: true,
      handler(options) {
        if (!this.sortable) return;
        Object.entries(options).forEach(([key, value]) => this.sortable.option(key, value));
      },
    },
  },
};
