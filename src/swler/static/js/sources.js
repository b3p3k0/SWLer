// Settings tab: the manual EiBi refresh action and the last-refresh summary.
// The button guards against double-submit and surfaces success/failure into a
// polite live region. Refresh outcomes also arrive via the `catalog` SSE event.

import { store, subscribe } from "./state.js";

function renderLastRefresh() {
  const target = document.getElementById("set-last-refresh");
  if (!target) return;
  const last = store.lastRefresh;
  if (!last) {
    target.textContent = "never";
    return;
  }
  const when = last.finished_at ?? last.started_at ?? "";
  target.textContent =
    `${last.season ?? "?"} — added ${last.added}, updated ${last.updated}, ` +
    `hidden ${last.hidden}, skipped ${last.skipped} (${when})`;
}

async function refresh(button, status) {
  button.disabled = true;
  status.className = "tune-status";
  status.textContent = "Refreshing EiBi schedules…";
  try {
    const response = await fetch("/api/sources/eibi/refresh", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}",
    });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) {
      status.className = "tune-status err";
      status.textContent = `Refresh failed: ${body.detail ?? response.status}`;
      return;
    }
    status.className = "tune-status ok";
    status.textContent =
      `Refreshed ${body.season}: added ${body.added}, updated ${body.updated}, ` +
      `hidden ${body.hidden}, skipped ${body.skipped}.`;
    // Pull the fresh catalog + status so every view reflects the merge.
    const state = await import("./state.js");
    state.fetchStations();
    state.fetchStatus();
  } catch {
    status.className = "tune-status err";
    status.textContent = "Refresh failed: request error.";
  } finally {
    button.disabled = false;
  }
}

export function initSources() {
  const button = document.getElementById("btn-refresh-eibi");
  const status = document.getElementById("refresh-status");
  button.addEventListener("click", () => refresh(button, status));
  subscribe(renderLastRefresh);
}
