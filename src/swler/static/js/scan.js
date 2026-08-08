// Shared catalog-audition controls and the server-persistent Scan Set builder.

import { ensureListening } from "./audio.js";
import { passbandForMode } from "./receiver.js";
import { getListenFilters, quickScanChannels } from "./stations.js";
import { fetchScanSets, store, subscribe, update } from "./state.js";
import { formatMHz } from "./radio.js";

const $ = (id) => document.getElementById(id);
const MODES = ["AM", "USB", "LSB", "CW"];
const PREFS = {
  dwell: "swler.scan.dwell",
  loop: "swler.scan.loop",
  watch: "swler.scan.include_watch",
  categoryWatch: "swler.scan.category_watch",
  categoryTags: "swler.scan.category_tags",
};

let selectedTags = new Set();
let selectedSetId = null;
let creatingSet = false;
let draftChannelIds = [];
let draftKind = "channels";
let draftSetTags = new Set();
let libraryQuery = "";
let setQuery = "";
const openLibraryStations = new Set();
let draggedIndex = null;
let renderedSets = null;
let renderedStations = null;

function textElement(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  node.textContent = text;
  return node;
}

function safeLocalGet(key, fallback) {
  try {
    return localStorage.getItem(key) ?? fallback;
  } catch {
    return fallback;
  }
}

function safeLocalSet(key, value) {
  try {
    localStorage.setItem(key, value);
  } catch {
    /* Preferences are optional. */
  }
}

function setFeedback(id, message, kind = "") {
  const node = $(id);
  node.className = `feedback ${kind}`.trim();
  node.textContent = message;
}

function currentSet() {
  return store.scanSets.find((item) => item.id === selectedSetId) ?? null;
}

function channelById(id) {
  for (const station of store.stations) {
    const channel = station.channels.find((entry) => entry.id === id);
    if (channel) return { station, channel };
  }
  return null;
}

function passbands() {
  return Object.fromEntries(
    MODES.map((mode) => [mode, passbandForMode(mode)]).filter(
      ([, passband]) => passband != null,
    ),
  );
}

function sourcePayload() {
  const value = $("scan-source").value;
  if (value === "quick") {
    const filters = getListenFilters();
    return {
      kind: "quick",
      q: filters.q,
      tag: filters.tag || null,
      include_watch: $("scan-include-watch").checked,
    };
  }
  if (value === "category") {
    return {
      kind: "category",
      tags: [...selectedTags],
      include_watch: $("scan-include-watch").checked,
    };
  }
  return { kind: "set", scan_set_id: Number(value) };
}

function categoryChannelsFor(tags, includeWatch) {
  const wanted = tags instanceof Set ? tags : new Set(tags);
  const states = includeWatch
    ? new Set(["on_air", "watch"])
    : new Set(["on_air"]);
  return store.stations.flatMap((station) => {
    if (!station.tags.some((tag) => wanted.has(tag))) return [];
    return station.channels.filter((channel) =>
      states.has(channel.schedule_state)
    );
  });
}

function categoryScanChannels(includeWatch) {
  return categoryChannelsFor(selectedTags, includeWatch);
}

function syncWatchCheckbox() {
  const category = $("scan-source").value === "category";
  $("scan-include-watch").checked = category
    ? safeLocalGet(PREFS.categoryWatch, "true") === "true"
    : safeLocalGet(PREFS.watch, "false") === "true";
}

async function request(url, options) {
  const response = await fetch(url, options);
  let body = {};
  try {
    body = await response.json();
  } catch {
    /* 204 has no body. */
  }
  if (!response.ok) throw new Error(body.detail ?? `HTTP ${response.status}`);
  return body;
}

async function startScan(source, dwell, loop, statusId) {
  if (!store.radio?.connected) {
    setFeedback(statusId, "Connect the radio before starting a scan.", "err");
    return;
  }
  const replaceActive = store.scan?.state && store.scan.state !== "idle";
  if (
    replaceActive &&
    !window.confirm("A scan is already active. Replace it with this queue?")
  ) {
    return;
  }
  ensureListening();
  setFeedback(statusId, "Starting scan…");
  try {
    const state = await request("/api/scan/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        source,
        dwell_seconds: Number(dwell),
        loop,
        replace_active: Boolean(replaceActive),
        passbands: passbands(),
      }),
    });
    acceptScanResponse(state);
    setFeedback(statusId, "");
    renderRun();
  } catch (error) {
    setFeedback(statusId, `Could not start scan: ${error.message}`, "err");
  }
}

