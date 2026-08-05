// Layered station directory. Source/user text is assigned only through
// textContent; on-air/up-next/watch classification comes from the server.

import { store, subscribe } from "./state.js";
import { formatMHz, minutesToHHMM, tune } from "./radio.js";

let activeTag = "";
let query = "";
let renderedStations = null;
let renderedLoaded = null;
let renderedError = null;

export function getListenFilters() {
  return { q: query, tag: activeTag };
}

export function quickScanChannels(includeWatch = false) {
  const states = includeWatch ? new Set(["on_air", "watch"]) : new Set(["on_air"]);
  return store.stations.flatMap((station) => {
    if (!matches({ station, channels: station.channels })) return [];
    return station.channels.filter((channel) => states.has(channel.schedule_state));
  });
}

const DAY_LETTERS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const SECTIONS = [
  { state: "on_air", list: "onair-list", empty: "onair-empty" },
  {
    state: "up_next",
    list: "up-next-list",
    empty: "up-next-empty",
    disclosure: "up-next-section",
    count: "up-next-count",
  },
  {
    state: "watch",
    list: "watch-list",
    empty: "watch-empty",
    disclosure: "watch-section",
    count: "watch-count",
  },
];

export function scheduleWindow(entry) {
  if (entry.start_min === 0 && entry.end_min === 1440) return "Continuous";
  return `${minutesToHHMM(entry.start_min)}–${minutesToHHMM(entry.end_min)}`;
}

function scheduleSummary(schedules) {
  if (schedules.length === 0) return "Unscheduled";
  return schedules
    .map((entry) => {
      const window = scheduleWindow(entry);
      if (entry.days_mask === 127) return window;
      const days = DAY_LETTERS.filter((_, i) => entry.days_mask & (1 << i));
      return `${days.join("/")} ${window}`;
    })
    .join(", ");
}

function sectionGroups(state) {
  return store.stations
    .map((station) => ({
      station,
      channels: station.channels
        .filter((channel) => channel.schedule_state === state)
        .sort((a, b) => a.frequency_hz - b.frequency_hz || a.mode.localeCompare(b.mode)),
    }))
    .filter((group) => group.channels.length > 0)
    .sort((a, b) =>
      a.station.name.localeCompare(b.station.name, undefined, { sensitivity: "base" }),
    );
}

function matches(group) {
  if (activeTag && !group.station.tags.includes(activeTag)) return false;
  if (!query) return true;
  const haystack = [
    group.station.name,
    group.station.country ?? "",
    ...group.station.tags,
    ...group.channels.flatMap((channel) => [
      channel.label ?? "",
      formatMHz(channel.frequency_hz),
      String(channel.frequency_hz),
    ]),
  ]
    .join(" ")
    .toLowerCase();
  return haystack.includes(query.toLowerCase());
}

function isTuned(channel) {
  return Boolean(
    store.radio &&
      store.radio.connected &&
      store.radio.frequency_hz === channel.frequency_hz &&
      store.radio.mode === channel.mode,
  );
}

function nextLabel(iso) {
  if (!iso) return "Upcoming";
  const date = new Date(iso);
  const day = new Intl.DateTimeFormat(undefined, {
    weekday: "short",
    timeZone: "UTC",
  }).format(date);
  const time = `${String(date.getUTCHours()).padStart(2, "0")}${String(
    date.getUTCMinutes(),
  ).padStart(2, "0")}`;
  return `${day} ${time} UTC`;
}

function stateLabel(channel) {
  if (channel.schedule_state === "on_air") return "On air";
  if (channel.schedule_state === "up_next") return nextLabel(channel.next_on_air_at);
  return "Watch";
}

function renderFrequency(channel) {
  const row = document
    .getElementById("tpl-frequency-row")
    .content.firstElementChild.cloneNode(true);
  row.dataset.channelId = String(channel.id);
  row.dataset.frequencyHz = String(channel.frequency_hz);
  row.dataset.mode = channel.mode;
  row.dataset.scheduleState = channel.schedule_state;
  row.querySelector(".frequency-value").textContent = formatMHz(channel.frequency_hz);
  row.querySelector(".frequency-mode").textContent = channel.mode;
  row.querySelector(".frequency-label").textContent = channel.label ?? "";
  row.querySelector(".frequency-schedule").textContent = scheduleSummary(
    channel.schedules,
  );
  row.querySelector(".state-label").textContent = stateLabel(channel);
  if (isTuned(channel)) {
    row.classList.add("is-tuned");
    row.setAttribute("aria-current", "true");
  }
  if (store.scan?.state !== "idle" && store.scan?.current?.channel_id === channel.id) {
    row.classList.add("is-scan-current");
    const label = document.createElement("span");
    label.className = "scan-row-label";
    label.textContent = store.scan.state === "paused" ? "Scan paused here" : "Scanning";
    row.querySelector(".frequency-value").append(label);
  }
  const tuneButton = row.querySelector(".channel-tune");
  tuneButton.disabled =
    !(store.radio && store.radio.connected) ||
    (store.radio.capabilities?.discovered &&
      !store.radio.capabilities.modes.includes(channel.mode));
  tuneButton.setAttribute(
    "aria-label",
    `Tune ${formatMHz(channel.frequency_hz)} ${channel.mode}`,
  );
  tuneButton.addEventListener("click", () =>
    tune(channel.frequency_hz, channel.mode, tuneButton),
  );
  return row;
}

