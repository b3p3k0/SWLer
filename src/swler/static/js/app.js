// Bootstrap: tab routing, store wiring, and module init.

import { connectEvents, fetchStations, fetchStatus, store, subscribe } from "./state.js";
import { initAudio } from "./audio.js";
import { initManage } from "./manage.js";
import { initRadio } from "./radio.js";
import { initReceiver } from "./receiver.js";
import { initScan } from "./scan.js";
import { initSources } from "./sources.js";
import { initStationForm } from "./station_form.js";
import { initStations } from "./stations.js";
import { initTheme } from "./theme.js";

const TABS = ["listen", "stations", "settings"];

function currentTab() {
  const hash = window.location.hash.replace("#", "");
  return TABS.includes(hash) ? hash : "listen";
}

function renderTabs() {
  const active = currentTab();
  for (const tab of TABS) {
    document.getElementById(`view-${tab}`).hidden = tab !== active;
  }
  for (const link of document.querySelectorAll("[data-tab]")) {
    if (link.dataset.tab === active) {
      link.setAttribute("aria-current", "page");
    } else {
      link.removeAttribute("aria-current");
    }
  }
}

function renderConnection() {
  const settings = document.getElementById("set-sse");
  if (settings) {
    settings.textContent = store.sse === "open" ? "connected" : store.sse;
  }
}

window.addEventListener("hashchange", renderTabs);

// One initial decision, per the approved mobile reference: manual tuning
// starts collapsed on small screens, open on desktop. No resize listener —
// the user's toggle choice is never fought afterwards.
document.getElementById("manual-details").open = !window.matchMedia(
  "(max-width: 767px)",
).matches;

initRadio();
initReceiver();
initAudio();
initScan();
initTheme();
initStations();
initStationForm();
initManage();
initSources();
subscribe(renderConnection);
renderTabs();
connectEvents();
fetchStatus();
fetchStations();
