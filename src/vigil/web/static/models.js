(() => {
  const host = document.querySelector("[data-models-page]");
  if (!host) return;
  const meta = document.querySelector('meta[name="csrf-token"]');
  const csrf = meta ? meta.content : "";

  async function request(method, url, body) {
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
    if (!response.ok) {
      throw new Error((data && (data.error || data.message)) || ("HTTP " + response.status));
    }
    return data;
  }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function bytesLabel(value) {
    let size = Number(value) || 0;
    const units = ["B", "KB", "MB", "GB"];
    let unit = 0;
    while (size >= 1024 && unit < units.length - 1) { size /= 1024; unit += 1; }
    return (unit === 0 ? size : size.toFixed(1)) + " " + units[unit];
  }

  function render(payload) {
    host.textContent = "";
    const backends = payload.backends || {};
    const strip = el("div", "backend-strip");
    for (const name of ["face", "detection"]) {
      const info = backends[name] || {};
      strip.append(el("span", "badge " + (info.available ? "ok" : "warn"),
        name + ": " + (info.available ? (info.provider || info.detector || "ready") : (info.reason || "unavailable"))));
    }
    host.append(strip);

    const table = el("div", "table-wrap");
    const tableEl = el("table", "models-table");
    const head = el("thead");
    const headRow = el("tr");
    for (const label of ["Model", "Kind", "Status", "License / notice", "Actions"]) {
      headRow.append(el("th", "", label));
    }
    head.append(headRow);
    const body = el("tbody");
    for (const model of payload.models || []) {
      const row = el("tr");
      const nameCell = el("td");
      nameCell.append(el("strong", "", model.id));
      nameCell.append(el("div", "muted mono", bytesLabel(model.size_bytes)));
      if (model.fetched_path) nameCell.append(el("div", "muted path", model.fetched_path));
      row.append(nameCell);
      row.append(el("td", "", model.kind || ""));
      const status = el("span", "badge " + (model.verified ? "ok" : model.installed ? "warn" : "muted"), model.verified ? "verified" : model.installed ? "unverified" : "not installed");
      const statusCell = el("td");
      statusCell.append(status);
      if (model.reason && model.installed) statusCell.append(el("div", "muted", model.reason));
      row.append(statusCell);

      const licenseCell = el("td");
      licenseCell.append(el("div", "", model.license || ""));
      licenseCell.append(el("div", "muted small", model.notice || ""));
      row.append(licenseCell);

      const actions = el("td", "model-actions");
      const licenseBox = document.createElement("input");
      licenseBox.type = "checkbox";
      licenseBox.id = "accept-" + model.id;
      licenseBox.dataset.acceptLicense = model.id;
      const licenseLabel = el("label", "inline-check");
      licenseLabel.append(licenseBox, el("span", "", "I accept the license"));
      actions.append(licenseLabel);

      const fetchButton = el("button", "primary", model.installed ? "Re-fetch" : "Fetch");
      fetchButton.type = "button";
      fetchButton.addEventListener("click", async () => {
        if (!licenseBox.checked) {
          statusCell.textContent = "Read the license and tick the acceptance box before fetching.";
          return;
        }
        fetchButton.disabled = true;
        statusCell.textContent = "Fetching and verifying…";
        try {
          await request("POST", "/api/models/fetch", { id: model.id, accept_license: true });
          await refresh();
        } catch (err) {
          statusCell.textContent = "Error: " + (err.message || err);
        } finally {
          fetchButton.disabled = false;
        }
      });
      actions.append(fetchButton);

      const verifyButton = el("button", "", "Verify");
      verifyButton.type = "button";
      verifyButton.addEventListener("click", async () => {
        verifyButton.disabled = true;
        try {
          const result = await request("POST", "/api/models/verify", { id: model.id });
          const verdict = (result.models || [])[0] || {};
          await refresh(verdict.verified ? "Verified " + model.id : "Verification failed: " + (verdict.reason || "unknown"));
        } catch (err) {
          statusCell.textContent = "Error: " + (err.message || err);
        } finally {
          verifyButton.disabled = false;
        }
      });
      actions.append(verifyButton);

      if (model.installed) {
        const removeButton = el("button", "danger", "Remove");
        removeButton.type = "button";
        removeButton.addEventListener("click", async () => {
          if (!window.confirm("Remove " + model.id + " from the models directory?")) return;
          try {
            await request("POST", "/api/models/remove", { id: model.id });
            await refresh();
          } catch (err) {
            statusCell.textContent = "Error: " + (err.message || err);
          }
        });
        actions.append(removeButton);
      }
      row.append(actions);
      body.append(row);
    }
    tableEl.append(head, body);
    table.append(tableEl);
    host.append(table);
  }

  let note = "";
  async function refresh(message) {
    if (message) note = String(message);
    try {
      const payload = await request("GET", "/api/models");
      render(payload);
      if (note) {
        const banner = el("p", "notice", note);
        host.prepend(banner);
        note = "";
      }
    } catch (err) {
      host.textContent = "Could not load models: " + (err.message || err);
    }
  }

  refresh();
})();
