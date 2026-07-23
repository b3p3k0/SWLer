// Add/Edit station dialog. Builds a full desired-state payload and submits it
// to the management API. All dynamic text is set via textContent / template
// cloning; source-owned children are rendered read-only (hide-only) so the form
// can never remove or retime a catalog-owned record.

import { minutesToHHMM } from "./radio.js";

const DAY_LABELS = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"];

let onSaved = null;
let editing = null;

const $ = (id) => document.getElementById(id);

function hhmmToMinutes(text) {
  const value = Number(text);
  if (!/^\d{1,4}$/.test(text.trim()) || !Number.isInteger(value)) return null;
  const hh = Math.floor(value / 100);
  const mm = value % 100;
  if (hh > 24 || mm > 59) return null;
  return hh * 60 + mm;
}

function makeScheduleEditor(schedule) {
  const node = $("tpl-schedule-editor").content.firstElementChild.cloneNode(true);
  const source = schedule && schedule.user_added === false;
  node.dataset.scheduleId = schedule && schedule.id != null ? String(schedule.id) : "";
  node.dataset.userAdded = String(!source);
  const days = node.querySelector(".se-days");
  const mask = schedule ? schedule.days_mask : 127;
  DAY_LABELS.forEach((label, i) => {
    const wrap = document.createElement("label");
    const box = document.createElement("input");
    box.type = "checkbox";
    box.className = "se-day";
    box.dataset.bit = String(i);
    box.checked = Boolean(mask & (1 << i));
    box.disabled = source;
    wrap.append(box, document.createTextNode(label));
    days.append(wrap);
  });
  const start = node.querySelector(".se-start");
  const end = node.querySelector(".se-end");
  const from = node.querySelector(".se-from");
  const to = node.querySelector(".se-to");
  const hidden = node.querySelector(".se-hidden");
  if (schedule) {
    start.value = minutesToHHMM(schedule.start_min);
    end.value = minutesToHHMM(schedule.end_min);
    from.value = schedule.valid_from ?? "";
    to.value = schedule.valid_to ?? "";
    hidden.checked = schedule.hidden;
  } else {
    start.value = "0000";
    end.value = "2400";
  }
  for (const field of [start, end, from, to]) field.disabled = source;
  node.querySelector(".se-source-note").hidden = !source;
  node.querySelector(".se-remove").disabled = source;
  node.querySelector(".se-remove").addEventListener("click", () => node.remove());
  return node;
}

function makeChannelEditor(channel) {
  const node = $("tpl-channel-editor").content.firstElementChild.cloneNode(true);
  const source = channel && channel.user_added === false;
  node.dataset.channelId = channel && channel.id != null ? String(channel.id) : "";
  node.dataset.userAdded = String(!source);
  const freq = node.querySelector(".ce-freq");
  const mode = node.querySelector(".ce-mode");
  const label = node.querySelector(".ce-label");
  const hidden = node.querySelector(".ce-hidden");
  if (channel) {
    freq.value = (channel.frequency_hz / 1e6).toFixed(3);
    mode.value = channel.mode;
    label.value = channel.label ?? "";
    hidden.checked = channel.hidden;
  }
  node.querySelector(".ce-source-note").hidden = !source;
  const scheduleBox = node.querySelector(".schedules-editor");
  for (const schedule of (channel && channel.schedules) || []) {
    scheduleBox.append(makeScheduleEditor(schedule));
  }
  const updateScheduleCount = () => {
    const count = scheduleBox.querySelectorAll(".schedule-editor").length;
    node.querySelector(".schedule-count").textContent = `(${count})`;
  };
  node.querySelector(".ce-add-schedule").addEventListener("click", () => {
    scheduleBox.append(makeScheduleEditor(null));
    updateScheduleCount();
  });
  node.addEventListener("click", (event) => {
    // The schedule's own handler removes it before the event bubbles here.
    if (event.target.classList.contains("se-remove")) updateScheduleCount();
  });
  node.querySelector(".ce-remove").addEventListener("click", () => {
    node.remove();
    renumberChannels();
  });
  updateScheduleCount();
  return node;
}

function renumberChannels() {
  const editors = $("channels-editor").querySelectorAll(".channel-editor");
  editors.forEach((node, index) => {
    node.querySelector(":scope > legend").textContent = `Frequency ${index + 1}`;
  });
}

