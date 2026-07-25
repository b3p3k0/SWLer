// Radio state rendering, pinned player, and the tune flow.
// The SSE "status" frames are authoritative: the player always renders from the
// store, so tunes from any device reconcile everywhere.

import { passbandForMode } from "./receiver.js";
import { store, subscribe, update } from "./state.js";

export function formatMHz(hz) {
  return `${(hz / 1e6).toFixed(3)} MHz`;
}

export function minutesToHHMM(minutes) {
  const clamped = minutes === 1440 ? 0 : minutes;
  const h = String(Math.floor(clamped / 60)).padStart(2, "0");
  const m = String(clamped % 60).padStart(2, "0");
  return `${h}${m}`;
}

function heroName(radio, stations) {
  if (!radio || !radio.connected || radio.frequency_hz == null) return "—";
  for (const station of stations) {
    for (const channel of station.channels) {
      if (
        channel.frequency_hz === radio.frequency_hz &&
        channel.mode === radio.mode
      ) {
        return station.name; // exact frequency+mode match only
      }
    }
  }
  return "Manual";
}

function renderHero() {
  const { radio, stations } = store;
  document.getElementById("hero-name").textContent = heroName(radio, stations);
  const freq = document.getElementById("hero-freq");
  if (radio && radio.connected && radio.frequency_hz != null) {
    freq.textContent = `${formatMHz(radio.frequency_hz)} · ${radio.mode}`;
  } else {
    freq.textContent = "Radio disconnected";
  }
  const pill = document.getElementById("pill-radio");
  if (radio && radio.connected) {
    pill.textContent = `${radio.capabilities?.profile_label ?? "Radio"} connected`;
    pill.className = "connection connection-ok";
  } else {
    pill.textContent = "Radio disconnected";
    pill.className = "connection connection-down";
  }
  document.getElementById("pill-sse").hidden = store.sse !== "reconnecting";
  const connected = Boolean(radio && radio.connected);
  const availableModes = radio?.capabilities?.modes ?? [];
  const discovered = Boolean(radio?.capabilities?.discovered);
  for (const button of document.querySelectorAll(".channel-tune")) {
    const mode = button.closest("[data-mode]")?.dataset.mode;
    button.disabled =
      !connected || (discovered && mode != null && !availableModes.includes(mode));
  }
  for (const button of document.querySelectorAll("#tune-form .mode")) {
    button.hidden = discovered && !availableModes.includes(button.dataset.mode);
    if (button.hidden) button.setAttribute("aria-pressed", "false");
  }
  const selectedMode = document.querySelector(
    '#tune-form .mode[aria-pressed="true"]:not([hidden])',
  );
  if (!selectedMode) {
    const firstMode = document.querySelector("#tune-form .mode:not([hidden])");
    if (firstMode) firstMode.setAttribute("aria-pressed", "true");
  }
  document.getElementById("btn-tune").disabled = !connected || !document.querySelector(
    '#tune-form .mode[aria-pressed="true"]:not([hidden])',
  );
  const settings = document.getElementById("set-radio");
  if (settings) {
    settings.textContent =
      radio && radio.connected && radio.frequency_hz != null
        ? `connected — ${formatMHz(radio.frequency_hz)} ${radio.mode}`
        : `disconnected${radio && radio.error ? ` (${radio.error})` : ""}`;
  }
}

const tuneStatus = () => document.getElementById("tune-status");

// Per-trigger request tokens: repeated clicks on the SAME button must not let
// an older request's cleanup remove aria-busy while a newer one is in flight.
const pendingTokens = new WeakMap();
let latestLocalTune = 0;

