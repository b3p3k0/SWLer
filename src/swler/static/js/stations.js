// On-air cards, category chips, and search. The Listen view flattens the
// catalog to one card per channel and shows ONLY channels whose on_air is
// true — false or null (unknown) must never be implied on-air. All text is
// set via textContent; cards come from a cloned <template>.

import { store, subscribe } from "./state.js";
import { formatMHz, minutesToHHMM, tune } from "./radio.js";

let activeTag = "";
let query = "";

const DAY_LETTERS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

export function scheduleWindow(entry) {
  if (entry.start_min === 0 && entry.end_min === 1440) return "Continuous";
  return `${minutesToHHMM(entry.start_min)}–${minutesToHHMM(entry.end_min)} UTC`;
}

function scheduleSummary(schedules) {
  const parts = schedules.map((entry) => {
    const window = scheduleWindow(entry);
    if (entry.days_mask === 127) return window;
    const days = DAY_LETTERS.filter((_, i) => entry.days_mask & (1 << i));
    return `${days.join("/")} ${window}`;
  });
  return `UTC schedule: ${parts.join(", ")}`;
}

function onAirCards() {
  const cards = [];
  for (const station of store.stations) {
    for (const channel of station.channels) {
      if (channel.on_air !== true) continue; // tri-state: only true is on air
      cards.push({ station, channel });
    }
  }
  return cards;
}

function matches(card) {
  if (activeTag && !card.station.tags.includes(activeTag)) return false;
  if (!query) return true;
  const haystack = [
    card.station.name,
    card.station.country ?? "",
    card.channel.label ?? "",
    formatMHz(card.channel.frequency_hz),
    ...card.station.tags,
  ]
    .join(" ")
    .toLowerCase();
  return haystack.includes(query.toLowerCase());
}

function emptyMessage(total) {
  if (!store.stationsLoaded) return "Loading stations…";
  if (store.stationsError) return `Could not load stations: ${store.stationsError}`;
  if (store.stations.length === 0) {
    return "The catalog is empty — station seeds arrive in a later update. Use manual tuning below.";
  }
  if (total === 0) {
    return "No cataloged station has a schedule on the air right now. Use manual tuning below.";
  }
  return "No stations match the current filter.";
}

function render() {
  const list = document.getElementById("onair-list");
  const empty = document.getElementById("onair-empty");
  const template = document.getElementById("tpl-card");
  const cards = onAirCards();
  const visible = cards.filter(matches);
  list.textContent = "";
  for (const card of visible) {
    const node = template.content.firstElementChild.cloneNode(true);
    node.querySelector(".card-name").textContent = card.station.name;
    node.querySelector(".card-freq").textContent =
      `${formatMHz(card.channel.frequency_hz)} · ${card.channel.mode}`;
    const meta = [card.channel.label, card.station.country, ...card.station.tags]
      .filter(Boolean)
      .join(" · ");
    node.querySelector(".card-meta").textContent = meta;
    node.querySelector(".card-schedule").textContent = scheduleSummary(
      card.channel.schedules,
    );
    const tuneButton = node.querySelector(".card-tune");
    tuneButton.disabled = !(store.radio && store.radio.connected);
    tuneButton.addEventListener("click", () =>
      tune(card.channel.frequency_hz, card.channel.mode, tuneButton),
    );
    list.append(node);
  }
  const message = visible.length === 0 ? emptyMessage(cards.length) : "";
  empty.hidden = message === "";
  empty.textContent = message;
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
  subscribe(render);
  // Re-evaluate on_air windows periodically without hammering the server.
  setInterval(() => {
    if (store.sse === "open") {
      import("./state.js").then((mod) => mod.fetchStations());
    }
  }, 60000);
}
