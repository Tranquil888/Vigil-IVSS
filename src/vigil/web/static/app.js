(() => {
  const meta = document.querySelector('meta[name="csrf-token"]');
  const csrf = meta ? meta.content : "";
  async function api(method, url, body) {
    const init = { method, headers: { "X-CSRF-Token": csrf, "Accept": "application/json" }, credentials: "same-origin" };
    if (body instanceof FormData) {
      init.body = body;
    } else if (body !== undefined && body !== null) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(body);
    }
    const response = await fetch(url, init);
    if (response.status === 401) {
      window.location.href = "/login";
      throw new Error("authentication required");
    }
    const type = response.headers.get("content-type") || "";
    const data = type.includes("application/json") ? await response.json() : await response.text();
    if (!response.ok) {
      const message = data && typeof data === "object" ? (data.error || JSON.stringify(data)) : String(data);
      throw new Error(message || ("HTTP " + response.status));
    }
    return data;
  }
  function formPayload(form) {
    const data = {};
    for (const [key, value] of new FormData(form).entries()) {
      if (key === "_csrf") continue;
      if (value instanceof File) continue;
      if (data[key] === undefined) data[key] = value;
      else if (Array.isArray(data[key])) data[key].push(value);
      else data[key] = [data[key], value];
    }
    return data;
  }
  document.addEventListener("submit", async (event) => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement) || !form.dataset.apiForm) return;
    event.preventDefault();
    try {
      const method = (form.dataset.method || "POST").toUpperCase();
      const hasFile = Array.from(form.elements).some((el) => el.type === "file" && el.files && el.files.length);
      let body;
      if (hasFile) {
        body = new FormData(form);
      } else {
        body = formPayload(form);
      }
      const result = await api(method, form.dataset.apiForm, body);
      const target = form.dataset.redirect || window.location.pathname;
      if (typeof target === "string" && target.startsWith("/")) window.location.href = target;
      else window.location.reload();
      if (result && result.message) window.alert(result.message);
    } catch (err) {
      window.alert(err.message || String(err));
    }
  });
  document.addEventListener("click", async (event) => {
    const button = event.target.closest("[data-api-action]");
    if (!button) return;
    event.preventDefault();
    if (button.dataset.confirm && !window.confirm(button.dataset.confirm)) return;
    try {
      await api(button.dataset.method || "POST", button.dataset.apiAction, button.dataset.body ? JSON.parse(button.dataset.body) : undefined);
      window.location.reload();
    } catch (err) {
      window.alert(err.message || String(err));
    }
  });
  const settingsForm = document.querySelector("[data-settings-form]");
  if (settingsForm) {
    settingsForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      const textarea = settingsForm.querySelector("textarea");
      const feedback = document.querySelector("[data-settings-feedback]");
      try {
        await api("POST", "/api/config", { toml: textarea.value });
        if (feedback) feedback.textContent = "Configuration saved and applied.";
      } catch (err) {
        if (feedback) feedback.textContent = "Error: " + (err.message || err);
      }
    });
  }
  const playback = document.querySelector("[data-playback]");
  if (playback) {
    const load = async () => {
      const camera = playback.querySelector('[name="camera"]').value;
      const start = playback.querySelector('[name="start"]').value;
      const end = playback.querySelector('[name="end"]').value;
      const list = document.querySelector("[data-playback-list]");
      const video = document.querySelector("[data-playback-video]");
      const params = new URLSearchParams({ camera });
      if (start) params.set("start", start);
      if (end) params.set("end", end);
      try {
        const rows = await api("GET", "/api/recordings?" + params.toString());
        list.innerHTML = "";
        for (const row of rows) {
          const item = document.createElement("div");
          item.className = "timeline-row";
          const label = document.createElement("span");
          label.textContent = new Date(row.start_ts * 1000).toLocaleString() + " · " + (row.duration || 0).toFixed(1) + "s";
          const play = document.createElement("button");
          play.type = "button";
          play.textContent = "Play";
          play.addEventListener("click", () => { if (video) video.src = "/api/recordings/" + row.id + "/stream"; });
          const link = document.createElement("a");
          link.href = "/api/recordings/" + row.id + "/stream";
          link.textContent = "Download";
          item.append(label, play, link);
          list.append(item);
        }
        if (!rows.length) list.textContent = "No recordings in that range.";
      } catch (err) {
        list.textContent = "Error: " + (err.message || err);
      }
    };
    playback.addEventListener("submit", (event) => { event.preventDefault(); load(); });
    load();
  }
})();
