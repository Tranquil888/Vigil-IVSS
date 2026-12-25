(() => {
  if ("serviceWorker" in navigator) {
    window.addEventListener("load", () => {
      navigator.serviceWorker.register("/static/sw.js", { scope: "/" }).catch(() => {});
    });
  }
  const meta = document.querySelector('meta[name="csrf-token"]');
  const csrf = meta ? meta.content : "";
  const startLiveStreams = () => {
    for (const image of document.querySelectorAll("[data-live-src]")) {
      if (!image.getAttribute("src")) image.setAttribute("src", image.dataset.liveSrc);
    }
  };
  // Start long-lived MJPEG responses after the document load event so the page
  // becomes interactive immediately and automated navigation does not block.
  if (document.readyState === "complete") startLiveStreams();
  else window.addEventListener("load", startLiveStreams, { once: true });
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
    for (const element of Array.from(form.elements)) {
      if (!element.name || element.disabled || element.name === "_csrf") continue;
      if (element.type === "file") continue;
      if (element.type === "submit" || element.type === "button") continue;
      if (element.type === "radio" && !element.checked) continue;
      let value;
      if (element.type === "checkbox") value = Boolean(element.checked);
      else value = element.value;
      if (data[element.name] === undefined) data[element.name] = value;
      else if (Array.isArray(data[element.name])) data[element.name].push(value);
      else data[element.name] = [data[element.name], value];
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
  const onvifProfilesResults = document.querySelector("[data-onvif-profiles-results]");
  const onvifStatus = document.querySelector("[data-onvif-status]");
  const textNode = (tag, className, value) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (value !== undefined && value !== null) node.textContent = String(value);
    return node;
  };
  const hostFromXaddr = (xaddr) => {
    try {
      const parsed = new URL(String(xaddr).split(" ")[0]);
      return parsed.host;
    } catch (err) {
      return String(xaddr || "").split(" ")[0].replace(/^[a-z]+:\/\//i, "").split("/")[0];
    }
  };
  const fillCameraForm = (details) => {
    const form = document.querySelector("[data-camera-create]");
    if (!form) return;
    for (const [name, value] of Object.entries(details)) {
      const input = form.querySelector('[name="' + name + '"]');
      if (input && value !== undefined && value !== null) input.value = String(value);
    }
    form.scrollIntoView({ block: "center", behavior: "smooth" });
  };
  const renderDiscovered = (devices) => {
    if (!onvifResults) return;
    onvifResults.textContent = "";
    onvifResults.hidden = !devices || !devices.length;
    if (!devices || !devices.length) {
      if (onvifStatus) onvifStatus.textContent = "No ONVIF devices discovered on this network.";
      return;
    }
    if (onvifStatus) onvifStatus.textContent = "Discovered " + devices.length + " device(s).";
    for (const device of devices) {
      const xaddr = (device.xaddrs || [])[0] || "";
      const host = hostFromXaddr(xaddr);
      const card = textNode("article", "card");
      card.append(textNode("h3", "", host || "ONVIF device"));
      const types = (device.types || []).join(", ");
      const scopes = (device.scopes || []).join(" ");
      const nameMatch = scopes.match(/name=([^&\s]+)/i);
      const modelMatch = scopes.match(/hardware=([^&\s]+)/i);
      card.append(textNode("div", "muted small", types));
      if (scopes) card.append(textNode("div", "muted small path", scopes));
      const actions = textNode("div", "actions");
      const profileButton = textNode("button", "", "Load profiles");
      profileButton.type = "button";
      const hostInput = document.querySelector('[data-onvif-profiles] [name="host"]');
      profileButton.addEventListener("click", () => {
        if (hostInput) {
          hostInput.value = host;
          hostInput.focus();
        }
      });
      const addButton = textNode("button", "primary", "Use host");
      addButton.type = "button";
      addButton.dataset.onvifAdd = "1";
      addButton.addEventListener("click", () => {
        const slug = (nameMatch ? nameMatch[1] : host).toLowerCase().replace(/[^a-z0-9_-]+/g, "-").replace(/^-+|-+$/g, "") || "camera";
        fillCameraForm({
          id: slug.slice(0, 40),
          name: (nameMatch && decodeURIComponent(nameMatch[1])) || modelMatch?.[1] || host || "ONVIF camera",
          source: "onvif://" + host,
        });
      });
      actions.append(profileButton, addButton);
      card.append(actions);
      onvifResults.append(card);
    }
  };
  const renderProfiles = (payload) => {
    if (!onvifProfilesResults) return;
    onvifProfilesResults.textContent = "";
    const profiles = (payload && payload.profiles) || [];
    onvifProfilesResults.hidden = !profiles.length;
    if (!profiles.length) {
      if (onvifStatus) onvifStatus.textContent = "No media profiles returned by the device.";
      return;
    }
    const device = (payload && payload.device) || {};
    const form = document.querySelector("[data-onvif-profiles]");
    const host = form ? form.querySelector('[name="host"]').value.trim() : "";
    const username = form ? form.querySelector('[name="username"]').value : "";
    const password = form ? form.querySelector('[name="password"]').value : "";
    const encodedUser = encodeURIComponent(username);
    const encodedPass = encodeURIComponent(password);
    const authority = username ? encodedUser + (password ? ":" + encodedPass : "") + "@" + host : host;
    const model = device.model || device.manufacturer || host;
    const card = textNode("article", "card");
    card.append(textNode("h3", "", model + " — " + profiles.length + " profile(s)"));
    const select = document.createElement("select");
    select.dataset.onvifProfileSelect = "1";
    for (const profile of profiles) {
      const option = document.createElement("option");
      option.value = profile.token;
      option.textContent = (profile.name || profile.token) + " (" + profile.token + (profile.width ? ", " + profile.width + "×" + profile.height : "") + ")";
      select.append(option);
    }
    const label = textNode("label", "", "Media profile");
    label.append(select);
    const actions = textNode("div", "actions");
    const addButton = textNode("button", "primary", "Add camera from profile");
    addButton.type = "button";
    addButton.dataset.onvifAdd = "1";
    addButton.addEventListener("click", async () => {
      const token = select.value;
      const chosen = profiles.find((item) => item.token === token) || profiles[0];
      const base = (host.split(":")[0] || "onvif").toLowerCase().replace(/[^a-z0-9_-]+/g, "-").replace(/^-+|-+$/g, "") || "onvif";
      let cameraId = base.slice(0, 36);
      addButton.disabled = true;
      try {
        let attempt = 0;
        while (attempt < 20) {
          const candidate = attempt === 0 ? cameraId : cameraId + "-" + (attempt + 1);
          const suffix = chosen && String(chosen.token || "").toLowerCase().replace(/[^a-z0-9_-]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 12);
          try {
            await api("POST", "/api/cameras", {
              id: candidate,
              name: model + (chosen && chosen.name ? " — " + chosen.name : ""),
              source: "onvif://" + authority,
            });
            window.location.reload();
            return;
          } catch (err) {
            if (/already exists/i.test(String(err.message || err)) || attempt > 0) {
              attempt += 1;
              continue;
            }
            throw err;
          }
        }
      } catch (err) {
        if (onvifStatus) onvifStatus.textContent = "Error: " + (err.message || err);
      } finally {
        addButton.disabled = false;
      }
    });
    actions.append(addButton);
    card.append(label, actions);
    onvifProfilesResults.append(card);
  };
  const discoverButton = document.querySelector("[data-onvif-discover]");
  if (discoverButton) {
    discoverButton.addEventListener("click", async () => {
      if (onvifStatus) onvifStatus.textContent = "Discovering…";
      try {
        const devices = await api("POST", "/api/onvif/discover", {});
        renderDiscovered(devices);
      } catch (err) {
        if (onvifStatus) onvifStatus.textContent = "Error: " + (err.message || err);
      }
    });
  }
  const profilesForm = document.querySelector("[data-onvif-profiles]");
  if (profilesForm) {
    profilesForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (onvifStatus) onvifStatus.textContent = "Loading profiles…";
      try {
        const payload = await api("POST", "/api/onvif/profiles", formPayload(profilesForm));
        if (onvifStatus) onvifStatus.textContent = "Profiles loaded.";
        renderProfiles(payload);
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
      const feedback =
        settingsForm.querySelector("[data-settings-toml-feedback]") ||
        document.querySelector("[data-settings-toml-feedback]");
      try {
        await api("POST", "/api/config", { toml: textarea.value });
        if (feedback) feedback.textContent = "Configuration saved and applied.";
      } catch (err) {
        if (feedback) feedback.textContent = "Error: " + (err.message || err);
      }
    });
  }
  document.addEventListener("submit", async (event) => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement)) return;
    if (form.matches("[data-channel-edit]")) {
      event.preventDefault();
      const channelId = form.dataset.channelEdit;
      const body = formPayload(form);
      if (body.cooldown_s !== undefined) body.cooldown_s = Number(body.cooldown_s) || 0;
      try {
        await api("PATCH", "/api/notifications/channels/" + encodeURIComponent(channelId), body);
        window.location.reload();
      } catch (err) {
        window.alert(err.message || String(err));
      }
      return;
    }
    if (form.matches("[data-api-key-form]")) {
      event.preventDefault();
      const payload = formPayload(form);
      const scopes = String(payload.scopes || "").split(",").map((item) => item.trim()).filter(Boolean);
      if (scopes.length) payload.scopes = scopes;
      else delete payload.scopes;
      try {
        const result = await api("POST", "/api/auth/api-keys", payload);
        const output = document.querySelector("[data-key-token]");
        if (output) {
          output.hidden = false;
          output.textContent = "Copy this API key now; it is shown once:\n" + (result.token || "");
        }
        form.reset();
      } catch (err) {
        window.alert(err.message || String(err));
      }
    }
  });
  document.addEventListener("click", async (event) => {
    const button = event.target.closest("[data-channel-test]");
    if (!button) return;
    event.preventDefault();
    const channelId = button.dataset.channelTest;
    const card = button.closest("[data-channel-id]");
    const status = card ? card.querySelector("[data-channel-test-status]") : null;
    button.disabled = true;
    if (status) status.textContent = "Sending test…";
    try {
      const result = await api("POST", "/api/notifications/channels/" + encodeURIComponent(channelId) + "/test", {});
      if (status) {
        status.textContent = "Test result: " + result.status + (result.reason ? " (" + result.reason + ")" : "");
      }
    } catch (err) {
      if (status) status.textContent = "Error: " + (err.message || err);
    } finally {
      button.disabled = false;
    }
  });
  document.addEventListener("click", async (event) => {
    const button = event.target.closest("[data-totp-setup]");
    if (!button) return;
    event.preventDefault();
    const uid = button.dataset.totpSetup;
    const container = document.querySelector('[data-totp-result="' + uid + '"]');
    button.disabled = true;
    try {
      const data = await api("POST", "/api/auth/totp/setup", { user_id: Number(uid) });
      if (!container) return;
      container.hidden = false;
      container.textContent = "";
      container.append(textNode("p", "muted", "Add this secret to your authenticator app, then confirm with a 6-digit code."));
      container.append(textNode("pre", "mono", "Secret: " + data.secret + "\n" + data.otpauth_uri));
      const form = document.createElement("form");
      form.dataset.totpConfirm = uid;
      form.className = "row";
      const label = textNode("label", "", "Authenticator code");
      const input = document.createElement("input");
      input.name = "code";
      input.required = true;
      input.inputMode = "numeric";
      input.autocomplete = "one-time-code";
      label.append(input);
      const submit = textNode("button", "primary", "Confirm 2FA");
      submit.type = "submit";
      form.append(label, submit);
      container.append(form);
    } catch (err) {
      window.alert(err.message || String(err));
    } finally {
      button.disabled = false;
    }
  });
  document.addEventListener("submit", async (event) => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement)) return;
    if (form.matches("[data-totp-confirm]")) {
      event.preventDefault();
      const uid = Number(form.dataset.totpConfirm);
      const code = (form.querySelector('input[name="code"]').value || "").trim();
      try {
        const data = await api("POST", "/api/auth/totp/confirm", { user_id: uid, code });
        const container = document.querySelector('[data-totp-result="' + uid + '"]');
        if (container) {
          container.textContent = "";
          container.append(textNode("p", "notice", "2FA enabled. Save these single-use recovery codes now:"));
          container.append(textNode("pre", "mono", (data.recovery_codes || []).join("\n")));
        }
      } catch (err) {
        window.alert(err.message || String(err));
      }
      return;
    }
    if (form.matches("[data-totp-disable]")) {
      event.preventDefault();
      const uid = Number(form.dataset.userId);
      const code = (form.querySelector('input[name="code"]').value || "").trim();
      try {
        await api("POST", "/api/auth/totp/disable", { user_id: uid, code });
        window.location.reload();
      } catch (err) {
        window.alert(err.message || String(err));
      }
    }
  });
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
      let endMs = endValue ? parseTime(endValue) : Date.now() / 1000;
      if (endValue && endValue.length === 16) endMs += 59.999;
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
        let end = parseTime(endValue);
        // datetime-local without seconds means the entire selected minute.
        if (end !== null && endValue && endValue.length === 16) end += 59.999;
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
          const objectUrl = URL.createObjectURL(blob);
          link.href = objectUrl;
          link.download = "vigil-" + camera + "-clip.mp4";
          document.body.append(link);
          link.click();
          link.remove();
          // Revoking synchronously can cancel the download in Chromium.
          window.setTimeout(() => URL.revokeObjectURL(objectUrl), 2000);
          if (status) status.textContent = "Clip exported.";
        } catch (err) {
          if (status) status.textContent = "Error: " + (err.message || err);
        }
      });
    }
    load();
  }
})();
