(function () {
  "use strict";

  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));

  let state = {
    running: false,
    bridge: {},
    config: {},
    monitors: [],
    profiles: [],
  };
  let toastTimer = null;

  function showToast(msg, isErr = false) {
    const el = $("#toast");
    el.textContent = msg;
    el.classList.toggle("err", !!isErr);
    el.classList.remove("hidden");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add("hidden"), 3500);
  }

  async function api(method, payload) {
    const opts = { method: "POST", headers: { "Content-Type": "application/json" } };
    if (payload !== undefined) opts.body = JSON.stringify(payload);
    const res = await fetch(`/api/${method}`, opts);
    const data = await res.json();
    if (!res.ok || data.ok === false) {
      throw new Error(data.error || `HTTP ${res.status}`);
    }
    return data.result;
  }

  function renderStatus() {
    const running = !!state.running;
    const br = state.bridge || {};
    const brRunning = !!br.running;
    const brPaused = !!br.paused;
    const brConnected = !!br.connected;

    const dot = $("#hdr-dot");
    dot.className = "dot " + (running && brConnected ? "ok" : running || brRunning ? "warn" : "");

    const pillH = $("#pill-hyperhdr");
    pillH.textContent = running ? "Running" : "Stopped";
    pillH.className = "pill " + (running ? "ok" : "off");

    const cfg = state.config || {};
    const target = cfg.connection_type === "socket"
      ? `unix:${cfg.socket_path || "/tmp/hyperhdr-domain"}`
      : `${cfg.host || "127.0.0.1"}:${cfg.port || 19400}`;
    $("#hyperhdr-meta").textContent = `Target: ${target} · Build: ${cfg.hyperhdr_build || "custom"}`;

    const pillB = $("#pill-bridge");
    if (!brRunning) {
      pillB.textContent = "Stopped";
      pillB.className = "pill off";
    } else if (brPaused) {
      pillB.textContent = "Paused";
      pillB.className = "pill warn";
    } else if (brConnected) {
      pillB.textContent = "Streaming";
      pillB.className = "pill ok";
    } else {
      pillB.textContent = "Waiting";
      pillB.className = "pill warn";
    }

    const src = br.source || "none";
    const mon = br.monitor ? ` · Monitor: ${br.monitor}` : "";
    $("#bridge-meta").textContent = `Source: ${src}${mon} · ${cfg.width || 128}×${cfg.height || 72} @ ${cfg.fps || 30} FPS`;

    const quickPause = $("#btn-quick-pause");
    quickPause.textContent = brRunning && !brPaused ? "Pause Capture" : "Resume Capture";

    const pillM = $("#pill-monitor");
    pillM.textContent = br.monitor || cfg.kms_monitor || "auto";
  }

  function renderMonitors() {
    const sel = $("#select-monitor");
    const current = (state.config && state.config.kms_monitor) || "auto";
    const base = [
      { value: "auto", label: "Auto (prefer external)" },
      { value: "external", label: "External" },
      { value: "internal", label: "Internal panel" },
    ];
    sel.innerHTML = "";
    for (const opt of base) {
      const o = document.createElement("option");
      o.value = opt.value;
      o.textContent = opt.label;
      sel.appendChild(o);
    }
    for (const m of state.monitors || []) {
      const o = document.createElement("option");
      o.value = m;
      o.textContent = m;
      sel.appendChild(o);
    }
    if (!Array.from(sel.options).some((o) => o.value === current)) {
      const o = document.createElement("option");
      o.value = current;
      o.textContent = current;
      sel.appendChild(o);
    }
    sel.value = current;
  }

  function renderProfiles() {
    const sel = $("#select-profile");
    const prev = sel.value || "default";
    sel.innerHTML = "";
    const defOpt = document.createElement("option");
    defOpt.value = "default";
    defOpt.textContent = "Master (default)";
    sel.appendChild(defOpt);
    for (const p of state.profiles || []) {
      const id = p.app_id || p.id;
      if (!id || id === "default") continue;
      const o = document.createElement("option");
      o.value = id;
      o.textContent = p.name ? `${p.name} (${id})` : id;
      sel.appendChild(o);
    }
    if (Array.from(sel.options).some((o) => o.value === prev)) {
      sel.value = prev;
    }
  }

  function populateSettingsForm() {
    const form = $("#settings-form");
    const cfg = state.config || {};
    for (const el of form.elements) {
      if (!el.name || !(el.name in cfg)) continue;
      if (el.type === "checkbox") {
        el.checked = !!cfg[el.name];
      } else {
        el.value = cfg[el.name];
      }
    }
  }

  async function refreshSnapshot() {
    try {
      const res = await fetch("/api/snapshot");
      const snap = await res.json();
      state = snap;
      $("#mode-badge").textContent = snap.standalone
        ? `Standalone · ${snap.version || ""}`
        : `Decky · ${snap.version || ""}`;
      renderStatus();
      renderMonitors();
      renderProfiles();
      populateSettingsForm();
    } catch (err) {
      showToast(`Failed to load status: ${err.message}`, true);
    }
  }

  function connectEvents() {
    const es = new EventSource("/api/events");
    es.addEventListener("hyperled_status_changed", (ev) => {
      try {
        const payload = JSON.parse(ev.data);
        state.running = payload.running;
        state.bridge = payload.bridge;
        state.bg_effect = payload.bg_effect;
        renderStatus();
      } catch (_) {}
    });
  }

  // Tab navigation
  $$(".tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.tab;
      $$(".tab").forEach((b) => b.classList.toggle("active", b === btn));
      $$(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${target}`));
      if (target === "hardware") {
        const frame = $("#hyperhdr-frame");
        if (frame.getAttribute("src") === "about:blank") {
          frame.src = frame.dataset.src;
        }
      }
    });
  });

  // Quick & Dashboard actions
  $("#btn-hyperhdr-start").addEventListener("click", async () => {
    try {
      await api("start_hyperhdr");
      showToast("HyperHDR started");
      await refreshSnapshot();
    } catch (e) { showToast(e.message, true); }
  });

  $("#btn-hyperhdr-stop").addEventListener("click", async () => {
    try {
      await api("stop_hyperhdr");
      showToast("HyperHDR stopped");
      await refreshSnapshot();
    } catch (e) { showToast(e.message, true); }
  });

  $("#btn-bridge-start").addEventListener("click", async () => {
    try {
      await api("start_pipe");
      showToast("Capture bridge started");
      await refreshSnapshot();
    } catch (e) { showToast(e.message, true); }
  });

  $("#btn-bridge-pause").addEventListener("click", async () => {
    try {
      await api("pause_pipe");
      showToast("Capture bridge paused");
      await refreshSnapshot();
    } catch (e) { showToast(e.message, true); }
  });

  $("#btn-bridge-stop").addEventListener("click", async () => {
    try {
      await api("quit_pipe");
      showToast("Capture bridge stopped");
      await refreshSnapshot();
    } catch (e) { showToast(e.message, true); }
  });

  $("#btn-quick-pause").addEventListener("click", async () => {
    const br = state.bridge || {};
    try {
      if (br.running && !br.paused) {
        await api("pause_pipe");
        showToast("Capture paused");
      } else {
        await api("start_pipe");
        showToast("Capture resumed");
      }
      await refreshSnapshot();
    } catch (e) { showToast(e.message, true); }
  });

  $("#btn-monitor-apply").addEventListener("click", async () => {
    const mon = $("#select-monitor").value;
    try {
      const r = await api("set_kms_monitor", { monitor: mon });
      showToast(`Monitor set to ${r.monitor || mon}`);
      await refreshSnapshot();
    } catch (e) { showToast(e.message, true); }
  });

  $("#btn-monitor-next").addEventListener("click", async () => {
    try {
      const r = await api("set_kms_monitor", { monitor: "next" });
      showToast(`Switched monitor to ${r.monitor || "next"}`);
      await refreshSnapshot();
    } catch (e) { showToast(e.message, true); }
  });

  $("#btn-profile-apply").addEventListener("click", async () => {
    const id = $("#select-profile").value;
    try {
      await api("apply_game_profile", { app_id: id });
      $("#pill-profile").textContent = id === "default" ? "Master" : id;
      showToast(`Applied profile: ${id}`);
    } catch (e) { showToast(e.message, true); }
  });

  // Settings form
  $("#settings-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const form = ev.target;
    const updated = Object.assign({}, state.config);
    for (const el of form.elements) {
      if (!el.name) continue;
      if (el.type === "checkbox") {
        updated[el.name] = el.checked;
      } else if (el.type === "number") {
        updated[el.name] = Number(el.value);
      } else {
        updated[el.name] = el.value;
      }
    }
    try {
      await api("set_config", updated);
      showToast("Settings saved");
      await refreshSnapshot();
    } catch (e) { showToast(e.message, true); }
  });

  $("#btn-settings-reload").addEventListener("click", refreshSnapshot);

  // Embedded HyperHDR frame navigation
  $$("[data-hdr-hash]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const frame = $("#hyperhdr-frame");
      frame.src = `/hyperhdr/?embedded=1${btn.dataset.hdrHash}`;
    });
  });

  $("#btn-iframe-reload").addEventListener("click", () => {
    const frame = $("#hyperhdr-frame");
    const cur = frame.getAttribute("src");
    frame.src = cur === "about:blank" ? frame.dataset.src : cur;
  });

  refreshSnapshot();
  connectEvents();
})();
