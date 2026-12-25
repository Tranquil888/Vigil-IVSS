(() => {
  if ("serviceWorker" in navigator) {
    window.addEventListener("load", () => {
      navigator.serviceWorker.register("/static/sw.js", { scope: "/" }).catch(() => {});
    });
  }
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
  const onvifResults = document.querySelector("[data-onvif-results]");
  const onvifStatus = document.querySelector("[data-onvif-status]");
  const showOnvif = (label, data) => {
    if (onvifStatus) onvifStatus.textContent = label;
    if (onvifResults) {
      onvifResults.hidden = false;
      onvifResults.textContent = JSON.stringify(data, null, 2);
    }
  };
  const discoverButton = document.querySelector("[data-onvif-discover]");
  if (discoverButton) {
    discoverButton.addEventListener("click", async () => {
      if (onvifStatus) onvifStatus.textContent = "Discovering…";
      try {
        showOnvif("Discovered devices", await api("POST", "/api/onvif/discover", {}));
      } catch (err) {
        if (onvifStatus) onvifStatus.textContent = "Error: " + (err.message || err);
      }
    });
  }
  const profilesForm = document.querySelector("[data-onvif-profiles]");
  if (profilesForm) {
    profilesForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      try {
        showOnvif("Device profiles", await api("POST", "/api/onvif/profiles", formPayload(profilesForm)));
      } catch (err) {
        if (onvifStatus) onvifStatus.textContent = "Error: " + (err.message || err);
      }
    });
  }
  const ptzBody = (container, action, button) => ({
    action,
    profile_token: container.querySelector("[data-ptz-profile]").value,
    pan: Number((button && button.dataset.pan) || 0),
    tilt: Number((button && button.dataset.tilt) || 0),
    zoom: Number((button && button.dataset.zoom) || 0),
  });
  const ptzRequest = async (container, action, button) => {
    const camera = container.dataset.ptzCamera;
    const status = container.querySelector("[data-ptz-status]");
    try {
      await api("POST", "/api/cameras/" + encodeURIComponent(camera) + "/ptz", ptzBody(container, action, button));
      if (status) status.textContent = action === "stop" ? "Stopped" : "Moving…";
    } catch (err) {
      if (status) status.textContent = "Error: " + (err.message || err);
    }
  };
  document.addEventListener("pointerdown", (event) => {
    const button = event.target.closest("[data-ptz-move]");
    if (!button) return;
    const container = button.closest("[data-ptz-camera]");
    if (container) ptzRequest(container, "move", button);
  });
  const ptzStop = (event) => {
    const button = event.target.closest("[data-ptz-move]");
    if (!button) return;
    const container = button.closest("[data-ptz-camera]");
    if (container) ptzRequest(container, "stop", button);
  };
  document.addEventListener("pointerup", ptzStop);
  document.addEventListener("pointercancel", ptzStop);
  document.addEventListener("click", (event) => {
    const button = event.target.closest("[data-ptz-stop]");
    if (!button) return;
    const container = button.closest("[data-ptz-camera]");
    if (container) ptzRequest(container, "stop", button);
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
    const list = document.querySelector("[data-playback-list]");
    const video = document.querySelector("[data-playback-video]");
    const track = document.querySelector("[data-playback-timeline]");
    const zoom = document.querySelector("[data-playback-zoom]");
    const scrub = document.querySelector("[data-playback-scrub]");
    const timeLabel = document.querySelector("[data-playback-time]");
    const rangeLabel = document.querySelector("[data-playback-range]");
    let state = { rows: [], events: [], start: 0, end: 0, camera: "" };
    const parseTime = (value) => {
      if (!value) return null;
      const ms = Date.parse(value);
      return Number.isFinite(ms) ? ms / 1000 : Number(value);
    };
    const setTimeLabel = (stamp) => {
      if (timeLabel) timeLabel.textContent = new Date(stamp * 1000).toLocaleString();
    };
    const seekUrl = (row) => "/api/recordings/" + row.id + "/stream";
    const playAt = (stamp) => {
      if (!video || !state.rows.length) return;
      const row = state.rows.find((item) => stamp >= item.start_ts && stamp <= (item.end_ts || item.start_ts + (item.duration || 1))) ||
        state.rows.reduce((best, item) => Math.abs(item.start_ts - stamp) < Math.abs(best.start_ts - stamp) ? item : best, state.rows[0]);
      const offset = Math.max(0, stamp - row.start_ts);
      setTimeLabel(stamp);
      const applySeek = () => {
        try {
          const duration = Number(video.duration);
          video.currentTime = Number.isFinite(duration) && duration > 0 ? Math.min(offset, Math.max(0, duration - 0.1)) : offset;
        } catch (err) {}
        video.play().catch(() => {});
      };
      if (video.dataset.segmentId === String(row.id)) {
        applySeek();
        return;
      }
      video.dataset.segmentId = String(row.id);
      video.src = seekUrl(row);
      video.addEventListener("loadedmetadata", applySeek, { once: true });
    };
    const renderTimeline = () => {
      if (!track) return;
      track.innerHTML = "";
      const span = Math.max(1, state.end - state.start);
      const zoomFactor = Number(zoom ? zoom.value : 1) || 1;
      track.style.width = (100 * zoomFactor) + "%";
      const label = document.createElement("span");
      label.className = "timeline-label";
      label.textContent = new Date(state.start * 1000).toLocaleString() + " → " + new Date(state.end * 1000).toLocaleString();
      track.append(label);
      for (const row of state.rows) {
        const block = document.createElement("button");
        block.type = "button";
        block.className = "timeline-seg";
        const segStart = Math.max(state.start, row.start_ts);
        const segEnd = Math.max(segStart, Math.min(state.end, row.end_ts || row.start_ts + (row.duration || 1)));
        block.style.left = (100 * (segStart - state.start) / span) + "%";
        block.style.width = Math.max(0.5, 100 * (segEnd - segStart) / span) + "%";
        block.title = new Date(row.start_ts * 1000).toLocaleString() + " · " + (row.duration || 0).toFixed(1) + "s";
        block.addEventListener("click", () => playAt(row.start_ts));
        track.append(block);
      }
      for (const item of state.events) {
        const marker = document.createElement("span");
        const isAlert = item.type === "stranger" || item.type === "uncertain_face";
        marker.className = "timeline-event" + (isAlert ? " stranger" : "");
        marker.style.left = (100 * Math.max(0, Math.min(1, (item.ts_start - state.start) / span))) + "%";
        marker.title = item.type + " " + new Date(item.ts_start * 1000).toLocaleString();
        marker.addEventListener("click", () => playAt(item.ts_start));
        track.append(marker);
      }
      if (rangeLabel) rangeLabel.textContent = state.rows.length + " segment(s), " + state.events.length + " event(s)";
    };
    const load = async () => {
      const camera = playback.querySelector('[name="camera"]').value;
      const startValue = playback.querySelector('[name="start"]').value;
      const endValue = playback.querySelector('[name="end"]').value;
      const endMs = endValue ? parseTime(endValue) : Date.now() / 1000;
      const startMs = startValue ? parseTime(startValue) : endMs - 3600;
      const params = new URLSearchParams({ camera, start: String(startMs), end: String(endMs) });
      try {
        const [rows, events] = await Promise.all([
          api("GET", "/api/recordings?" + params.toString()),
          api("GET", "/api/events?" + new URLSearchParams({ camera, limit: "500", since: String(startMs) }).toString()),
        ]);
        state = {
          rows: rows || [],
          events: (events || []).filter((item) => item.ts_start >= startMs && item.ts_start <= endMs),
          start: Math.min(startMs, ...(rows || []).map((row) => row.start_ts), ...((events || []).map((e) => e.ts_start))),
          end: Math.max(endMs, ...(rows || []).map((row) => row.end_ts || row.start_ts), ...((events || []).map((e) => e.ts_start))),
          camera,
        };
        if (!Number.isFinite(state.start)) state.start = startMs;
        if (!Number.isFinite(state.end)) state.end = endMs;
        list.innerHTML = "";
        for (const row of state.rows) {
          const item = document.createElement("div");
          item.className = "timeline-row";
          const label = document.createElement("span");
          label.textContent = new Date(row.start_ts * 1000).toLocaleString() + " · " + (row.duration || 0).toFixed(1) + "s";
          const play = document.createElement("button");
          play.type = "button";
          play.textContent = "Play";
          play.addEventListener("click", () => playAt(row.start_ts));
          const link = document.createElement("a");
          link.href = "/api/recordings/" + row.id + "/stream";
          link.textContent = "Download";
          item.append(label, play, link);
          list.append(item);
        }
        if (!state.rows.length) list.textContent = "No recordings in that range.";
        if (scrub) scrub.value = "0";
        setTimeLabel(state.start);
        renderTimeline();
      } catch (err) {
        list.textContent = "Error: " + (err.message || err);
      }
    };
    playback.addEventListener("submit", (event) => { event.preventDefault(); load(); });
    if (zoom) zoom.addEventListener("input", renderTimeline);
    if (scrub) {
      scrub.addEventListener("input", () => {
        const span = Math.max(1, state.end - state.start);
        playAt(state.start + (Number(scrub.value) / 1000) * span);
      });
    }
    if (video) {
      video.addEventListener("timeupdate", () => {
        if (!scrub || !state.rows.length || !video.dataset.segmentId) return;
        const row = state.rows.find((item) => String(item.id) === video.dataset.segmentId);
        if (!row) return;
        const span = Math.max(1, state.end - state.start);
        const stamp = row.start_ts + (Number(video.currentTime) || 0);
        scrub.value = String(Math.round(1000 * Math.max(0, Math.min(1, (stamp - state.start) / span))));
        setTimeLabel(stamp);
      });
    }
    const exportForm = document.querySelector("[data-playback-export]");
    if (exportForm) {
      exportForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        const status = document.querySelector("[data-export-status]");
        const camera = playback.querySelector('[name="camera"]').value;
        const startValue = exportForm.querySelector('[name="start"]').value;
        const endValue = exportForm.querySelector('[name="end"]').value;
        const start = parseTime(startValue);
        const end = parseTime(endValue);
        if (start === null || end === null) {
          if (status) status.textContent = "Choose export start and end.";
          return;
        }
        try {
          if (status) status.textContent = "Exporting…";
          const response = await fetch("/api/clips/export", {
            method: "POST",
            credentials: "same-origin",
            headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
            body: JSON.stringify({ camera, start, end, redact: exportForm.querySelector('[name="redact"]').checked }),
          });
          if (!response.ok) {
            const text = await response.text();
            throw new Error(text || ("HTTP " + response.status));
          }
          const blob = await response.blob();
          const link = document.createElement("a");
          link.href = URL.createObjectURL(blob);
          link.download = "vigil-" + camera + "-clip.mp4";
          document.body.append(link);
          link.click();
          link.remove();
          URL.revokeObjectURL(link.href);
          if (status) status.textContent = "Clip exported.";
        } catch (err) {
          if (status) status.textContent = "Error: " + (err.message || err);
        }
      });
    }
    load();
  }
})();
