// Explicit browser-audio lifecycle. Local media events drive the visible
// loading/playing/buffering state; server state supplies availability/errors.

import { store, subscribe } from "./state.js";

let element = null;
let desiredListening = false;
let playbackPhase = "stopped"; // stopped | loading | playing | buffering | error
let playError = "";
let hasPlayed = false;

const button = () => document.getElementById("btn-listen");
const statusLine = () => document.getElementById("audio-status");

function teardown() {
  if (element !== null) {
    element.pause();
    element.removeAttribute("src");
    element.load();
    element = null;
  }
}

function setPhase(phase) {
  playbackPhase = phase;
  render();
}

function attachMediaEvents(audio) {
  audio.addEventListener("playing", () => {
    if (audio !== element || !desiredListening) return;
    hasPlayed = true;
    setPhase("playing");
  });
  for (const eventName of ["waiting", "stalled"]) {
    audio.addEventListener(eventName, () => {
      if (audio !== element || !desiredListening) return;
      setPhase(hasPlayed ? "buffering" : "loading");
    });
  }
  audio.addEventListener("error", () => {
    if (audio !== element || !desiredListening) return;
    playError = "Audio stream interrupted.";
    setPhase("error");
  });
  audio.addEventListener("ended", () => {
    if (audio !== element || !desiredListening) return;
    playError = "Audio stream ended.";
    setPhase("error");
  });
}

function start() {
  teardown();
  hasPlayed = false;
  playError = "";
  playbackPhase = "loading";
  element = new Audio("/api/audio/stream");
  element.volume = Number(document.getElementById("volume").value) / 100;
  attachMediaEvents(element);
  render(); // immediate feedback before play() or the network can resolve
  const pendingElement = element;
  element.play().catch(() => {
    if (pendingElement !== element) return;
    desiredListening = false;
    playError = "Tap Listen to resume audio.";
    playbackPhase = "error";
    teardown();
    render();
  });
}

export function ensureListening() {
  if (desiredListening) return;
  desiredListening = true;
  start();
}

function stop() {
  desiredListening = false;
  playbackPhase = "stopped";
  playError = "";
  hasPlayed = false;
  teardown();
  render();
}

function playerNeedsRestart() {
  return element === null || element.error !== null || element.ended;
}

function render() {
  const audio = store.audio;
  const listen = button();
  const status = statusLine();
  const icon = listen.querySelector(".listen-icon");
  listen.setAttribute("aria-pressed", String(desiredListening));
  listen.setAttribute(
    "aria-label",
    desiredListening ? "Stop listening" : "Start listening",
  );
  document.getElementById("listen-label").textContent = desiredListening
    ? "Stop"
    : "Listen";
  icon.textContent = desiredListening ? "■" : "▶";

  if (!audio) {
    listen.disabled = true;
    status.textContent = "Audio: checking…";
    return;
  }
  listen.disabled = audio.state === "unconfigured";
  if (store.tuning && store.tuning.status === "started") {
    status.textContent = "Tuning…";
  } else if (audio.state === "unconfigured") {
    status.textContent = "Audio is not configured.";
  } else if (desiredListening && playbackPhase === "loading") {
    status.textContent = "Loading stream…";
  } else if (desiredListening && playbackPhase === "buffering") {
    status.textContent = "Buffering…";
  } else if (desiredListening && playbackPhase === "playing") {
    status.textContent = "Listening";
  } else if (desiredListening && audio.state === "error") {
    status.textContent = "Audio interrupted — reconnecting…";
  } else if (playbackPhase === "error" && playError) {
    status.textContent = playError;
  } else if (audio.state === "error") {
    status.textContent = `Audio error: ${audio.error ?? "encoder failed"}`;
  } else if (!desiredListening && playbackPhase === "stopped") {
    // Server FFmpeg idles briefly after the final listener disconnects. The
    // local Stop action still returns immediately to its ready state.
    status.textContent = "Audio ready";
  } else if (audio.state === "running") {
    status.textContent =
      `${audio.listeners} listener${audio.listeners === 1 ? "" : "s"} connected`;
  } else {
    status.textContent = "Audio ready";
  }

  const settings = document.getElementById("set-audio");
  if (settings) {
    settings.textContent = `${audio.state} (${audio.listeners} listening)`;
  }
}

function onAudioState() {
  if (
    desiredListening &&
    store.audio &&
    store.audio.state === "running" &&
    playerNeedsRestart()
  ) {
    start();
    return;
  }
  render();
}

export function initAudio() {
  button().addEventListener("click", () => {
    if (desiredListening) {
      stop();
    } else {
      desiredListening = true;
      start();
    }
  });
  const volume = document.getElementById("volume");
  volume.addEventListener("input", () => {
    document.getElementById("volume-pct").textContent = `${volume.value}%`;
    if (element !== null) element.volume = Number(volume.value) / 100;
  });
  window.addEventListener("pagehide", stop);
  subscribe(onAudioState);
}
