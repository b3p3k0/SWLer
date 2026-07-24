// Per-browser theme and appearance preferences. The small inline bootstrap in
// the document head applies these before CSS loads; this module owns settings
// controls and live system/storage changes.

const THEMES = new Set(["logbook", "blue-dial", "archive"]);
const APPEARANCES = new Set(["system", "light", "dark"]);
const media = window.matchMedia("(prefers-color-scheme: light)");

function read(key, allowed, fallback) {
  try {
    const value = localStorage.getItem(key);
    return allowed.has(value) ? value : fallback;
  } catch {
    return fallback;
  }
}

function write(key, value) {
  try {
    localStorage.setItem(key, value);
  } catch {
    // Storage can be unavailable in hardened/private browser contexts.
  }
}

function apply(theme, appearance) {
  const resolvedTheme = THEMES.has(theme) ? theme : "logbook";
  const resolvedAppearance = APPEARANCES.has(appearance) ? appearance : "system";
  const mode = resolvedAppearance === "system"
    ? (media.matches ? "light" : "dark")
    : resolvedAppearance;
  document.documentElement.dataset.theme = resolvedTheme;
  document.documentElement.dataset.appearance = resolvedAppearance;
  document.documentElement.dataset.mode = mode;
  document.getElementById("theme-select").value = resolvedTheme;
  document.getElementById("appearance-select").value = resolvedAppearance;
}

function current() {
  return {
    theme: read("swler.theme", THEMES, "logbook"),
    appearance: read("swler.appearance", APPEARANCES, "system"),
  };
}

export function initTheme() {
  const initial = current();
  apply(initial.theme, initial.appearance);
  document.getElementById("theme-select").addEventListener("change", (event) => {
    write("swler.theme", event.target.value);
    apply(event.target.value, document.documentElement.dataset.appearance);
  });
  document.getElementById("appearance-select").addEventListener("change", (event) => {
    write("swler.appearance", event.target.value);
    apply(document.documentElement.dataset.theme, event.target.value);
  });
  media.addEventListener("change", () => {
    if (document.documentElement.dataset.appearance === "system") {
      apply(document.documentElement.dataset.theme, "system");
    }
  });
  window.addEventListener("storage", (event) => {
    if (
      event.key === null ||
      event.key === "swler.theme" ||
      event.key === "swler.appearance"
    ) {
      const saved = current();
      apply(saved.theme, saved.appearance);
    }
  });
}