async function control(action) {
  try {
    const state = await request("/api/scan/control", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action }),
    });
    acceptScanResponse(state);
    renderRun();
  } catch (error) {
    $("scan-message").textContent = `Scan control failed: ${error.message}`;
  }
}

function acceptScanResponse(state) {
  if (
    store.sse !== "open" ||
    !store.scan ||
    state.run_id > store.scan.run_id
  ) {
    update({ scan: state });
  }
}

function runLabel(state) {
  return {
    starting: "STARTING",
    tuning: "TUNING…",
    settling: "SETTLING…",
    dwelling: "SCANNING",
    paused: "ON HOLD",
    error: "ERROR",
  }[state] ?? state.toUpperCase();
}

function scanActive() {
  return Boolean(store.scan && store.scan.state !== "idle");
}

function pauseMessage(scan) {
  return {
    user: "Held on this station",
    manual_tune: "On hold — manual tuning took over",
    external_tune: "On hold — the radio was tuned elsewhere",
    radio_disconnected: "Radio disconnected — scan on hold",
    radio_error: "Radio error — scan on hold",
    readback_mismatch: "Radio read-back differed — scan on hold",
    no_listeners: "No listeners — scan on hold",
  }[scan.pause_reason] ?? (scan.error || "");
}

function renderRun() {
  const scan = store.scan;
  const active = scanActive();
  $("scan-run-summary").hidden = !active;
  $("scan-progress").hidden = !active;
  for (const button of document.querySelectorAll("[data-scan-action]")) {
    button.disabled = !active;
  }
  if (!active) {
    $("scan-message").textContent = "";
    return;
  }
  $("scan-phase").textContent = runLabel(scan.state);
  $("scan-position").textContent = scan.index == null
    ? ""
    : `${scan.index + 1} of ${scan.queue_length}`;
  $("scan-current").textContent = scan.current
    ? `${scan.current.station_name} · ${
      formatMHz(scan.current.frequency_hz)
    } ${scan.current.mode}`
    : "";
  $("scan-next").textContent = scan.next
    ? `Next: ${scan.next.station_name} · ${formatMHz(scan.next.frequency_hz)}`
    : "End of queue";
  $("scan-message").textContent = scan.state === "paused"
    ? pauseMessage(scan)
    : "";
  const pause = $("scan-pause");
  const paused = scan.state === "paused";
  pause.textContent = paused ? "▶ Resume" : "Hold";
  pause.dataset.scanAction = paused ? "resume" : "pause";
  updateProgress();
}

function updateProgress() {
  const scan = store.scan;
  if (scan?.state === "paused") return;
  let ratio = 0;
  if (
    scan?.state === "dwelling" &&
    scan.phase_started_at &&
    scan.phase_ends_at
  ) {
    const start = Date.parse(scan.phase_started_at);
    const end = Date.parse(scan.phase_ends_at);
    ratio = Math.max(0, Math.min(1, (Date.now() - start) / (end - start)));
  }
  $("scan-progress-fill").style.width = `${ratio * 100}%`;
}

function updateLaunch() {
  const value = $("scan-source").value;
  const quick = value === "quick";
  const category = value === "category";
  $("scan-watch-label").hidden = !quick && !category;
  $("scan-category-tags").hidden = !category;
  let count = 0;
  let summary = "Saved set";
  if (quick) {
    const includeWatch = $("scan-include-watch").checked;
    count = quickScanChannels(includeWatch).length;
    const filters = getListenFilters();
    summary = filters.tag || "On air now";
    if (includeWatch) summary += " + Watch";
  } else if (category) {
    const includeWatch = $("scan-include-watch").checked;
    count = categoryScanChannels(includeWatch).length;
    summary = selectedTags.size
      ? [...selectedTags].join(", ")
      : "Pick categories";
    if (selectedTags.size && includeWatch) summary += " + Watch";
  } else {
    const set = store.scanSets.find(
      (item) => item.id === Number($("scan-source").value),
    );
    if (set?.kind === "category") {
      count = categoryChannelsFor(set.tags, set.include_watch).length;
    } else {
      count = set?.channel_ids.filter((id) => channelById(id)).length ?? 0;
    }
    summary = set?.name ?? "Saved set";
  }
  $("scan-preset-save-row").hidden = !category;
  $("scan-preview-count").textContent = `${count} channel${
    count === 1 ? "" : "s"
  }`;
  $("scan-launch-summary").textContent = summary;
  const toggle = $("scan-toggle");
  if (scanActive()) {
    // While a run is live the button is always an available Stop.
    toggle.textContent = "■ Stop scan";
    toggle.disabled = false;
  } else {
    toggle.textContent = "▶ Start scan";
    toggle.disabled = count === 0 || !store.radio?.connected;
  }
  renderPresetSelection();
}

