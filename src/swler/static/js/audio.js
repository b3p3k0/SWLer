// Listen audio lifecycle. The explicit Listen tap (a user gesture) owns
// playback; volume is client-local. Across encoder error -> running the
// player reconnects only while the user still wants audio, and any play()
// rejection surfaces "Tap Listen to resume" instead of retry loops.

import { store, subscribe } from "./state.js";

let element = null;
let desiredListening = false;

const button = () => document.getElementById("btn-listen");
const statusLine = () => document.getElementById("audio-status");

function teardown() {
  if (element !== null) {
    element.pause();
    element.removeAttribute("src");
    element.load(); // closes the HTTP stream; the server unregisters
    element = null;
  }
}

function start() {
  teardown();
  element = new Audio("/api/audio/stream");
  element.volume = Number(document.getElementById("volume").value) / 100;
  element.addEventListener("error", () => render());
  element.play().catch(() => {
    // Autoplay policy or a dead stream: never loop, ask for a tap instead.
    desiredListening = false;
    teardown();
    statusLine().textContent = "Tap Listen to resume audio.";
    render();
  });
}

function stop() {
  desiredListening = false;
  teardown();
}

function playerStalled() {
  return element === null || element.error !== null || element.ended;
}

function render() {
  const audio = store.audio;
  const listen = button();
  const status = statusLine();
  listen.setAttribute("aria-pressed", String(desiredListening));
  document.getElementById("listen-label").textContent = desiredListening
    ? "Stop"
    : "Listen";
  if (!audio) {
    listen.disabled = true;
    return;
  }
  listen.disabled = audio.state === "unconfigured";
  if (audio.state === "unconfigured") {
    status.textContent = "Audio is not configured on the server.";
  } else if (audio.state === "error") {
    status.textContent = desiredListening
      ? "Audio interrupted — reconnecting…"
      : `Audio error: ${audio.error ?? "encoder failed"}`;
  } else if (desiredListening && audio.state === "running") {
    status.textContent = `Listening — ${audio.listeners} listener${audio.listeners === 1 ? "" : "s"}`;
  } else if (audio.state === "running") {
    status.textContent = `Streaming to ${audio.listeners} listener${audio.listeners === 1 ? "" : "s"}`;
  } else {
    status.textContent = "Audio ready";
  }
  const settings = document.getElementById("set-audio");
  if (settings) settings.textContent = `${audio.state} (${audio.listeners} listening)`;
}

function onAudioState() {
  // Encoder respawn: a fresh MP3 header can stall some players. Reconnect the
  // element only while the user still wants audio.
  if (
    desiredListening &&
    store.audio &&
    store.audio.state === "running" &&
    playerStalled()
  ) {
    start();
  }
  render();
}

export function initAudio() {
  button().addEventListener("click", () => {
    if (desiredListening) {
      stop();
    } else {
      desiredListening = true; // gesture-owned playback
      start();
    }
    render();
  });
  const volume = document.getElementById("volume");
  volume.addEventListener("input", () => {
    document.getElementById("volume-pct").textContent = `${volume.value}%`;
    if (element !== null) element.volume = Number(volume.value) / 100;
  });
  window.addEventListener("pagehide", () => stop());
  subscribe(onAudioState);
}
