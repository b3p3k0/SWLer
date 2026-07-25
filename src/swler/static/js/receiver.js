// Typed receive-only controls. Actual rig readback stays authoritative; only
// the preferred Narrow/Normal/Wide filter name is browser-local.

import { store, subscribe, update } from "./state.js";

const PASSBANDS = {
  AM: { narrow: 3000, normal: 6000, wide: 9000 },
  USB: { narrow: 1800, normal: 2400, wide: 3000 },
  LSB: { narrow: 1800, normal: 2400, wide: 3000 },
  CW: { narrow: 250, normal: 500, wide: 1200 },
};

const timers = new Map();
const requestTokens = new Map();

function readPreference(mode) {
  try {
    const saved = localStorage.getItem(`swler.filter.${mode}`);
    return ["narrow", "normal", "wide"].includes(saved) ? saved : "normal";
  } catch {
    return "normal";
  }
}

function savePreference(mode, value) {
  try {
    localStorage.setItem(`swler.filter.${mode}`, value);
  } catch {
    // A blocked localStorage must not block radio control.
  }
}

export function passbandForMode(mode) {
  const support = store.radio?.capabilities?.controls?.passband_hz;
  if (store.radio?.capabilities?.discovered && !support?.write) return null;
  return PASSBANDS[mode]?.[readPreference(mode)] ?? null;
}

function setFeedback(message, kind = "") {
  const line = document.getElementById("receiver-status");
  line.className = `feedback${kind ? ` ${kind}` : ""}`;
  line.textContent = message;
}

async function patchReceiver(field, value, control) {
  const token = (requestTokens.get(field) ?? 0) + 1;
  requestTokens.set(field, token);
  control?.setAttribute("aria-busy", "true");
  try {
    const response = await fetch("/api/receiver", {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ [field]: value }),
    });
    const body = await response.json();
    if (!response.ok) {
      throw new Error(body.detail ?? `HTTP ${response.status}`);
    }
    if (requestTokens.get(field) !== token) return;
    if (store.radio) {
      update({
        radio: {
          ...store.radio,
          [body.changed]: body.receiver[body.changed],
        },
      });
    }
    setFeedback(`${control?.dataset.label ?? field} updated.`, "ok");
  } catch (error) {
    if (requestTokens.get(field) !== token) return;
    setFeedback(`Receiver change failed: ${error.message}`, "err");
    render();
  } finally {
    if (requestTokens.get(field) === token) {
      control?.removeAttribute("aria-busy");
    }
  }
}

function debouncePatch(field, value, control) {
  const previous = timers.get(field);
  if (previous) clearTimeout(previous);
  timers.set(
    field,
    setTimeout(() => {
      timers.delete(field);
      patchReceiver(field, value, control);
    }, 150),
  );
}

function filterName(mode, passband) {
  const entries = Object.entries(PASSBANDS[mode] ?? {});
  return entries.find(([, hz]) => hz === passband)?.[0] ?? readPreference(mode);
}

function renderSignal() {
  const signal = store.radio?.signal;
  const capabilities = store.radio?.capabilities;
  document.getElementById("signal-control").hidden =
    Boolean(capabilities?.discovered) && !capabilities.signal_meter;
  const meter = document.getElementById("signal-meter");
  const fill = document.getElementById("signal-fill");
  const label = document.getElementById("signal-label");
  const overflow = document.getElementById("signal-ovf");
  const db = signal?.strength_db;
  const available = Number.isFinite(db);
  const clamped = available ? Math.min(60, Math.max(-54, db)) : -54;
  fill.style.width = `${((clamped + 54) / 114) * 100}%`;
  label.textContent = available ? signal.label : "—";
  meter.setAttribute("aria-valuenow", String(clamped));
  meter.setAttribute("aria-valuetext", available ? signal.label : "Unavailable");
  overflow.hidden = signal?.overflow !== true;
}

function controlSupport(field) {
  return store.radio?.capabilities?.controls?.[field] ?? {
    read: false,
    write: false,
  };
}

function setControl(id, field, value, formatter = (item) => item) {
  const control = document.getElementById(id);
  const connected = Boolean(store.radio?.connected);
  const capabilities = store.radio?.capabilities;
  const support = controlSupport(field);
  const wrapper = control.closest("[data-receiver-control]");
  if (wrapper) {
    wrapper.hidden = Boolean(capabilities?.discovered) && !support.read;
  }
  control.disabled = !connected || !support.write || value == null;
  if (value != null) control.value = formatter(value);
}

function renderCompatibility() {
  const capabilities = store.radio?.capabilities;
  const profile = document.getElementById("set-radio-profile");
  const compatibility = document.getElementById("set-radio-compatibility");
  const modes = document.getElementById("set-radio-modes");
  if (profile) profile.textContent = capabilities?.profile_label ?? "—";
  if (compatibility) {
    compatibility.textContent = capabilities?.discovered
      ? capabilities.compatibility.replace("_", " ")
      : "not discovered";
  }
  if (modes) modes.textContent = capabilities?.modes?.join(", ") || "—";
  const button = document.getElementById("copy-radio-report");
  if (button) button.disabled = !capabilities?.discovered;
}

