(() => {
  const tabs = document.querySelector("[data-settings-tabs]");
  if (!tabs) return;
  for (const button of tabs.querySelectorAll("[data-settings-tab]")) {
    button.addEventListener("click", () => {
      const name = button.dataset.settingsTab;
      for (const other of tabs.querySelectorAll("[data-settings-tab]")) {
        const active = other === button;
        other.classList.toggle("active", active);
        other.setAttribute("aria-selected", active ? "true" : "false");
      }
      for (const panel of tabs.querySelectorAll("[data-settings-panel]")) {
        panel.hidden = panel.dataset.settingsPanel !== name;
      }
    });
  }
  const form = tabs.querySelector("[data-settings-essentials]");
  if (!form) return;
  const meta = document.querySelector('meta[name="csrf-token"]');
  const csrf = meta ? meta.content : "";
  const feedback = tabs.querySelector("[data-settings-feedback]");
  let base = null;

  function lookup(obj, path) {
    return path.split(".").reduce((value, key) => (value == null ? undefined : value[key]), obj);
  }
  function assign(obj, path, value) {
    const parts = path.split(".");
    let cursor = obj;
    for (let i = 0; i < parts.length - 1; i += 1) {
      const key = parts[i];
      if (cursor[key] === undefined || cursor[key] === null || typeof cursor[key] !== "object") {
        cursor[key] = {};
      }
      cursor = cursor[key];
    }
    cursor[parts[parts.length - 1]] = value;
  }
  function controlValue(control) {
    if (control.dataset.type === "bool" || control.type === "checkbox") return Boolean(control.checked);
    if (control.dataset.type === "number" || control.type === "number") {
      const number = Number(control.value);
      return Number.isFinite(number) ? number : control.value;
    }
    return control.value;
  }
  function populate(config) {
    for (const control of form.querySelectorAll("[data-config-path]")) {
      const value = lookup(config, control.dataset.configPath);
      if (control.type === "checkbox") control.checked = Boolean(value);
      else control.value = value === undefined || value === null ? "" : String(value);
    }
  }
  async function loadConfig() {
    const response = await fetch("/api/config", { credentials: "same-origin", headers: { Accept: "application/json" } });
    if (!response.ok) throw new Error("HTTP " + response.status);
    base = await response.json();
    populate(base);
  }
  async function save(event) {
    event.preventDefault();
    if (!base) {
      if (feedback) feedback.textContent = "Configuration is still loading.";
      return;
    }
    const submit = form.querySelector('button[type="submit"]');
    if (submit && submit.disabled) return;
    const candidate = JSON.parse(JSON.stringify(base));
    delete candidate.toml;
    delete candidate.config_path;
    for (const control of form.querySelectorAll("[data-config-path]")) {
      assign(candidate, control.dataset.configPath, controlValue(control));
    }
    if (submit) submit.disabled = true;
    if (feedback) feedback.textContent = "Validating and saving…";
    try {
      const response = await fetch("/api/config", {
        method: "POST",
        credentials: "same-origin",
        headers: { Accept: "application/json", "Content-Type": "application/json", "X-CSRF-Token": csrf },
        body: JSON.stringify(candidate),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.error || ("HTTP " + response.status));
      base = candidate;
      if (feedback) feedback.textContent = "Saved and applied.";
    } catch (err) {
      if (feedback) feedback.textContent = "Error: " + (err.message || err);
    } finally {
      if (submit) submit.disabled = false;
    }
  }
  const submit = form.querySelector('button[type="submit"]');
  if (submit && submit.disabled) {
    for (const control of form.querySelectorAll("input, select, textarea")) control.disabled = true;
  }
  form.addEventListener("submit", save);
  loadConfig().catch((err) => {
    if (feedback) feedback.textContent = "Could not load configuration: " + (err.message || err);
  });
})();
