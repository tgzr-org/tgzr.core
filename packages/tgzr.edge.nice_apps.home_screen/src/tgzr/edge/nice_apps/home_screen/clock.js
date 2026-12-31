// Vue component for tgzr.edge.nice_apps.home_screen.widgets.ClockFace: the time and the date.
//
// It ticks in the browser. A label the server changes every second would make the browser
// build the whole page again each time, which fills the memory while the home stays open.
const DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const two = (n) => String(n).padStart(2, "0");

export default {
  template: `<div><div :style="time_style">{{ time }}</div><div v-if="date" :style="date_style">{{ day }}</div></div>`,
  props: {
    seconds: Boolean,
    date: Boolean,
    time_style: String,
    date_style: String,
  },
  data() {
    return { time: "", day: "" };
  },
  watch: {
    seconds() {
      this.show();
    },
  },
  created() {
    this.show();
  },
  mounted() {
    this.wait();
  },
  unmounted() {
    clearTimeout(this.timer);
  },
  methods: {
    show() {
      const now = new Date();
      this.time = `${two(now.getHours())}:${two(now.getMinutes())}` + (this.seconds ? `:${two(now.getSeconds())}` : "");
      this.day = `${DAYS[now.getDay()]} ${two(now.getDate())} ${MONTHS[now.getMonth()]}`;
    },
    // Again when the next second starts.
    wait() {
      this.timer = setTimeout(() => {
        this.show();
        this.wait();
      }, 1005 - (Date.now() % 1000));
    },
  },
};
