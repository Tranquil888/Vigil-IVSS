(() => {
  const root = document.querySelector("[data-zones-page]");
  if (!root) return;
  const canEdit = root.dataset.canEdit === "true";
  const meta = document.querySelector('meta[name="csrf-token"]');
  const csrf = meta ? meta.content : "";
  const cameraSelect = root.querySelector("[data-zone-camera]");
  const canvas = root.querySelector("[data-zone-canvas]");
  const nameInput = root.querySelector("[data-zone-name]");
  const thresholdInput = root.querySelector("[data-zone-threshold]");
  const excludeInput = root.querySelector("[data-zone-exclude]");
  const zoneStatus = root.querySelector("[data-zone-status]");
  const zoneList = root.querySelector("[data-zone-list]");
  const ruleForm = root.querySelector("[data-rule-form]");
  const rulesList = root.querySelector("[data-rules-list]");
  const ruleStatus = root.querySelector("[data-rule-status]");
  const ruleLineInput = ruleForm ? ruleForm.querySelector("[data-rule-line]") : null;

  async function api(method, url, body) {
    const init = {
      method,
      credentials: "same-origin",
      headers: { Accept: "application/json", "X-CSRF-Token": csrf },
    };
    if (body !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(body);
    }
    const response = await fetch(url, init);
    let data = null;
    try { data = await response.json(); } catch (err) { data = null; }
    if (!response.ok) throw new Error((data && data.error) || ("HTTP " + response.status));
    return data;
  }
  function text(tag, className, value) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (value !== undefined && value !== null) node.textContent = String(value);
    return node;
  }

  const state = {
    camera: cameraSelect ? cameraSelect.value : "",
    zones: [],
    selection: -1,
    draft: [],
    dragging: null,
    lineMode: false,
    linePoints: [],
    rules: [],
    snapshot: null,
  };

  function drawBackground(ctx, width, height) {
    ctx.fillStyle = "#000";
    ctx.fillRect(0, 0, width, height);
    if (!state.snapshot) return;
    const iw = state.snapshot.naturalWidth || state.snapshot.width;
    const ih = state.snapshot.naturalHeight || state.snapshot.height;
    if (!iw || !ih) return;
    const scale = Math.min(width / iw, height / ih);
    const dw = iw * scale;
    const dh = ih * scale;
    ctx.drawImage(state.snapshot, (width - dw) / 2, (height - dh) / 2, dw, dh);
  }
  function drawPolygon(ctx, points, width, height, color, fill, selected) {
    if (!points || points.length < 2) return;
    ctx.beginPath();
    points.forEach((point, index) => {
      const x = point[0] * width;
      const y = point[1] * height;
      if (index === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    if (points.length >= 3) ctx.closePath();
    if (fill && points.length >= 3) {
      ctx.fillStyle = fill;
      ctx.fill();
    }
    ctx.lineWidth = selected ? 3 : 2;
    ctx.strokeStyle = color;
    ctx.stroke();
    if (selected) {
      for (const point of points) {
        ctx.beginPath();
        ctx.arc(point[0] * width, point[1] * height, 6, 0, Math.PI * 2);
        ctx.fillStyle = color;
        ctx.fill();
      }
    }
  }
  function render() {
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    const width = canvas.width;
    const height = canvas.height;
    drawBackground(ctx, width, height);
    state.zones.forEach((zone, index) => {
      const color = zone.exclude ? "#dc8383" : "#7cc79a";
      drawPolygon(ctx, zone.points, width, height, color, zone.exclude ? "rgba(220,131,131,0.16)" : "rgba(124,199,154,0.14)", index === state.selection);
    });
    drawPolygon(ctx, state.draft, width, height, "#c9a45c", "rgba(201,164,92,0.14)", false);
    if (state.linePoints.length) {
      drawPolygon(ctx, state.linePoints, width, height, "#c9a45c", "", true);
    }
  }
  function selectZone(index) {
    state.selection = index;
    if (index >= 0 && state.zones[index]) {
      if (nameInput) nameInput.value = state.zones[index].name || "";
      if (excludeInput) excludeInput.checked = Boolean(state.zones[index].exclude);
      if (thresholdInput) thresholdInput.value = state.zones[index].threshold_pct == null ? "" : state.zones[index].threshold_pct;
    }
    renderZoneList();
    render();
  }
  function renderZoneList() {
    if (!zoneList) return;
    zoneList.textContent = "";
    if (!state.zones.length) {
      zoneList.append(text("span", "muted", "No zones yet. Draw a polygon to add one."));
      return;
    }
    state.zones.forEach((zone, index) => {
      const row = text("div", "zone-row" + (index === state.selection ? " selected" : ""));
      row.dataset.zoneRow = zone.name || String(index);
      row.append(text("span", "", (zone.name || "zone " + (index + 1)) + (zone.exclude ? " (exclude)" : "")));
      const actions = text("span", "actions");
      const edit = text("button", "", "Edit");
      edit.type = "button";
      edit.addEventListener("click", () => selectZone(index));
      actions.append(edit);
      if (canEdit) {
        const remove = text("button", "danger", "Delete");
        remove.type = "button";
        remove.addEventListener("click", () => {
          state.zones.splice(index, 1);
          state.selection = -1;
          renderZoneList();
          render();
        });
        actions.append(remove);
      }
      row.append(actions);
      zoneList.append(row);
    });
  }
  function canvasPoint(event) {
    const rect = canvas.getBoundingClientRect();
    return [
      Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width)),
      Math.max(0, Math.min(1, (event.clientY - rect.top) / rect.height)),
    ];
  }
  function finishPolygon() {
    if (!canEdit) return;
    if (state.draft.length < 3) {
      if (zoneStatus) zoneStatus.textContent = "Add at least 3 points to a polygon.";
      return;
    }
    const name = (nameInput ? nameInput.value : "").trim();
    if (!name) {
      if (zoneStatus) zoneStatus.textContent = "Enter a zone name first.";
      return;
    }
    const rawThreshold = thresholdInput ? thresholdInput.value.trim() : "";
    const zone = {
      name,
      points: state.draft.map((point) => [Number(point[0].toFixed(4)), Number(point[1].toFixed(4))]),
      exclude: Boolean(excludeInput && excludeInput.checked),
    };
    if (rawThreshold !== "") zone.threshold_pct = Number(rawThreshold);
    const existing = state.zones.findIndex((item) => item.name === name);
    if (existing >= 0) state.zones[existing] = zone;
    else state.zones.push(zone);
    state.draft = [];
    if (nameInput) nameInput.value = "";
    if (excludeInput) excludeInput.checked = false;
    state.selection = existing >= 0 ? existing : state.zones.length - 1;
    if (zoneStatus) zoneStatus.textContent = "Zone added. Save zones to apply.";
    renderZoneList();
    render();
  }
  function loadSnapshot() {
    state.snapshot = null;
    if (!state.camera) return;
    const image = new Image();
    image.onload = () => {
      state.snapshot = image;
      render();
    };
    image.onerror = () => { state.snapshot = null; render(); };
    image.src = "/api/cameras/" + encodeURIComponent(state.camera) + "/snapshot.jpg?t=" + Date.now();
  }
  async function loadZones() {
    state.camera = cameraSelect ? cameraSelect.value : "";
    state.selection = -1;
    state.draft = [];
    state.linePoints = [];
    if (ruleLineInput) ruleLineInput.value = "";
    if (!state.camera) {
      state.zones = [];
      renderZoneList();
      render();
      return;
    }
    try {
      const data = await api("GET", "/api/cameras/" + encodeURIComponent(state.camera) + "/zones");
      state.zones = Array.isArray(data.zones) ? data.zones : [];
      renderZoneList();
      render();
      loadSnapshot();
      if (zoneStatus) zoneStatus.textContent = state.zones.length + " zone(s) loaded.";
    } catch (err) {
      if (zoneStatus) zoneStatus.textContent = "Error: " + (err.message || err);
    }
  }
  if (cameraSelect) cameraSelect.addEventListener("change", loadZones);
  if (canvas) {
    canvas.addEventListener("pointerdown", (event) => {
      if (!canEdit || !state.camera) return;
      const point = canvasPoint(event);
      if (state.lineMode) {
        if (state.linePoints.length >= 2) state.linePoints = [];
        state.linePoints.push(point);
        if (ruleLineInput) {
          ruleLineInput.value = state.linePoints
            .map((item) => item[0].toFixed(4) + "," + item[1].toFixed(4))
            .join(";");
        }
        if (state.linePoints.length === 2) {
          state.lineMode = false;
          if (ruleStatus) ruleStatus.textContent = "Rule line captured.";
        }
        render();
        return;
      }
      if (state.selection >= 0 && state.zones[state.selection]) {
        const points = state.zones[state.selection].points || [];
        for (let index = 0; index < points.length; index += 1) {
          const dx = (points[index][0] - point[0]) * canvas.width;
          const dy = (points[index][1] - point[1]) * canvas.height;
          if (Math.hypot(dx, dy) <= 14) {
            state.dragging = { zone: state.selection, point: index };
            canvas.setPointerCapture(event.pointerId);
            return;
          }
        }
      }
      state.draft.push(point);
      if (zoneStatus) zoneStatus.textContent = state.draft.length + " point(s) drawn.";
      render();
    });
    canvas.addEventListener("pointermove", (event) => {
      if (!state.dragging) return;
      const point = canvasPoint(event);
      const zone = state.zones[state.dragging.zone];
      if (!zone) return;
      zone.points[state.dragging.point] = [point[0], point[1]];
      render();
    });
    const stopDrag = () => { state.dragging = null; };
    canvas.addEventListener("pointerup", stopDrag);
    canvas.addEventListener("pointercancel", stopDrag);
    canvas.addEventListener("dblclick", (event) => {
      event.preventDefault();
      finishPolygon();
    });
  }
  root.querySelectorAll("[data-zone-mode]").forEach((button) => {
    button.addEventListener("click", () => {
      state.lineMode = false;
      if (zoneStatus) zoneStatus.textContent = "Click the canvas to add polygon points; drag handles to adjust.";
    });
  });
  const finishButton = root.querySelector("[data-zone-finish]");
  if (finishButton) finishButton.addEventListener("click", finishPolygon);
  const clearButton = root.querySelector("[data-zone-clear]");
  if (clearButton) clearButton.addEventListener("click", () => {
    state.draft = [];
    state.linePoints = [];
    if (ruleLineInput) ruleLineInput.value = "";
    render();
  });
  const lineButton = root.querySelector("[data-zone-line-mode]");
  if (lineButton) lineButton.addEventListener("click", () => {
    state.lineMode = true;
    state.linePoints = [];
    if (ruleLineInput) ruleLineInput.value = "";
    if (ruleStatus) ruleStatus.textContent = "Click two points on the canvas for the rule line.";
    render();
  });
  const saveButton = root.querySelector("[data-zone-save]");
  if (saveButton) saveButton.addEventListener("click", async () => {
    if (!state.camera) return;
    saveButton.disabled = true;
    try {
      const result = await api(
        "PUT",
        "/api/cameras/" + encodeURIComponent(state.camera) + "/zones",
        { zones: state.zones }
      );
      state.zones = Array.isArray(result.zones) ? result.zones : state.zones;
      if (zoneStatus) zoneStatus.textContent = "Zones saved and applied.";
      renderZoneList();
      render();
    } catch (err) {
      if (zoneStatus) zoneStatus.textContent = "Error: " + (err.message || err);
    } finally {
      saveButton.disabled = !canEdit;
    }
  });

  async function loadRules() {
    if (!rulesList) return;
    try {
      const data = await api("GET", "/api/rules");
      state.rules = Array.isArray(data) ? data : [];
      renderRules();
    } catch (err) {
      rulesList.textContent = "Error: " + (err.message || err);
    }
  }
  function renderRules() {
    if (!rulesList) return;
    rulesList.textContent = "";
    if (!state.rules.length) {
      rulesList.append(text("span", "muted", "No rules yet."));
      return;
    }
    state.rules.forEach((rule) => {
      const row = text("div", "zone-row");
      row.dataset.ruleRow = rule.name;
      row.append(text("span", "", rule.name + " · " + (rule.kind || "presence") + " · " + (rule.camera || "any camera") + (rule.enabled === false ? " · disabled" : "")));
      const actions = text("span", "actions");
      if (canEdit) {
        const edit = text("button", "", "Edit");
        edit.type = "button";
        edit.addEventListener("click", () => fillRuleForm(rule));
        const remove = text("button", "danger", "Delete");
        remove.type = "button";
        remove.addEventListener("click", async () => {
          if (!window.confirm("Delete rule " + rule.name + "?")) return;
          try {
            await api("DELETE", "/api/rules/" + encodeURIComponent(rule.name));
            if (ruleForm && ruleForm.dataset.editing === rule.name) resetRuleForm();
            await loadRules();
            if (ruleStatus) ruleStatus.textContent = "Rule deleted.";
          } catch (err) {
            if (ruleStatus) ruleStatus.textContent = "Error: " + (err.message || err);
          }
        });
        actions.append(edit, remove);
      }
      row.append(actions);
      rulesList.append(row);
    });
  }
  function resetRuleForm() {
    if (!ruleForm) return;
    ruleForm.reset();
    delete ruleForm.dataset.editing;
    if (ruleLineInput) ruleLineInput.value = "";
  }
  function fillRuleForm(rule) {
    if (!ruleForm) return;
    resetRuleForm();
    ruleForm.dataset.editing = rule.name;
    const set = (name, value) => {
      const field = ruleForm.elements[name];
      if (!field) return;
      if (field.type === "checkbox") field.checked = Boolean(value);
      else field.value = value == null ? "" : Array.isArray(value) ? value.join(", ") : String(value);
    };
    set("name", rule.name);
    set("camera", rule.camera || "");
    set("profile", rule.profile || "");
    set("kind", rule.kind || "presence");
    set("when", rule.when || []);
    set("zone", rule.zone || "");
    set("actions", rule.actions || []);
    set("loiter_s", rule.loiter_s || 0);
    set("count_min", rule.count_min || 1);
    set("cooldown_s", rule.cooldown_s || 0);
    set("enabled", rule.enabled !== false);
    if (ruleLineInput) {
      ruleLineInput.value = Array.isArray(rule.line)
        ? rule.line.map((point) => point[0] + "," + point[1]).join(";")
        : "";
    }
    if (ruleStatus) ruleStatus.textContent = "Editing " + rule.name;
  }
  if (ruleForm) {
    ruleForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (!canEdit) return;
      const payload = {};
      for (const field of Array.from(ruleForm.elements)) {
        if (!field.name || field.disabled) continue;
        if (field.type === "checkbox") payload[field.name] = Boolean(field.checked);
        else if (field.type === "number") payload[field.name] = Number(field.value) || 0;
        else payload[field.name] = field.value;
      }
      payload.when = String(payload.when || "").split(",").map((item) => item.trim()).filter(Boolean);
      payload.actions = String(payload.actions || "").split(",").map((item) => item.trim()).filter(Boolean);
      payload.camera = payload.camera ? payload.camera : null;
      payload.zone = payload.zone ? payload.zone : null;
      payload.profile = payload.profile ? payload.profile : null;
      if (!payload.kind) payload.kind = null;
      const lineText = String(payload.line || "").trim();
      if (lineText) {
        payload.line = lineText.split(";").map((pair) => pair.split(",").map((item) => Number(item.trim())));
      } else {
        payload.line = [];
      }
      const editing = ruleForm.dataset.editing;
      try {
        if (editing) {
          await api("PATCH", "/api/rules/" + encodeURIComponent(editing), payload);
          if (ruleStatus) ruleStatus.textContent = "Rule updated.";
        } else {
          await api("POST", "/api/rules", payload);
          if (ruleStatus) ruleStatus.textContent = "Rule created.";
        }
        resetRuleForm();
        await loadRules();
      } catch (err) {
        if (ruleStatus) ruleStatus.textContent = "Error: " + (err.message || err);
      }
    });
  }
  loadZones();
  loadRules();
})();
