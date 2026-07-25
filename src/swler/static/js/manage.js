// Compact station workspace and source/custom merge flow. Management results
// are rendered with DOM construction and textContent only.

import { fetchStations as refreshListen, store, subscribe } from "./state.js";
import { formatMHz, minutesToHHMM, tune } from "./radio.js";
import { openStationForm } from "./station_form.js";

let query = "";
let activeTag = "";
let showHidden = false;
let debounce = null;
let stations = [];
let selectedId = null;
let confirmAction = null;
let mergeCanonical = null;
let mergeCandidates = [];
let mergeSelected = null;
let mergeQuery = "";

const $ = (id) => document.getElementById(id);
const el = (tag, className = "", text = "") => {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  return node;
};

function status(text, kind = "") {
  const line = $("stations-status");
  line.className = `feedback ${kind}`.trim();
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
  await Promise.all([load(), refreshListen()]);
}

function stationMeta(station) {
  return [station.country, ...station.tags].filter(Boolean).join(" · ");
}

function appendLinkedNotes(container, notes) {
  container.append(document.createTextNode("Notes: "));
  const pattern = /https?:\/\/[^\s]+/g;
  let offset = 0;
  for (const match of notes.matchAll(pattern)) {
    container.append(document.createTextNode(notes.slice(offset, match.index)));
    let candidate = match[0];
    let suffix = "";
    while (/[),.;]$/.test(candidate)) {
      suffix = candidate.at(-1) + suffix;
      candidate = candidate.slice(0, -1);
    }
    try {
      const url = new URL(candidate);
      if (url.protocol !== "http:" && url.protocol !== "https:") throw new Error();
      const link = document.createElement("a");
      link.href = url.href;
      link.textContent = candidate;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      container.append(link);
    } catch {
      container.append(document.createTextNode(candidate));
    }
    container.append(document.createTextNode(suffix));
    offset = match.index + match[0].length;
  }
  container.append(document.createTextNode(notes.slice(offset)));
}

function sortedChannels(station) {
  return [...station.channels].sort(
    (a, b) => a.frequency_hz - b.frequency_hz || a.mode.localeCompare(b.mode),
  );
}

function addBadge(container, text, kind) {
  container.append(el("span", `badge badge-${kind}`, text));
}

function addStationBadges(container, station) {
  if (station.hidden) addBadge(container, "Hidden", "hidden");
  if (station.detached) addBadge(container, "Detached", "detached");
  if (station.source !== "user") addBadge(container, "From source", "source");
}

function scheduleWindow(entry) {
  if (entry.start_min === 0 && entry.end_min === 1440) return "Continuous";
  const start = minutesToHHMM(entry.start_min);
  const end = minutesToHHMM(entry.end_min);
  return `${start}–${end}`;
}

function scheduleSummary(channel) {
  const visible = channel.schedules.filter((entry) => !entry.hidden);
  if (visible.length === 0) return "Schedule unknown";
  return visible.map(scheduleWindow).join(", ");
}

function channelState(channel) {
  if (channel.hidden) return "Hidden";
  if (channel.on_air === true) return "On air";
  if (channel.on_air === false) return "Off air";
  return "Unknown";
}

function isTuned(channel) {
  return Boolean(
    store.radio &&
      store.radio.connected &&
      store.radio.frequency_hz === channel.frequency_hz &&
      store.radio.mode === channel.mode,
  );
}