function presetSubtitle(set) {
  if (set.kind === "category") {
    return set.tags.join(", ") + (set.include_watch ? " + Watch" : "");
  }
  return `${set.channel_count} channel${set.channel_count === 1 ? "" : "s"}`;
}

function renderPresets() {
  const row = $("scan-presets");
  row.textContent = "";
  row.hidden = store.scanSets.length === 0;
  for (const set of store.scanSets) {
    const tile = document.createElement("button");
    tile.type = "button";
    tile.className = "preset-tile";
    tile.dataset.presetId = String(set.id);
    tile.setAttribute("aria-pressed", "false");
    tile.append(
      textElement("strong", "", set.name),
      textElement("span", "", `${presetSubtitle(set)} · ${set.dwell_seconds}s`),
    );
    tile.addEventListener("click", () => {
      $("scan-source").value = String(set.id);
      $("scan-dwell").value = String(set.dwell_seconds);
      $("scan-loop").checked = set.loop;
      updateLaunch();
      $("scan-toggle").focus();
    });
    row.append(tile);
  }
  renderPresetSelection();
}

function renderPresetSelection() {
  const current = $("scan-source").value;
  for (const tile of document.querySelectorAll(".preset-tile")) {
    tile.setAttribute(
      "aria-pressed",
      String(tile.dataset.presetId === current),
    );
  }
}

async function savePreset() {
  const name = $("scan-preset-name").value.trim();
  if (!name) {
    setFeedback("scan-launch-status", "Name the preset first.", "err");
    return;
  }
  if (selectedTags.size === 0) {
    setFeedback("scan-launch-status", "Pick at least one category.", "err");
    return;
  }
  try {
    await request("/api/scan-sets", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name,
        dwell_seconds: Number($("scan-dwell").value),
        loop: $("scan-loop").checked,
        kind: "category",
        tags: [...selectedTags],
        include_watch: $("scan-include-watch").checked,
      }),
    });
    $("scan-preset-name").value = "";
    await fetchScanSets();
    setFeedback("scan-launch-status", `Preset “${name}” saved.`, "ok");
  } catch (error) {
    setFeedback(
      "scan-launch-status",
      `Could not save preset: ${error.message}`,
      "err",
    );
  }
}

function renderSourceOptions() {
  const select = $("scan-source");
  const previous = select.value;
  select.textContent = "";
  const quick = document.createElement("option");
  quick.value = "quick";
  quick.textContent = "Quick Scan";
  select.append(quick);
  const category = document.createElement("option");
  category.value = "category";
  category.textContent = "Category scan";
  select.append(category);
  for (const item of store.scanSets) {
    const option = document.createElement("option");
    option.value = String(item.id);
    option.textContent = item.name;
    select.append(option);
  }
  if ([...select.options].some((option) => option.value === previous)) {
    select.value = previous;
  }
}

function openBuilder() {
  $("listen-main-view").hidden = true;
  $("scan-sets-view").hidden = false;
  if (!selectedSetId && store.scanSets.length && !creatingSet) {
    loadSet(store.scanSets[0].id);
  } else if (!store.scanSets.length && !creatingSet) {
    newSet();
  } else {
    renderBuilder();
  }
  $("scan-sets-title").focus?.();
}

function closeBuilder() {
  $("scan-sets-view").hidden = true;
  $("listen-main-view").hidden = false;
}

function loadSet(id) {
  const item = store.scanSets.find((entry) => entry.id === id);
  if (!item) return;
  selectedSetId = id;
  creatingSet = false;
  draftChannelIds = [...item.channel_ids];
  draftKind = item.kind;
  draftSetTags = new Set(item.tags);
  $("scan-set-name").value = item.name;
  $("scan-set-dwell").value = String(item.dwell_seconds);
  $("scan-set-loop").checked = item.loop;
  $("scan-set-watch").checked = item.include_watch;
  renderBuilder();
}

function newSet() {
  selectedSetId = null;
  creatingSet = true;
  draftChannelIds = [];
  draftKind = "channels";
  draftSetTags = new Set();
  $("scan-set-name").value = "New scan set";
  $("scan-set-dwell").value = "15";
  $("scan-set-loop").checked = true;
  $("scan-set-watch").checked = true;
  renderBuilder();
  $("scan-set-name").select();
}