function render() {
  renderSignal();
  renderCompatibility();
  const radio = store.radio;
  const receiver = radio;
  const mode = radio?.mode;
  const connected = Boolean(radio?.connected);
  const filter = document.getElementById("filter-width");
  const filterSupport = controlSupport("passband_hz");
  const filterWrapper = filter.closest("[data-receiver-control]");
  if (filterWrapper) {
    filterWrapper.hidden =
      Boolean(radio?.capabilities?.discovered) && !filterSupport.write;
  }
  filter.disabled =
    !connected ||
    !filterSupport.write ||
    !PASSBANDS[mode] ||
    receiver?.passband_hz == null;
  if (!filter.disabled) filter.value = filterName(mode, receiver.passband_hz);

  setControl("rf-gain", "rf_gain", receiver?.rf_gain, (value) =>
    String(Math.round(value * 100)),
  );
  setControl("squelch", "squelch", receiver?.squelch, (value) =>
    String(Math.round(value * 100)),
  );
  setControl("agc", "agc", receiver?.agc);
  setControl("preamp", "preamp", receiver?.preamp);
  setControl("attenuator", "attenuator_db", receiver?.attenuator_db, String);
  setControl("noise-reduction", "noise_reduction", receiver?.noise_reduction);
  setControl("noise-blanker", "noise_blanker", receiver?.noise_blanker);
  setControl("auto-notch", "auto_notch", receiver?.auto_notch);
  if (receiver?.noise_reduction != null) {
    document.getElementById("noise-reduction").checked = receiver.noise_reduction;
  }
  if (receiver?.noise_blanker != null) {
    document.getElementById("noise-blanker").checked = receiver.noise_blanker;
  }
  if (receiver?.auto_notch != null) {
    document.getElementById("auto-notch").checked = receiver.auto_notch;
  }
  document.getElementById("rf-gain-value").textContent =
    receiver?.rf_gain == null ? "—" : `${Math.round(receiver.rf_gain * 100)}%`;
  document.getElementById("squelch-value").textContent =
    receiver?.squelch == null ? "—" : `${Math.round(receiver.squelch * 100)}%`;
  for (const button of document.querySelectorAll(".nudge")) {
    button.disabled = !radio?.connected;
  }
  const advancedVisible = [...document.querySelectorAll(
    "#receiver-details [data-receiver-control]",
  )].some((node) => !node.hidden);
  document.getElementById("receiver-details").hidden =
    Boolean(radio?.capabilities?.discovered) && !advancedVisible;
}

function bindSlider(id, field, label) {
  const control = document.getElementById(id);
  control.dataset.label = label;
  control.addEventListener("input", () => {
    document.getElementById(`${id}-value`).textContent = `${control.value}%`;
    debouncePatch(field, Number(control.value) / 100, control);
  });
}

function bindSelect(id, field, convert = (value) => value) {
  const control = document.getElementById(id);
  control.dataset.label = control.previousElementSibling?.textContent ?? field;
  control.addEventListener("change", () => patchReceiver(field, convert(control.value), control));
}

function bindToggle(id, field) {
  const control = document.getElementById(id);
  control.dataset.label = control.parentElement.textContent.trim();
  control.addEventListener("change", () => patchReceiver(field, control.checked, control));
}

async function copyText(text) {
  if (navigator.clipboard?.writeText) {
    await navigator.clipboard.writeText(text);
    return;
  }
  const area = document.createElement("textarea");
  area.value = text;
  area.setAttribute("readonly", "");
  area.style.position = "fixed";
  area.style.opacity = "0";
  document.body.append(area);
  area.select();
  const copied = document.execCommand("copy");
  area.remove();
  if (!copied) throw new Error("copy unavailable");
}

export function initReceiver() {
  bindSlider("rf-gain", "rf_gain", "RF gain");
  bindSlider("squelch", "squelch", "Squelch");
  bindSelect("agc", "agc");
  bindSelect("preamp", "preamp");
  bindSelect("attenuator", "attenuator_db", Number);
  bindToggle("noise-reduction", "noise_reduction");
  bindToggle("noise-blanker", "noise_blanker");
  bindToggle("auto-notch", "auto_notch");
  const filter = document.getElementById("filter-width");
  filter.addEventListener("change", () => {
    const mode = store.radio?.mode;
    if (!mode || !PASSBANDS[mode]) return;
    savePreference(mode, filter.value);
    patchReceiver("passband_hz", PASSBANDS[mode][filter.value], filter);
  });
  document.getElementById("copy-radio-report").addEventListener("click", async () => {
    const status = document.getElementById("radio-report-status");
    const capabilities = store.radio?.capabilities;
    if (!capabilities?.discovered) return;
    const report = JSON.stringify(
      {
        swler_radio: {
          connected: Boolean(store.radio?.connected),
          endpoint: "configured rigctld",
          capabilities,
        },
      },
      null,
      2,
    );
    try {
      await copyText(report);
      status.className = "feedback ok";
      status.textContent = "Compatibility report copied.";
    } catch {
      status.className = "feedback err";
      status.textContent = "Could not copy the compatibility report.";
    }
  });
  subscribe(render);
}