function collectSchedule(node) {
  const userAdded = node.dataset.userAdded === "true";
  const id = node.dataset.scheduleId ? Number(node.dataset.scheduleId) : null;
  const hidden = node.querySelector(".se-hidden").checked;
  if (!userAdded) return { id, hidden }; // source: hide-only
  let mask = 0;
  for (const box of node.querySelectorAll(".se-day")) {
    if (box.checked) mask |= 1 << Number(box.dataset.bit);
  }
  const start = hhmmToMinutes(node.querySelector(".se-start").value);
  const end = hhmmToMinutes(node.querySelector(".se-end").value);
  if (start === null || end === null) throw new Error("Enter schedule times as HHMM.");
  const entry = { days_mask: mask, start_min: start, end_min: end, hidden };
  if (id !== null) entry.id = id;
  const from = node.querySelector(".se-from").value.trim();
  const to = node.querySelector(".se-to").value.trim();
  if (from) entry.valid_from = from;
  if (to) entry.valid_to = to;
  return entry;
}

function collectChannel(node) {
  const id = node.dataset.channelId ? Number(node.dataset.channelId) : null;
  const mhz = Number(node.querySelector(".ce-freq").value);
  if (!Number.isFinite(mhz)) throw new Error("Enter each channel frequency in MHz.");
  const label = node.querySelector(".ce-label").value.trim();
  const channel = {
    frequency_hz: Math.round(mhz * 1e6),
    mode: node.querySelector(".ce-mode").value,
    label: label || null,
    hidden: node.querySelector(".ce-hidden").checked,
    schedules: [...node.querySelectorAll(".schedule-editor")].map(collectSchedule),
  };
  if (id !== null) channel.id = id;
  return channel;
}

function buildPayload() {
  const channels = [...$("channels-editor").querySelectorAll(".channel-editor")].map(
    collectChannel,
  );
  const tags = [...document.querySelectorAll(".tag-check")]
    .filter((box) => box.checked)
    .map((box) => box.value);
  return {
    name: $("f-name").value.trim(),
    country: $("f-country").value.trim() || null,
    notes: $("f-notes").value,
    tags,
    channels,
  };
}

async function submit(event) {
  event.preventDefault();
  const error = $("form-error");
  const save = $("dialog-save");
  error.textContent = "";
  let payload;
  try {
    payload = buildPayload();
  } catch (err) {
    error.textContent = err.message;
    return;
  }
  const url = editing ? `/api/stations/${editing.id}` : "/api/stations";
  const method = editing ? "PATCH" : "POST";
  save.disabled = true; // no double-submit while the request is pending
  try {
    const response = await fetch(url, {
      method,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      error.textContent = `Save failed: ${body.detail ?? response.status}`;
      return;
    }
    $("station-dialog").close();
    if (onSaved) onSaved();
  } catch {
    error.textContent = "Save failed: request error.";
  } finally {
    save.disabled = false;
  }
}

export function openStationForm(station, savedCallback) {
  editing = station;
  onSaved = savedCallback;
  $("dialog-title").textContent = station ? "Edit station" : "Add station";
  $("dialog-save").disabled = false;
  // Station-level detach warning, only for source-backed records.
  $("station-source-note").hidden = !(station && station.source !== "user");
  $("f-name").value = station ? station.name : "";
  $("f-country").value = station ? (station.country ?? "") : "";
  $("f-notes").value = station ? station.notes : "";
  const userTags = new Set(station ? station.user_tags : []);
  for (const box of document.querySelectorAll(".tag-check")) {
    box.checked = userTags.has(box.value);
  }
  const sourceTags = $("source-tags");
  sourceTags.textContent = "";
  const locked = (station && station.source_tags) || [];
  sourceTags.hidden = locked.length === 0;
  for (const name of locked) {
    const chip = document.createElement("span");
    chip.className = "locked-tag";
    chip.textContent = `${name} (from source)`;
    sourceTags.append(chip);
  }
  const channels = $("channels-editor");
  channels.textContent = "";
  const list = (station && station.channels) || [null];
  for (const channel of list) channels.append(makeChannelEditor(channel));
  renumberChannels();
  $("form-error").textContent = "";
  $("station-dialog").showModal();
  $("station-dialog").scrollTop = 0;
  $("f-name").focus();
}

export function initStationForm() {
  $("station-form").addEventListener("submit", submit);
  $("dialog-cancel").addEventListener("click", () => $("station-dialog").close());
  $("dialog-cancel-bottom").addEventListener("click", () =>
    $("station-dialog").close(),
  );
  $("add-channel").addEventListener("click", () => {
    $("channels-editor").append(makeChannelEditor(null));
    renumberChannels();
  });
}