function renderGroup(group) {
  const node = document
    .getElementById("tpl-directory-station")
    .content.firstElementChild.cloneNode(true);
  node.querySelector(".group-name").textContent = group.station.name;
  node.querySelector(".group-meta").textContent = [
    group.station.country,
    ...group.station.tags,
  ]
    .filter(Boolean)
    .join(" · ");
  const body = node.querySelector("tbody");
  for (const channel of group.channels) body.append(renderFrequency(channel));
  return node;
}

function emptyMessage(state, allCount) {
  if (!store.stationsLoaded) return "Loading stations…";
  if (store.stationsError) return `Could not load stations: ${store.stationsError}`;
  if (store.stations.length === 0) {
    return "The station catalog is empty. Use manual tuning below.";
  }
  if (allCount > 0) return "No stations match the current filter.";
  if (state === "on_air") return "No cataloged station is scheduled on air now.";
  if (state === "up_next") return "Nothing scheduled in the next seven days.";
  return "No unscheduled watch frequencies are cataloged.";
}

function renderSection(section) {
  const list = document.getElementById(section.list);
  const empty = document.getElementById(section.empty);
  const groups = sectionGroups(section.state);
  const visible = groups.filter(matches);
  list.textContent = "";
  for (const group of visible) list.append(renderGroup(group));
  const message = visible.length === 0 ? emptyMessage(section.state, groups.length) : "";
  empty.hidden = message === "";
  empty.textContent = message;
  if (section.count) {
    const count = visible.reduce((total, group) => total + group.channels.length, 0);
    document.getElementById(section.count).textContent = `(${count})`;
  }
  if (query && visible.length > 0 && section.disclosure) {
    document.getElementById(section.disclosure).open = true;
  }
}

function render() {
  for (const section of SECTIONS) renderSection(section);
  renderedStations = store.stations;
  renderedLoaded = store.stationsLoaded;
  renderedError = store.stationsError;
}

function updateRadioState() {
  const connected = Boolean(store.radio && store.radio.connected);
  for (const row of document.querySelectorAll(
    ".station-list .frequency-row[data-frequency-hz]",
  )) {
    const tuned = Boolean(
      connected &&
        Number(row.dataset.frequencyHz) === store.radio.frequency_hz &&
        row.dataset.mode === store.radio.mode,
    );
    row.classList.toggle("is-tuned", tuned);
    const scanCurrent =
      store.scan?.state !== "idle" &&
      store.scan?.current?.channel_id === Number(row.dataset.channelId);
    row.classList.toggle("is-scan-current", scanCurrent);
    let scanLabel = row.querySelector(".scan-row-label");
    if (scanCurrent && !scanLabel) {
      scanLabel = document.createElement("span");
      scanLabel.className = "scan-row-label";
      row.querySelector(".frequency-value").append(scanLabel);
    }
    if (scanLabel) {
      scanLabel.textContent =
        store.scan?.state === "paused" ? "Scan paused here" : "Scanning";
      scanLabel.hidden = !scanCurrent;
    }
    if (tuned) {
      row.setAttribute("aria-current", "true");
    } else {
      row.removeAttribute("aria-current");
    }
    row.querySelector(".channel-tune").disabled =
      !connected ||
      (store.radio?.capabilities?.discovered &&
        !store.radio.capabilities.modes.includes(row.dataset.mode));
  }
}

function onStoreUpdate() {
  if (
    renderedStations !== store.stations ||
    renderedLoaded !== store.stationsLoaded ||
    renderedError !== store.stationsError
  ) {
    render();
  } else {
    updateRadioState();
  }
}

export function initStations() {
  for (const chip of document.querySelectorAll("#listen-filters .chip")) {
    chip.addEventListener("click", () => {
      for (const other of document.querySelectorAll("#listen-filters .chip")) {
        other.setAttribute("aria-pressed", "false");
      }
      chip.setAttribute("aria-pressed", "true");
      activeTag = chip.dataset.tag;
      render();
      window.dispatchEvent(new Event("swler:listen-filter"));
    });
  }
  document.getElementById("search").addEventListener("input", (event) => {
    query = event.target.value.trim();
    render();
    window.dispatchEvent(new Event("swler:listen-filter"));
  });
  subscribe(onStoreUpdate);
  setInterval(() => {
    const focusedDirectory = document.activeElement?.closest(".station-list");
    if (store.sse === "open" && !focusedDirectory) {
      import("./state.js").then((mod) => mod.fetchStations());
    }
  }, 60000);
}