export async function tune(frequencyHz, mode, trigger) {
  const requestToken = ++latestLocalTune;
  const status = tuneStatus();
  status.className = "feedback";
  status.textContent = `Tuning ${formatMHz(frequencyHz)} ${mode}…`;
  const passband = passbandForMode(mode);
  update({
    tuning: {
      generation: null,
      status: "started",
      frequency_hz: frequencyHz,
      mode,
      passband_hz: passband,
    },
  });
  // Pending marker on the triggering button only. Buttons stay clickable:
  // the server's latest-accepted semantics make concurrent requests safe.
  let token;
  if (trigger) {
    token = (pendingTokens.get(trigger) ?? 0) + 1;
    pendingTokens.set(trigger, token);
    trigger.setAttribute("aria-busy", "true");
  }
  try {
    const payload = { frequency_hz: frequencyHz, mode };
    if (passband != null) payload.passband_hz = passband;
    const response = await fetch("/api/tune", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const body = await response.json();
    if (requestToken !== latestLocalTune) return;
    if (!response.ok) {
      status.className = "feedback err";
      status.textContent = `Tune failed: ${body.detail ?? response.status}`;
      if (
        store.tuning?.status === "started" &&
        store.tuning.generation == null &&
        store.tuning.frequency_hz === frequencyHz &&
        store.tuning.mode === mode
      ) {
        update({ tuning: { ...store.tuning, status: "error" } });
      }
      return;
    }
    if (
      store.tuning?.status === "started" &&
      store.tuning.frequency_hz === frequencyHz &&
      store.tuning.mode === mode &&
      (store.tuning.generation == null ||
        store.tuning.generation === body.generation)
    ) {
      update({
        tuning: {
          ...store.tuning,
          generation: body.generation,
          status: body.status === "superseded" ? "superseded" : "completed",
        },
      });
    }
    if (body.status === "superseded") {
      status.className = "feedback";
      status.textContent = "Replaced by a newer tune request.";
    } else if (body.verified) {
      status.className = "feedback ok";
      status.textContent = `Tuned ${formatMHz(body.readback.frequency_hz)} ${body.readback.mode}.`;
    } else {
      status.className = "feedback warn";
      status.textContent =
        `Rig reports ${formatMHz(body.readback.frequency_hz)} ${body.readback.mode} ` +
        `(requested ${formatMHz(body.requested.frequency_hz)} ${body.requested.mode}).`;
    }
  } catch {
    if (requestToken !== latestLocalTune) return;
    status.className = "feedback err";
    status.textContent = "Tune failed: request error.";
    if (
      store.tuning?.status === "started" &&
      store.tuning.generation == null &&
      store.tuning.frequency_hz === frequencyHz &&
      store.tuning.mode === mode
    ) {
      update({ tuning: { ...store.tuning, status: "error" } });
    }
  } finally {
    // Only the latest request for this trigger may clear the marker.
    if (trigger && pendingTokens.get(trigger) === token) {
      trigger.removeAttribute("aria-busy");
    }
  }
}

function initNudges() {
  for (const button of document.querySelectorAll(".nudge")) {
    button.addEventListener("click", () => {
      const radio = store.radio;
      if (!radio || !radio.connected || radio.frequency_hz == null || !radio.mode) {
        tuneStatus().className = "feedback err";
        tuneStatus().textContent = "Connect the radio before stepping frequency.";
        return;
      }
      const frequencyHz = radio.frequency_hz + Number(button.dataset.step);
      if (frequencyHz < 100000 || frequencyHz > 30000000) {
        tuneStatus().className = "feedback err";
        tuneStatus().textContent = "Frequency must remain between 0.100 and 30.000 MHz.";
        return;
      }
      tune(frequencyHz, radio.mode, button);
    });
  }
}

function initManualForm() {
  const form = document.getElementById("tune-form");
  const modes = form.querySelectorAll(".mode");
  for (const button of modes) {
    button.addEventListener("click", () => {
      for (const other of modes) other.setAttribute("aria-pressed", "false");
      button.setAttribute("aria-pressed", "true");
    });
  }
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const raw = document.getElementById("freq").value.trim();
    const mhz = Number(raw);
    const status = tuneStatus();
    if (!raw || !Number.isFinite(mhz)) {
      status.className = "feedback err";
      status.textContent = "Enter a frequency in MHz, like 9.930";
      return;
    }
    const hz = Math.round(mhz * 1e6);
    if (hz < 100000 || hz > 30000000) {
      status.className = "feedback err";
      status.textContent = "Frequency must be between 0.100 and 30.000 MHz.";
      return;
    }
    const mode = form.querySelector('.mode[aria-pressed="true"]').dataset.mode;
    tune(hz, mode, document.getElementById("btn-tune"));
  });
}

function startUtcClock() {
  const pill = document.getElementById("pill-utc");
  const tick = () => {
    const now = new Date();
    const h = String(now.getUTCHours()).padStart(2, "0");
    const m = String(now.getUTCMinutes()).padStart(2, "0");
    pill.textContent = `${h}:${m} UTC`;
  };
  tick();
  setInterval(tick, 1000);
}

export function initRadio() {
  initManualForm();
  initNudges();
  startUtcClock();
  subscribe(renderHero);
}