function renderSetIndex() {
  const list = $("scan-set-list");
  list.textContent = "";
  const needle = setQuery.toLowerCase();
  for (const item of store.scanSets) {
    if (needle && !item.name.toLowerCase().includes(needle)) continue;
    const button = document.createElement("button");
    button.type = "button";
    button.className = "scan-set-row";
    button.setAttribute("aria-current", String(item.id === selectedSetId));
    button.append(
      textElement("strong", "", item.name),
      textElement("span", "", presetSubtitle(item)),
    );
    button.addEventListener("click", () => loadSet(item.id));
    list.append(button);
  }
}

function stationMatchesLibrary(station) {
  if (!libraryQuery) return true;
  const haystack = [
    station.name,
    station.country ?? "",
    ...station.tags,
    ...station.channels.flatMap((channel) => [
      channel.label ?? "",
      formatMHz(channel.frequency_hz),
    ]),
  ].join(" ").toLowerCase();
  return haystack.includes(libraryQuery.toLowerCase());
}

function toggleDraft(channelId, checked) {
  if (checked && !draftChannelIds.includes(channelId)) {
    draftChannelIds.push(channelId);
  } else if (!checked) {
    draftChannelIds = draftChannelIds.filter((id) => id !== channelId);
  }
  renderLibrary();
  renderQueue();
}

function renderLibrary() {
  const list = $("scan-library-list");
  list.textContent = "";
  for (const station of store.stations.filter(stationMatchesLibrary)) {
    const details = document.createElement("details");
    details.className = "scan-library-station";
    // Re-renders (checking a channel updates counts) must not collapse the
    // stations the user is working in.
    details.open = openLibraryStations.has(station.id);
    details.addEventListener("toggle", () => {
      if (details.open) openLibraryStations.add(station.id);
      else openLibraryStations.delete(station.id);
    });
    const summary = document.createElement("summary");
    const selectedCount = station.channels.filter((channel) =>
      draftChannelIds.includes(channel.id)
    ).length;
    summary.append(
      textElement("strong", "", station.name),
      textElement("span", "", `${selectedCount} of ${station.channels.length}`),
    );
    details.append(summary);
    const channels = textElement("div", "scan-library-channels", "");
    for (const channel of station.channels) {
      const label = document.createElement("label");
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.checked = draftChannelIds.includes(channel.id);
      checkbox.addEventListener(
        "change",
        () => toggleDraft(channel.id, checkbox.checked),
      );
      label.append(
        checkbox,
        textElement("span", "", formatMHz(channel.frequency_hz)),
        textElement("small", "", `${channel.mode} · ${channel.label ?? ""}`),
      );
      channels.append(label);
    }
    details.append(channels);
    list.append(details);
  }
}

function moveQueue(index, delta) {
  const target = index + delta;
  if (target < 0 || target >= draftChannelIds.length) return;
  [draftChannelIds[index], draftChannelIds[target]] = [
    draftChannelIds[target],
    draftChannelIds[index],
  ];
  renderQueue();
}

function renderQueue() {
  const list = $("scan-queue-list");
  list.textContent = "";
  $("scan-queue-count").textContent = String(draftChannelIds.length);
  draftChannelIds.forEach((channelId, index) => {
    const resolved = channelById(channelId);
    const stationName = resolved?.station.name ??
      "Hidden or unavailable channel";
    const row = document.createElement("li");
    if (!resolved) row.className = "queue-unavailable";
    row.draggable = true;
    row.dataset.index = String(index);
    row.append(
      textElement("span", "queue-handle", "⠿"),
      textElement("span", "queue-position", String(index + 1)),
      textElement("strong", "queue-station", stationName),
      textElement(
        "span",
        "queue-frequency",
        resolved
          ? formatMHz(resolved.channel.frequency_hz)
          : `Channel ${channelId}`,
      ),
      textElement("span", "queue-mode", resolved?.channel.mode ?? "Skipped"),
    );
    const up = textElement("button", "icon-action queue-up", "↑");
    up.type = "button";
    up.setAttribute("aria-label", `Move ${stationName} earlier`);
    up.disabled = index === 0;
    up.addEventListener("click", () => moveQueue(index, -1));
    const down = textElement("button", "icon-action queue-down", "↓");
    down.type = "button";
    down.setAttribute("aria-label", `Move ${stationName} later`);
    down.disabled = index === draftChannelIds.length - 1;
    down.addEventListener("click", () => moveQueue(index, 1));
    const remove = textElement("button", "icon-action", "×");
    remove.type = "button";
    remove.setAttribute("aria-label", `Remove ${stationName}`);
    remove.addEventListener("click", () => toggleDraft(channelId, false));
    row.append(up, down, remove);
    row.addEventListener("dragstart", () => {
      draggedIndex = index;
    });
    row.addEventListener("dragover", (event) => event.preventDefault());
    row.addEventListener("drop", (event) => {
      event.preventDefault();
      if (draggedIndex == null || draggedIndex === index) return;
      const [moved] = draftChannelIds.splice(draggedIndex, 1);
      draftChannelIds.splice(index, 0, moved);
      draggedIndex = null;
      renderQueue();
    });
    list.append(row);
  });
  $("scan-set-start").disabled = draftChannelIds.length === 0;
}