function buildChannelTable(station) {
  const wrap = el("div", "frequency-table-wrap");
  const table = el("table", "frequency-table detail-table");
  const caption = el("caption", "visually-hidden", `${station.name} frequencies`);
  table.append(caption);
  const head = document.createElement("thead");
  const headRow = document.createElement("tr");
  for (const title of ["Frequency", "Mode", "Site / service", "Schedule (UTC)", "Status", ""]) {
    const th = el("th", "", title);
    th.scope = "col";
    headRow.append(th);
  }
  head.append(headRow);
  table.append(head);
  const body = document.createElement("tbody");
  for (const channel of sortedChannels(station)) {
    const row = $("tpl-frequency-row").content.firstElementChild.cloneNode(true);
    row.dataset.frequencyHz = String(channel.frequency_hz);
    row.dataset.mode = channel.mode;
    row.querySelector(".frequency-value").textContent = formatMHz(channel.frequency_hz);
    row.querySelector(".frequency-mode").textContent = channel.mode;
    row.querySelector(".frequency-label").textContent = channel.label ?? "";
    row.querySelector(".frequency-schedule").textContent = scheduleSummary(channel);
    const state = row.querySelector(".frequency-state");
    state.textContent = channelState(channel);
    if (channel.on_air === true && !channel.hidden) {
      state.prepend(el("span", "status-dot"));
    }
    if (isTuned(channel)) {
      row.classList.add("is-tuned");
      row.setAttribute("aria-current", "true");
    }
    const button = row.querySelector(".channel-tune");
    button.disabled =
      !(store.radio && store.radio.connected) ||
      (store.radio.capabilities?.discovered &&
        !store.radio.capabilities.modes.includes(channel.mode));
    button.setAttribute(
      "aria-label",
      `Tune ${formatMHz(channel.frequency_hz)} ${channel.mode}`,
    );
    button.addEventListener("click", () =>
      tune(channel.frequency_hz, channel.mode, button),
    );
    body.append(row);
  }
  table.append(body);
  wrap.append(table);
  return wrap;
}

function makeAction(text, className, handler) {
  const button = el("button", className, text);
  button.type = "button";
  button.addEventListener("click", handler);
  return button;
}

function buildActions(station) {
  const actions = el("div", "detail-actions");
  actions.append(
    makeAction("Edit", "secondary-action", () =>
      openStationForm(station, afterMutation),
    ),
  );
  if (station.source !== "user") {
    actions.append(
      makeAction("Merge duplicate", "secondary-action", () => openMerge(station)),
    );
  }
  actions.append(
    makeAction(station.hidden ? "Restore" : "Hide", "secondary-action", (event) =>
      station.hidden
        ? restore(station, event.currentTarget)
        : hide(station, event.currentTarget),
    ),
  );
  if (station.source === "user") {
    actions.append(
      makeAction("Delete", "secondary-action", () => confirmDelete(station)),
    );
  }
  return actions;
}

function buildDetail(station, mobile = false) {
  const detail = el("section", mobile ? "mobile-detail" : "");
  const head = el("header", "detail-head");
  const title = el("div", "detail-title");
  title.append(el("h3", "", station.name), el("p", "", stationMeta(station)));
  const badges = el("div", "detail-badges");
  addStationBadges(badges, station);
  title.append(badges);
  head.append(title, buildActions(station));
  detail.append(head);
  if (station.notes) {
    const notes = el("p", "detail-notes");
    appendLinkedNotes(notes, station.notes);
    detail.append(notes);
  }
  detail.append(buildChannelTable(station));
  return detail;
}

function renderIndex() {
  const list = $("stations-list");
  list.textContent = "";
  for (const station of stations) {
    const node = $("tpl-station-index-row").content.firstElementChild.cloneNode(true);
    node.querySelector(".station-name").textContent = station.name;
    node.querySelector(".station-sub").textContent = stationMeta(station);
    node.querySelector(".station-count").textContent = String(station.channels.length);
    const selected = station.id === selectedId;
    node.setAttribute("aria-current", String(selected));
    node.addEventListener("click", () => {
      selectedId = station.id;
      renderIndex();
      renderDesktopDetail();
    });
    list.append(node);
  }
}

function renderDesktopDetail() {
  const detail = $("station-detail");
  detail.textContent = "";
  const station = stations.find((entry) => entry.id === selectedId);
  if (!station) {
    detail.append(el("p", "empty", "Select a station to view its frequencies."));
    return;
  }
  detail.append(buildDetail(station));
}

