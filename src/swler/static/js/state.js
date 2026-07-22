// Shared store + server communication. All views render from this store;
// SSE frames from /api/events are the authoritative cross-device state.

export const store = {
  radio: null,        // RadioState from /api/status + SSE "status"
  audio: null,        // AudioState from /api/status + SSE "audio"
  lastRefresh: null,  // last_refresh summary from /api/status
  stations: [],       // /api/stations projection
  stationsLoaded: false,
  stationsError: null,
  sse: "connecting",  // connecting | open | reconnecting
};

const subscribers = new Set();

export function subscribe(fn) {
  subscribers.add(fn);
}

export function update(patch) {
  Object.assign(store, patch);
  for (const fn of subscribers) fn(store);
}

export async function fetchStatus() {
  try {
    const response = await fetch("/api/status");
    const body = await response.json();
    update({ radio: body.radio, audio: body.audio, lastRefresh: body.last_refresh });
  } catch {
    /* SSE reconnect handling surfaces connectivity problems */
  }
}

export async function fetchStations() {
  try {
    const response = await fetch("/api/stations");
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const body = await response.json();
    update({ stations: body.stations, stationsLoaded: true, stationsError: null });
  } catch (err) {
    update({ stationsLoaded: true, stationsError: String(err) });
  }
}

export function connectEvents() {
  const source = new EventSource("/api/events");
  source.addEventListener("status", (event) => {
    update({ radio: JSON.parse(event.data), sse: "open" });
  });
  source.addEventListener("audio", (event) => {
    update({ audio: JSON.parse(event.data) });
  });
  source.addEventListener("tuning", (event) => {
    update({ tuning: JSON.parse(event.data) });
  });
  source.addEventListener("catalog", () => {
    // A refresh merged: pull the fresh catalog and status.
    fetchStations();
    fetchStatus();
  });
  source.onopen = () => {
    update({ sse: "open" });
    // Resync after any gap: SSE only carries changes.
    fetchStatus();
    fetchStations();
  };
  source.onerror = () => update({ sse: "reconnecting" });
  return source;
}
