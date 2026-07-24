// Shared store + server communication. All views render from this store;
// SSE frames from /api/events are the authoritative cross-device state.

export const store = {
  radio: null,        // RadioState from /api/status + SSE "status"
  audio: null,        // AudioState from /api/status + SSE "audio"
  scan: null,         // shared ScanState from /api/status + SSE "scan"
  scanSets: [],       // server-persistent saved sets
  lastRefresh: null,  // last_refresh summary from /api/status
  stations: [],       // /api/stations projection
  stationsLoaded: false,
  stationsError: null,
  sse: "connecting",  // connecting | open | reconnecting
  tuning: null,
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
    update({
      radio: body.radio,
      audio: body.audio,
      scan: body.scan,
      lastRefresh: body.last_refresh,
    });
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

export async function fetchScanSets() {
  try {
    const response = await fetch("/api/scan-sets");
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    update({ scanSets: (await response.json()).scan_sets });
  } catch {
    /* Scan UI reports mutation failures; reconnect will try again. */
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
  source.addEventListener("scan", (event) => {
    const incoming = JSON.parse(event.data);
    if (store.scan && incoming.run_id < store.scan.run_id) return;
    update({ scan: incoming });
  });
  source.addEventListener("tuning", (event) => {
    const incoming = JSON.parse(event.data);
    const currentGeneration = store.tuning?.generation;
    if (
      currentGeneration != null &&
      incoming.generation < currentGeneration
    ) {
      return;
    }
    update({ tuning: incoming });
  });
  source.addEventListener("meter", (event) => {
    if (!store.radio) return;
    update({ radio: { ...store.radio, signal: JSON.parse(event.data) } });
  });
  source.addEventListener("receiver", (event) => {
    if (!store.radio) return;
    update({ radio: { ...store.radio, ...JSON.parse(event.data) } });
  });
  source.addEventListener("catalog", () => {
    // A refresh merged: pull the fresh catalog and status.
    fetchStations();
    fetchStatus();
  });
  source.onopen = () => {
    update({ sse: "open" });
    // A completion may have been missed during a gap. Give a still-active tune
    // time to finish, then clear only the exact stale generation we observed.
    const observed = store.tuning;
    if (observed?.status === "started") {
      setTimeout(() => {
        if (
          store.sse === "open" &&
          store.tuning?.status === "started" &&
          store.tuning.generation === observed.generation &&
          store.tuning.frequency_hz === observed.frequency_hz &&
          store.tuning.mode === observed.mode
        ) {
          update({ tuning: null });
        }
      }, 12000);
    }
    // Resync after any gap: SSE only carries changes.
    fetchStatus();
    fetchStations();
    fetchScanSets();
  };
  source.onerror = () => update({ sse: "reconnecting" });
  return source;
}