function roundRobinDraft() {
  const groups = new Map();
  const unavailable = [];
  for (const channelId of draftChannelIds) {
    const resolved = channelById(channelId);
    if (!resolved) {
      unavailable.push(channelId);
      continue;
    }
    if (!groups.has(resolved.station.id)) groups.set(resolved.station.id, []);
    groups.get(resolved.station.id).push(resolved);
  }
  const queues = [...groups.values()]
    .sort((a, b) => a[0].station.name.localeCompare(b[0].station.name))
    .map((group) =>
      group.sort(
        (a, b) => a.channel.frequency_hz - b.channel.frequency_hz,
      )
    );
  const result = [];
  while (queues.some((queue) => queue.length)) {
    for (const queue of queues) {
      const next = queue.shift();
      if (next) result.push(next.channel.id);
    }
  }
  draftChannelIds = [...result, ...unavailable];
  renderQueue();
}

function renderBuilder() {
  const recipe = draftKind === "category";
  $("scan-set-recipe").hidden = !recipe;
  document.querySelector(".scan-builder").hidden = recipe;
  renderSetIndex();
  renderLibrary();
  renderQueue();
  if (recipe) {
    for (const chip of document.querySelectorAll("#scan-set-recipe .chip")) {
      chip.setAttribute(
        "aria-pressed",
        String(draftSetTags.has(chip.dataset.setTag)),
      );
    }
    $("scan-set-start").disabled = draftSetTags.size === 0;
  }
  $("scan-set-delete").hidden = !selectedSetId;
}

