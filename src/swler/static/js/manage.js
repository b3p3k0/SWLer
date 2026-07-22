// Stations management screen: server-side filtered list plus add / edit /
// hide / restore / delete actions. Delete (custom only) is confirmed in a
// native <dialog>. Every mutation refetches this list and the shared store so
// the Listen view stays in sync. Text is set via textContent / template clone.

import { fetchStations as refreshListen } from "./state.js";
import { formatMHz } from "./radio.js";
import { openStationForm } from "./station_form.js";

let query = "";
let activeTag = "";
let showHidden = false;
let debounce = null;
// Single replaceable confirmation action: set when the dialog opens, cleared
// on close/cancel/Escape and consumed exactly once — stale destructive
// handlers can never accumulate across canceled dialogs.
let confirmAction = null;

const $ = (id) => document.getElementById(id);

function status(text, kind = "") {
  const line = $("stations-status");
  line.className = `tune-status ${kind}`.trim();
  line.textContent = text;
}

function buildUrl() {
  const params = new URLSearchParams();
  if (query) params.set("q", query);
  if (activeTag) params.set("tag", activeTag);
  params.set("hidden", showHidden ? "include" : "exclude");
  return `/api/stations?${params.toString()}`;
}

async function afterMutation() {
  await load();
  refreshListen(); // keep the Listen tab's on-air cards current
}

function addBadge(container, text, kind) {
  const badge = document.createElement("span");
  badge.className = `badge badge-${kind}`;
  badge.textContent = text;
  container.append(badge);
}

function channelSummary(station) {
  const parts = station.channels.map(
    (c) => `${formatMHz(c.frequency_hz)} ${c.mode}${c.hidden ? " (hidden)" : ""}`,
  );
  return parts.join(" · ") || "No channels";
}

function renderRow(station) {
  const node = $("tpl-station-row").content.firstElementChild.cloneNode(true);
  node.querySelector(".station-name").textContent = station.name;
  const sub = [station.country, ...station.tags].filter(Boolean).join(" · ");
  node.querySelector(".station-sub").textContent =
    `${sub ? sub + " — " : ""}${channelSummary(station)}`;
  const badges = node.querySelector(".station-badges");
  if (station.hidden) addBadge(badges, "Hidden", "hidden");
  if (station.detached) addBadge(badges, "Detached", "detached");
  if (station.source !== "user") addBadge(badges, "From source", "source");

  node.querySelector(".btn-edit").addEventListener("click", () =>
    openStationForm(station, afterMutation),
  );
  const hideButton = node.querySelector(".btn-hide");
  hideButton.textContent = station.hidden ? "Restore" : "Hide";
  hideButton.addEventListener("click", () =>
    station.hidden ? restore(station, hideButton) : hide(station, hideButton),
  );
  const deleteButton = node.querySelector(".btn-delete");
  if (station.source === "user") {
    deleteButton.addEventListener("click", () => confirmDelete(station));
  } else {
    deleteButton.hidden = true; // source records hide, they are never deleted
  }
  return node;
}

async function load() {
  const list = $("stations-list");
  const empty = $("stations-empty");
  let stations = [];
  try {
    const response = await fetch(buildUrl());
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    stations = (await response.json()).stations;
  } catch (err) {
    list.textContent = "";
    empty.hidden = false;
    empty.textContent = `Could not load stations: ${err.message}`;
    return;
  }
  list.textContent = "";
  for (const station of stations) list.append(renderRow(station));
  empty.hidden = stations.length !== 0;
  if (stations.length === 0) {
    empty.textContent = query || activeTag
      ? "No stations match the current filter."
      : "No stations yet. Use Add station to create one.";
  }
}

async function send(url, method, body, verb, button) {
  if (button) button.disabled = true; // no double-submit while pending
  try {
    const response = await fetch(url, {
      method,
      headers: { "Content-Type": "application/json" },
      body,
    });
    if (response.ok) {
      status(`${verb} succeeded.`, "ok");
      await afterMutation();
    } else {
      const detail = (await response.json().catch(() => ({}))).detail;
      status(`${verb} failed: ${detail ?? response.status}`, "err");
    }
  } catch {
    status(`${verb} failed: request error.`, "err");
  } finally {
    if (button) button.disabled = false;
  }
}

const hide = (station, button) =>
  send(
    `/api/stations/${station.id}`,
    "PATCH",
    JSON.stringify({ hidden: true }),
    "Hide",
    button,
  );
const restore = (station, button) =>
  send(`/api/stations/${station.id}/restore`, "POST", "{}", "Restore", button);

function confirmDelete(station) {
  $("confirm-text").textContent =
    `Permanently delete "${station.name}" and its channels? This cannot be undone.`;
  confirmAction = () =>
    send(
      `/api/stations/${station.id}`,
      "DELETE",
      "{}",
      "Delete",
      $("confirm-ok"),
    );
  $("confirm-dialog").showModal();
}

export function initManage() {
  $("btn-add-station").addEventListener("click", () =>
    openStationForm(null, afterMutation),
  );
  $("stations-search").addEventListener("input", (event) => {
    query = event.target.value.trim();
    clearTimeout(debounce);
    debounce = setTimeout(load, 200);
  });
  $("show-hidden").addEventListener("change", (event) => {
    showHidden = event.target.checked;
    load();
  });
  for (const chip of document.querySelectorAll(".mchip")) {
    chip.addEventListener("click", () => {
      for (const other of document.querySelectorAll(".mchip")) {
        other.setAttribute("aria-pressed", "false");
      }
      chip.setAttribute("aria-pressed", "true");
      activeTag = chip.dataset.tag;
      load();
    });
  }
  // One permanent OK listener; the pending action is consumed exactly once.
  $("confirm-ok").addEventListener("click", async () => {
    const action = confirmAction;
    confirmAction = null;
    $("confirm-dialog").close();
    if (action) await action();
  });
  $("confirm-cancel").addEventListener("click", () => $("confirm-dialog").close());
  // Cancel or Escape clears the pending destructive action.
  $("confirm-dialog").addEventListener("close", () => {
    confirmAction = null;
  });
  load();
}