function renderMobileList() {
  const list = $("stations-mobile-list");
  list.textContent = "";
  for (const station of stations) {
    const details = el("details", "mobile-station");
    const summary = document.createElement("summary");
    const title = el("span");
    title.append(el("strong", "station-name", station.name));
    title.append(
      el(
        "span",
        "station-sub",
        `${station.channels.length} frequenc${station.channels.length === 1 ? "y" : "ies"} · ${stationMeta(station)}`,
      ),
    );
    summary.append(title);
    details.append(summary, buildDetail(station, true));
    list.append(details);
  }
}

function renderWorkspace() {
  renderIndex();
  renderDesktopDetail();
  renderMobileList();
}

function updateWorkspaceRadioState() {
  const connected = Boolean(store.radio && store.radio.connected);
  for (const row of document.querySelectorAll(
    "#view-stations .frequency-row[data-frequency-hz]",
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
    row.querySelector(".channel-tune").disabled =
      !connected ||
      (store.radio?.capabilities?.discovered &&
        !store.radio.capabilities.modes.includes(row.dataset.mode));
  }
}

async function load() {
  const empty = $("stations-empty");
  try {
    const response = await fetch(buildUrl());
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    stations = (await response.json()).stations.sort((a, b) =>
      a.name.localeCompare(b.name, undefined, { sensitivity: "base" }),
    );
  } catch (err) {
    stations = [];
    $("stations-list").textContent = "";
    $("station-detail").textContent = "";
    $("stations-mobile-list").textContent = "";
    empty.hidden = false;
    empty.textContent = `Could not load stations: ${err.message}`;
    return;
  }
  if (!stations.some((station) => station.id === selectedId)) {
    selectedId = stations.length ? stations[0].id : null;
  }
  renderWorkspace();
  empty.hidden = stations.length !== 0;
  if (stations.length === 0) {
    empty.textContent =
      query || activeTag
        ? "No stations match the current filter."
        : "No stations yet. Use Add station to create one.";
  }
}

async function send(url, method, body, verb, button) {
  if (button) button.disabled = true;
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
    `Permanently delete "${station.name}" and its frequencies? This cannot be undone.`;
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

function mergeCandidateMatches(station) {
  if (!mergeQuery) return true;
  const text = [
    station.name,
    station.country ?? "",
    ...station.tags,
    ...station.channels.map((channel) => formatMHz(channel.frequency_hz)),
  ]
    .join(" ")
    .toLowerCase();
  return text.includes(mergeQuery.toLowerCase());
}

function renderMergeCandidates() {
  const container = $("merge-candidates");
  const visible = mergeCandidates.filter(mergeCandidateMatches);
  container.textContent = "";
  for (const station of visible) {
    const label = el("label", "merge-candidate");
    const radio = document.createElement("input");
    radio.type = "radio";
    radio.name = "merge-candidate";
    radio.value = String(station.id);
    radio.checked = mergeSelected && mergeSelected.id === station.id;
    radio.addEventListener("change", () => {
      mergeSelected = station;
      $("merge-confirm").checked = false;
      renderMergePreview();
    });
    const name = el("span", "", station.name);
    name.append(
      el(
        "small",
        "station-sub",
        `${station.country ?? "No country"} · ${station.channels.length} frequencies`,
      ),
    );
    label.append(radio, name, el("small", "", "Custom"));
    container.append(label);
  }
  $("merge-empty").hidden = visible.length !== 0;
}

function previewItem(list, term, description) {
  list.append(el("dt", "", term), el("dd", "", description));
}

function renderMergePreview() {
  const preview = $("merge-preview");
  const list = $("merge-preview-list");
  list.textContent = "";
  if (!mergeSelected || !mergeCanonical) {
    preview.hidden = true;
    $("merge-submit").disabled = true;
    return;
  }
  const canonicalKeys = new Set(
    mergeCanonical.channels.map((channel) => `${channel.frequency_hz}:${channel.mode}`),
  );
  const conflicts = mergeSelected.channels.filter((channel) =>
    canonicalKeys.has(`${channel.frequency_hz}:${channel.mode}`),
  );
  const moved = mergeSelected.channels.length - conflicts.length;
  previewItem(
    list,
    "Frequencies",
    `${moved} new; ${conflicts.length} matching frequency/mode ${
      conflicts.length === 1 ? "will be consolidated" : "will be consolidated"
    }`,
  );
  previewItem(
    list,
    "Schedules",
    `${mergeSelected.channels.reduce(
      (total, channel) => total + channel.schedules.length,
      0,
    )} available to transfer`,
  );
  previewItem(
    list,
    "Tags",
    mergeSelected.user_tags.length
      ? mergeSelected.user_tags.join(", ")
      : "No user tags to transfer",
  );
  previewItem(
    list,
    "Notes",
    mergeSelected.notes ? "Custom notes will be preserved" : "No notes to transfer",
  );
  preview.hidden = false;
  $("merge-submit").disabled = !$("merge-confirm").checked;
}

async function openMerge(station) {
  mergeCanonical = station;
  mergeSelected = null;
  mergeQuery = "";
  $("merge-search").value = "";
  $("merge-confirm").checked = false;
  $("merge-error").textContent = "";
  $("merge-canonical-name").textContent = station.name;
  $("merge-preview").hidden = true;
  $("merge-submit").disabled = true;
  $("merge-candidates").textContent = "";
  $("merge-empty").hidden = true;
  $("merge-dialog").showModal();
  try {
    const response = await fetch("/api/stations?hidden=include");
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    mergeCandidates = (await response.json()).stations
      .filter((entry) => entry.source === "user" && entry.id !== station.id)
      .sort((a, b) => a.name.localeCompare(b.name));
    renderMergeCandidates();
  } catch (err) {
    $("merge-error").textContent = `Could not load custom stations: ${err.message}`;
  }
}

function closeMerge() {
  $("merge-dialog").close();
}

async function submitMerge(event) {
  event.preventDefault();
  if (!mergeCanonical || !mergeSelected || !$("merge-confirm").checked) return;
  const submit = $("merge-submit");
  submit.disabled = true;
  $("merge-error").textContent = "";
  try {
    const response = await fetch(`/api/stations/${mergeCanonical.id}/merge`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ duplicate_id: mergeSelected.id }),
    });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) {
      $("merge-error").textContent = `Merge failed: ${body.detail ?? response.status}`;
      return;
    }
    const counts = body.counts;
    selectedId = body.station.id;
    closeMerge();
    status(
      `Merge complete: ${counts.channels_moved} frequencies moved, ` +
        `${counts.channels_consolidated} consolidated, ` +
        `${counts.schedules_moved} schedules moved, ` +
        `${counts.schedules_deduplicated} duplicate schedules removed, ` +
        `${counts.tags_added} tags added${counts.notes_merged ? ", notes preserved" : ""}.`,
      "ok",
    );
    await afterMutation();
  } catch {
    $("merge-error").textContent = "Merge failed: request error.";
  } finally {
    submit.disabled = !mergeSelected || !$("merge-confirm").checked;
  }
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
  $("confirm-ok").addEventListener("click", async () => {
    const action = confirmAction;
    confirmAction = null;
    $("confirm-dialog").close();
    if (action) await action();
  });
  $("confirm-cancel").addEventListener("click", () => $("confirm-dialog").close());
  $("confirm-dialog").addEventListener("close", () => {
    confirmAction = null;
  });
  $("merge-search").addEventListener("input", (event) => {
    mergeQuery = event.target.value.trim();
    renderMergeCandidates();
  });
  $("merge-confirm").addEventListener("change", renderMergePreview);
  $("merge-form").addEventListener("submit", submitMerge);
  $("merge-close").addEventListener("click", closeMerge);
  $("merge-cancel").addEventListener("click", closeMerge);
  // Radio SSE frames arrive every second. Update only row state; rebuilding
  // the workspace here would collapse disclosures and steal keyboard focus.
  subscribe(updateWorkspaceRadioState);
  load();
}