async function saveSet() {
  const recipe = draftKind === "category";
  const payload = {
    name: $("scan-set-name").value.trim(),
    dwell_seconds: Number($("scan-set-dwell").value),
    loop: $("scan-set-loop").checked,
    channel_ids: recipe ? [] : draftChannelIds,
    kind: draftKind,
    tags: recipe ? [...draftSetTags] : [],
    include_watch: recipe ? $("scan-set-watch").checked : true,
  };
  const url = selectedSetId
    ? `/api/scan-sets/${selectedSetId}`
    : "/api/scan-sets";
  try {
    const item = await request(url, {
      method: selectedSetId ? "PATCH" : "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    selectedSetId = item.id;
    creatingSet = false;
    await fetchScanSets();
    setFeedback("scan-set-status", "Scan set saved.", "ok");
    return item;
  } catch (error) {
    setFeedback(
      "scan-set-status",
      `Could not save set: ${error.message}`,
      "err",
    );
    return null;
  }
}

async function deleteSet() {
  const item = currentSet();
  if (!item || !window.confirm(`Delete scan set “${item.name}”?`)) return;
  try {
    await request(`/api/scan-sets/${item.id}`, {
      method: "DELETE",
      headers: { "Content-Type": "application/json" },
      body: "{}",
    });
    selectedSetId = null;
    creatingSet = false;
    await fetchScanSets();
    if (store.scanSets.length) loadSet(store.scanSets[0].id);
    else newSet();
    setFeedback("scan-set-status", "Scan set deleted.", "ok");
  } catch (error) {
    setFeedback(
      "scan-set-status",
      `Could not delete set: ${error.message}`,
      "err",
    );
  }
}

function onStoreUpdate() {
  renderRun();
  updateLaunch();
  if (renderedSets !== store.scanSets) {
    renderedSets = store.scanSets;
    renderSourceOptions();
    renderPresets();
    if (
      selectedSetId &&
      !store.scanSets.some((item) => item.id === selectedSetId)
    ) {
      selectedSetId = null;
    }
    renderBuilder();
  }
  if (renderedStations !== store.stations) {
    renderedStations = store.stations;
    renderBuilder();
  }
}

export function initScan() {
  $("scan-dwell").value = safeLocalGet(PREFS.dwell, "15");
  $("scan-loop").checked = safeLocalGet(PREFS.loop, "true") !== "false";
  const chips = document.querySelectorAll("#scan-category-tags .chip");
  try {
    const stored = JSON.parse(safeLocalGet(PREFS.categoryTags, "[]"));
    const known = new Set(
      [...chips].map((chip) => chip.dataset.scanTag),
    );
    selectedTags = new Set(
      (Array.isArray(stored) ? stored : []).filter((tag) => known.has(tag)),
    );
  } catch {
    selectedTags = new Set();
  }
  for (const chip of chips) {
    const tag = chip.dataset.scanTag;
    chip.setAttribute("aria-pressed", String(selectedTags.has(tag)));
    chip.addEventListener("click", () => {
      if (selectedTags.has(tag)) selectedTags.delete(tag);
      else selectedTags.add(tag);
      chip.setAttribute("aria-pressed", String(selectedTags.has(tag)));
      safeLocalSet(PREFS.categoryTags, JSON.stringify([...selectedTags]));
      updateLaunch();
    });
  }
  syncWatchCheckbox();
  $("scan-source").addEventListener("change", () => {
    const selected = store.scanSets.find(
      (item) => item.id === Number($("scan-source").value),
    );
    if (selected) {
      $("scan-dwell").value = String(selected.dwell_seconds);
      $("scan-loop").checked = selected.loop;
    }
    syncWatchCheckbox();
    updateLaunch();
  });
  $("scan-dwell").addEventListener("change", () => {
    safeLocalSet(PREFS.dwell, $("scan-dwell").value);
  });
  $("scan-loop").addEventListener("change", () => {
    safeLocalSet(PREFS.loop, String($("scan-loop").checked));
  });
  $("scan-include-watch").addEventListener("change", () => {
    const pref = $("scan-source").value === "category"
      ? PREFS.categoryWatch
      : PREFS.watch;
    safeLocalSet(pref, String($("scan-include-watch").checked));
    updateLaunch();
  });
  $("scan-toggle").addEventListener("click", () => {
    if (scanActive()) {
      control("stop");
      return;
    }
    startScan(
      sourcePayload(),
      $("scan-dwell").value,
      $("scan-loop").checked,
      "scan-launch-status",
    );
  });
  for (const button of document.querySelectorAll("[data-scan-action]")) {
    button.addEventListener("click", () => control(button.dataset.scanAction));
  }
  $("scan-manage").addEventListener("click", openBuilder);
  $("btn-manage-sets").addEventListener("click", () => {
    window.location.hash = "listen";
    openBuilder();
  });
  $("scan-sets-back").addEventListener("click", closeBuilder);
  $("scan-set-new").addEventListener("click", newSet);
  $("scan-set-search").addEventListener("input", (event) => {
    setQuery = event.target.value.trim();
    renderSetIndex();
  });
  $("scan-library-search").addEventListener("input", (event) => {
    libraryQuery = event.target.value.trim();
    renderLibrary();
  });
  $("scan-set-save").addEventListener("click", saveSet);
  $("scan-set-delete").addEventListener("click", deleteSet);
  $("scan-preset-save").addEventListener("click", savePreset);
  for (const chip of document.querySelectorAll("#scan-set-recipe .chip")) {
    chip.addEventListener("click", () => {
      const tag = chip.dataset.setTag;
      if (draftSetTags.has(tag)) draftSetTags.delete(tag);
      else draftSetTags.add(tag);
      renderBuilder();
    });
  }
  $("scan-clear").addEventListener("click", () => {
    draftChannelIds = [];
    renderBuilder();
  });
  $("scan-round-robin").addEventListener("click", roundRobinDraft);
  $("scan-set-start").addEventListener("click", async () => {
    const item = await saveSet();
    if (!item) return;
    startScan(
      { kind: "set", scan_set_id: item.id },
      $("scan-set-dwell").value,
      $("scan-set-loop").checked,
      "scan-set-status",
    );
  });
  window.addEventListener("swler:listen-filter", updateLaunch);
  subscribe(onStoreUpdate);
  setInterval(updateProgress, 250);
  fetchScanSets();
  renderRun();
  updateLaunch();
}
