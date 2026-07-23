// Grouped on-air directory. A station appears once with every active receive
// frequency below it. Source/user text is assigned only through textContent.

import { store, subscribe } from "./state.js";
import { formatMHz, minutesToHHMM, tune } from "./radio.js";

let activeTag = "";
let query = "";
let renderedStations = null;
let renderedLoaded = null;
let renderedError = null;

const DAY_LETTERS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

export function scheduleWindow(entry) {
  if (entry.start_min === 0 && entry.end_min === 1440) return "Continuous";
  return `${minutesToHHMM(entry.start_min)}–${minutesToHHMM(entry.end_min)}`;
}

function scheduleSummary(schedules) {
  if (schedules.length === 0) return "Schedule unknown";
  return schedules
    .map((entry) => {
      const window = scheduleWindow(entry);
      if (entry.days_mask === 127) return window;
      const days = DAY_LETTERS.filter((_, i) => entry.days_mask & (1 << i));
      return `${days.join("/")} ${window}`;
    })
    .join(", ");
}

function onAirGroups() {
  return store.stations
    .map((station) => ({
      station,
      channels: station.channels
        .filter((channel) => channel.on_air === true)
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

function renderFrequency(channel) {
  const row = document
    .getElementById("tpl-frequency-row")
    .content.firstElementChild.cloneNode(true);
  row.dataset.frequencyHz = String(channel.frequency_hz);
  row.dataset.mode = channel.mode;
  row.querySelector(".frequency-value").textContent = formatMHz(channel.frequency_hz);
  row.querySelector(".frequency-mode").textContent = channel.mode;
  row.querySelector(".frequency-label").textContent = channel.label ?? "";
  row.querySelector(".frequency-schedule").textContent = scheduleSummary(
    channel.schedules,
  );
  if (isTuned(channel)) {
    row.classList.add("is-tuned");
    row.setAttribute("aria-current", "true");
  }
  const tuneButton = row.querySelector(".channel-tune");
  tuneButton.disabled = !(store.radio && store.radio.connected);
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
    .getElementById("tpl-onair-station")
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

function emptyMessage(total) {
  if (!store.stationsLoaded) return "Loading stations…";
  if (store.stationsError) return `Could not load stations: ${store.stationsError}`;
  if (store.stations.length === 0) {
    return "The station catalog is empty. Use manual tuning below.";
  }
  if (total === 0) {
    return "No cataloged station is scheduled on air now. Use manual tuning below.";
  }
  return "No stations match the current filter.";
}

function render() {
  const list = document.getElementById("onair-list");
  const empty = document.getElementById("onair-empty");
  const groups = onAirGroups();
  const visible = groups.filter(matches);
  list.textContent = "";
  for (const group of visible) list.append(renderGroup(group));
  const message = visible.length === 0 ? emptyMessage(groups.length) : "";
  empty.hidden = message === "";
  empty.textContent = message;
  renderedStations = store.stations;
  renderedLoaded = store.stationsLoaded;
  renderedError = store.stationsError;
}

function updateRadioState() {
  const connected = Boolean(store.radio && store.radio.connected);
  for (const row of document.querySelectorAll(
    "#onair-list .frequency-row[data-frequency-hz]",
  )) {
    const tuned = Boolean(
      connected &&
        Number(row.dataset.frequencyHz) === store.radio.frequency_hz &&
        row.dataset.mode === store.radio.mode,
    );
    row.classList.toggle("is-tuned", tuned);
    if (tuned) {
      row.setAttribute("aria-current", "true");
    } else {
      row.removeAttribute("aria-current");
    }
    row.querySelector(".channel-tune").disabled = !connected;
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
    // One-second radio status frames must not rebuild focused controls.
    updateRadioState();
  }
}

export function initStations() {
  for (const chip of document.querySelectorAll(".chip")) {
    chip.addEventListener("click", () => {
      for (const other of document.querySelectorAll(".chip")) {
        other.setAttribute("aria-pressed", "false");
      }
      chip.setAttribute("aria-pressed", "true");
      activeTag = chip.dataset.tag;
      render();
    });
  }
  document.getElementById("search").addEventListener("input", (event) => {
    query = event.target.value.trim();
    render();
  });
  subscribe(onStoreUpdate);
  setInterval(() => {
    if (store.sse === "open") {
      import("./state.js").then((mod) => mod.fetchStations());
    }
  }, 60000);
}
