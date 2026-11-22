// Keeps one <style> element in <head> with the CSS of the current theme (tgzr.libs.nice.tools.themes).
export default {
  template: `<span style="display: none"></span>`,
  props: { css: String },
  mounted() {
    this.style = document.createElement("style");
    this.style.dataset.tgzrTheme = "";
    this.style.textContent = this.css || "";
    document.head.appendChild(this.style);
  },
  watch: {
    css(value) {
      if (this.style) this.style.textContent = value || "";
    },
  },
  unmounted() {
    this.style?.remove();
  },
};
