(() => {
  "use strict";

  const state = {
    running: false,
    bridgeRunning: false,
    bridgePaused: false,
    drivers: [],
    deviceCfg: { type: "wled", host: "", port: 19446, colorOrder: "rgb" },
    layout: {
      top: 32,
      bottom: 32,
      left: 18,
      right: 18,
      gap_count: 0,
      gap_position: "center",
      start_position: "bottom-left",
      start_offset: 0,
      direction: "cw",
      corner_leds: true,
      h_depth_pct: 8,
      v_depth_pct: 8,
      edge_gap_pct: 0,
    },
    liveColorsEnabled: false,
    liveColors: null,
    liveTimer: null,
    testingDirection: false,
    blinkingLedIndex: null,
    ledCursor: 0,
    ledPicking: false,
    ledSvgFocused: false,
    testTimer: null,
    wizardStep: "idle",
    wizardRedSeen: "",
    effects: [],
    currentProfileId: "default",
    currentProfile: null,
    startupEffect: null,
    pluginConfig: null,
    hasInternalPanel: true,
  };

  const $ = (id) => document.getElementById(id);

  function showBanner(text, kind = "info") {
    const el = $("global-banner");
    el.textContent = text;
    el.className = "banner" + (kind === "error" ? " banner-error" : kind === "ok" ? " banner-ok" : "");
    el.classList.remove("hidden");
  }

  async function rpc(method, ...args) {
    const resp = await fetch("/api/rpc", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ method, args }),
    });
    const data = await resp.json().catch(() => ({}));
    if (resp.status === 401) {
      $("app-shell").classList.add("hidden");
      $("auth-gate").classList.remove("hidden");
      throw new Error("Session expired");
    }
    if (!resp.ok || !data.ok) {
      throw new Error(data.error || `RPC ${method} failed (${resp.status})`);
    }
    return data.result;
  }

  function rgbToHex(rgb) {
    const arr = Array.isArray(rgb) && rgb.length >= 3 ? rgb : [0, 0, 0];
    return (
      "#" +
      [arr[0], arr[1], arr[2]]
        .map((v) => Math.max(0, Math.min(255, Math.round(Number(v) || 0))).toString(16).padStart(2, "0"))
        .join("")
    );
  }

  function hexToRgb(hex) {
    const clean = String(hex || "#000000").replace("#", "");
    if (clean.length !== 6) return [0, 0, 0];
    return [
      parseInt(clean.slice(0, 2), 16) || 0,
      parseInt(clean.slice(2, 4), 16) || 0,
      parseInt(clean.slice(4, 6), 16) || 0,
    ];
  }

  /* -------- 2D Perimeter Layout Math & SVG Renderer -------- */
  function computePreviewLeds(p) {
    const top = Math.max(0, Math.min(512, Math.round(p.top)));
    const bottom = Math.max(0, Math.min(512, Math.round(p.bottom)));
    const left = Math.max(0, Math.min(512, Math.round(p.left)));
    const right = Math.max(0, Math.min(512, Math.round(p.right)));
    const gapCount = bottom > 0 ? Math.max(0, Math.min(512, Math.round(p.gap_count))) : 0;

    const inset = Math.max(0, Math.min(20, p.edge_gap_pct || 0)) / 100;
    const span = Math.max(0.02, 1 - 2 * inset);
    const hDepth = Math.min(span * 0.5, (Math.max(1, Math.min(45, p.h_depth_pct)) / 100) * span);
    const vDepth = Math.min(span * 0.5, (Math.max(1, Math.min(45, p.v_depth_pct)) / 100) * span);

    const xMin = inset, xMax = 1 - inset, yMin = inset, yMax = 1 - inset;
    const sideTop = p.corner_leds || top === 0 ? yMin : Math.min(yMax, yMin + vDepth);
    const sideBot = p.corner_leds || bottom === 0 ? yMax : Math.max(sideTop, yMax - vDepth);
    const sideSpan = Math.max(0.01, sideBot - sideTop);
    const rd = (v) => Math.round(Math.max(0, Math.min(1, v)) * 10000) / 10000;
    const ring = [];

    if (left > 0) {
      const step = sideSpan / left;
      for (let i = 0; i < left; i++) {
        ring.push({ hmin: rd(xMin), hmax: rd(xMin + hDepth), vmin: rd(sideBot - (i + 1) * step), vmax: rd(sideBot - i * step) });
      }
    }
    const idxTopLeft = ring.length;
    if (top > 0) {
      const step = span / top;
      for (let i = 0; i < top; i++) {
        ring.push({ hmin: rd(xMin + i * step), hmax: rd(xMin + (i + 1) * step), vmin: rd(yMin), vmax: rd(yMin + vDepth) });
      }
    }
    const idxTopRight = ring.length;
    if (right > 0) {
      const step = sideSpan / right;
      for (let i = 0; i < right; i++) {
        ring.push({ hmin: rd(xMax - hDepth), hmax: rd(xMax), vmin: rd(sideTop + i * step), vmax: rd(sideTop + (i + 1) * step) });
      }
    }
    const idxBottomRight = ring.length;
    let idxBottomCenter = ring.length;
    if (bottom > 0) {
      const totalSlots = bottom + gapCount;
      const step = span / totalSlots;
      const gapLeft = Math.floor(bottom / 2);
      const gapRight = bottom - gapLeft;
      for (let slot = 0; slot < totalSlots; slot++) {
        if (slot >= gapRight && slot < gapRight + gapCount) continue;
        if (slot === gapRight + gapCount) idxBottomCenter = ring.length;
        ring.push({ hmin: rd(xMax - (slot + 1) * step), hmax: rd(xMax - slot * step), vmin: rd(yMax - vDepth), vmax: rd(yMax) });
      }
      if (gapCount === 0) idxBottomCenter = idxBottomRight + Math.floor(bottom / 2);
    }

    const n = ring.length;
    if (n === 0) return [];
    const mod = (a, m) => ((a % m) + m) % m;
    const anchors = {
      "bottom-left": 0,
      "top-left": mod(idxTopLeft, n),
      "top-right": mod(idxTopRight, n),
      "bottom-right": mod(idxBottomRight, n),
      "bottom-center": mod(idxBottomCenter, n),
    };
    const anchor = anchors[p.start_position] ?? 0;
    const offset = Math.round(p.start_offset || 0);
    if (p.direction === "cw") {
      const startIdx = mod(anchor + offset, n);
      return ring.slice(startIdx).concat(ring.slice(0, startIdx));
    }
    const firstCcw = mod(anchor - 1 - offset, n);
    const out = [];
    for (let k = 0; k < n; k++) out.push(ring[mod(firstCcw - k, n)]);
    return out;
  }

  function ledHintText() {
    if (state.ledPicking) return "D-pad / arrows: move · L1/R1: step · A / Enter: blink · B / Esc: done";
    if (state.ledSvgFocused) return "Press A / Enter to pick an LED with the D-pad or arrow keys";
    return "Click an LED to blink it, or focus here & press A / Enter to use a controller";
  }

  function updateLedHint() {
    // Patch only the hint so focus changes never rebuild the <rect>s mid-click.
    const el = document.querySelector("#led-svg [data-led-hint]");
    if (el) el.textContent = ledHintText();
  }

  function renderLedSvg() {
    const svg = $("led-svg");
    const leds = computePreviewLeds(state.layout);
    const padX = 28, padY = 22, scrW = 584, scrH = 336;
    const parts = [
      `<rect x="${padX}" y="${padY}" width="${scrW}" height="${scrH}" rx="8" fill="#0d141c" stroke="rgba(255,255,255,0.22)" stroke-width="2" />`,
      `<text x="320" y="175" text-anchor="middle" fill="rgba(255,255,255,0.88)" font-size="16" font-weight="700">${leds.length} LEDs</text>`,
      `<text x="320" y="196" text-anchor="middle" fill="rgba(255,255,255,0.56)" font-size="12">Front View · ${state.layout.direction === "cw" ? "Clockwise (CW)" : "Counter-Clockwise (CCW)"}</text>`,
      `<text data-led-hint="1" x="320" y="215" text-anchor="middle" fill="rgba(255,213,79,0.78)" font-size="11">${ledHintText()}</text>`,
    ];
    if (state.ledCursor >= leds.length) state.ledCursor = Math.max(0, leds.length - 1);
    if (leds.length === 0) state.ledPicking = false;

    leds.forEach((led, idx) => {
      const x = padX + led.hmin * scrW;
      const y = padY + led.vmin * scrH;
      const w = Math.max(2, (led.hmax - led.hmin) * scrW);
      const h = Math.max(2, (led.vmax - led.vmin) * scrH);
      const isSelected = state.blinkingLedIndex === idx;
      const isFirst = idx === 0;
      const isTail = idx > 0 && idx <= 3;
      const live = state.liveColors && state.liveColors[idx];
      const fill = isSelected
        ? "#ff4081"
        : live
          ? `rgb(${live[0]},${live[1]},${live[2]})`
          : isFirst
            ? "#ffffff"
            : isTail
              ? "rgba(26,175,255,0.68)"
              : "rgba(26,159,255,0.24)";
      const stroke = isSelected ? "#ffffff" : isFirst ? "#1a9fff" : "rgba(255,255,255,0.28)";
      parts.push(`<rect data-led-idx="${idx}" style="cursor:pointer" x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${w.toFixed(1)}" height="${h.toFixed(1)}" rx="1.5" fill="${fill}" stroke="${stroke}" stroke-width="${isSelected || isFirst ? 2 : 0.8}"><title>LED #${idx + 1} — Click to blink physical LED</title></rect>`);
      if (isSelected || isFirst || leds.length <= 48 || idx % Math.ceil(leds.length / 24) === 0) {
        parts.push(`<text style="pointer-events:none" x="${(x + w / 2).toFixed(1)}" y="${(y + h / 2 + 3).toFixed(1)}" text-anchor="middle" fill="${isFirst && !isSelected ? "#0b1016" : "rgba(255,255,255,0.88)"}" font-size="${isFirst || isSelected ? 10 : 8.5}" font-weight="700">${isFirst ? "#1" : idx + 1}</text>`);
      }
    });

    if (state.ledPicking && leds[state.ledCursor]) {
      const led = leds[state.ledCursor];
      const x = padX + led.hmin * scrW - 3;
      const y = padY + led.vmin * scrH - 3;
      const w = Math.max(2, (led.hmax - led.hmin) * scrW) + 6;
      const h = Math.max(2, (led.vmax - led.vmin) * scrH) + 6;
      parts.push(`<rect style="pointer-events:none" x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${w.toFixed(1)}" height="${h.toFixed(1)}" rx="3" fill="none" stroke="#ffffff" stroke-width="2.6"><animate attributeName="stroke-opacity" values="1;0.35;1" dur="1.1s" repeatCount="indefinite" /></rect>`);
      parts.push(`<text style="pointer-events:none" x="320" y="234" text-anchor="middle" fill="#ffffff" font-size="12" font-weight="700">LED #${state.ledCursor + 1}</text>`);
    }
    svg.classList.toggle("led-picking", state.ledPicking);

    svg.innerHTML = parts.join("");
    $("btn-save-hardware").textContent = `Save LED Hardware & ${leds.length}-LED Layout`;
  }

  /* -------- Dynamic Controller Fields -------- */
  function renderDriverFields() {
    const container = $("hw-dynamic-fields");
    container.innerHTML = "";
    const drvType = String(state.deviceCfg.type || "wled");
    const desc = state.drivers.find((d) => d.type === drvType) || null;
    const isNet = desc?.category === "network" || ["wled", "ddp", "udpraw", "philipshue", "nanoleaf", "cololight"].includes(drvType);
    const isSer = desc?.category === "serial" || ["adalight", "skydimo", "tpm2", "karate", "atmo"].includes(drvType);

    $("btn-hw-discover").disabled = !state.running || !(desc ? desc.supports_discover : true);
    $("btn-hw-identify").disabled =
      drvType === "file" ||
      desc?.supports_identify === false ||
      !(state.running || ["wled", "ddp", "udpraw"].includes(drvType));

    const addTextField = (key, label, placeholder = "", isInt = false) => {
      const wrap = document.createElement("label");
      wrap.className = "field";
      const sp = document.createElement("span");
      sp.textContent = label;
      const inp = document.createElement("input");
      inp.type = isInt ? "number" : "text";
      inp.placeholder = placeholder;
      inp.value = state.deviceCfg[key] ?? "";
      inp.addEventListener("input", () => {
        state.deviceCfg[key] = isInt ? (parseInt(inp.value, 10) || 0) : inp.value.trim();
      });
      wrap.append(sp, inp);
      container.appendChild(wrap);
    };

    const addBoolField = (key, label, defVal = false) => {
      const wrap = document.createElement("label");
      wrap.className = "toggle-row";
      const inp = document.createElement("input");
      inp.type = "checkbox";
      inp.checked = Boolean(state.deviceCfg[key] ?? defVal);
      inp.addEventListener("change", () => {
        state.deviceCfg[key] = inp.checked;
      });
      const sp = document.createElement("span");
      sp.innerHTML = `<strong>${label}</strong>`;
      wrap.append(inp, sp);
      container.appendChild(wrap);
    };

    if (drvType === "philipshue") {
      addTextField("output", "Hue Bridge IP", "192.168.1.20");
      addTextField("username", "Hue Username / App Key");
      addTextField("clientkey", "Hue Entertainment Client Key");
    } else if (isNet) {
      addTextField("host", "Controller Hostname or IP", "192.168.1.50 or wled.local");
      if ("port" in state.deviceCfg || ["wled", "ddp", "udpraw"].includes(drvType)) {
        if (state.deviceCfg.port == null) state.deviceCfg.port = drvType === "ddp" ? 4048 : 19446;
        addTextField("port", "Streaming Port", "19446", true);
      }
      if (drvType === "wled") addBoolField("restoreOriginalState", "Restore WLED State When Stopped", true);
      if (drvType === "nanoleaf") addTextField("token", "Nanoleaf Auth Token");
    } else if (isSer) {
      if (!state.deviceCfg.output) state.deviceCfg.output = "auto";
      if (!state.deviceCfg.rate) state.deviceCfg.rate = 1000000;
      addTextField("output", "Serial Device Path", "auto or /dev/ttyACM0");
      addTextField("rate", "Baud Rate (bps)", "1000000", true);
      if (drvType === "adalight") addBoolField("awa_mode", "HyperHDR AWA Checksum Protocol", false);
    } else if (drvType !== "file" && Array.isArray(desc?.fields)) {
      desc.fields
        .filter((f) => f.key !== "colorOrder" && f.key !== "refreshTime")
        .slice(0, 8)
        .forEach((f) => {
          if (f.type === "boolean") addBoolField(f.key, f.title, Boolean(f.default));
          else addTextField(f.key, f.title, String(f.default ?? ""), f.type === "integer");
        });
    }
  }

  async function loadHardwareTab() {
    const hw = await rpc("get_led_hardware_state");
    state.running = Boolean(hw.running);
    state.drivers = Array.isArray(hw.drivers) ? hw.drivers : [];
    state.deviceCfg = hw.device && typeof hw.device === "object" ? hw.device : state.deviceCfg;
    state.layout = { ...state.layout, ...(hw.layout_params || {}) };

    const sel = $("hw-driver-type");
    sel.innerHTML = "";
    state.drivers.forEach((d) => {
      const opt = document.createElement("option");
      opt.value = d.type;
      opt.textContent = d.label;
      sel.appendChild(opt);
    });
    if (state.deviceCfg.type && ![...sel.options].some((o) => o.value === state.deviceCfg.type)) {
      const opt = document.createElement("option");
      opt.value = state.deviceCfg.type;
      opt.textContent = state.deviceCfg.type;
      sel.appendChild(opt);
    }
    sel.value = state.deviceCfg.type || "wled";
    $("hw-color-order").value = String(state.deviceCfg.colorOrder || "rgb").toLowerCase();

    const syncSlider = (id, labelId, val, suffix = "") => {
      $(id).value = val;
      $(labelId).textContent = `${val}${suffix}`;
    };
    syncSlider("lay-top", "val-lay-top", state.layout.top);
    syncSlider("lay-bottom", "val-lay-bottom", state.layout.bottom);
    syncSlider("lay-left", "val-lay-left", state.layout.left);
    syncSlider("lay-right", "val-lay-right", state.layout.right);
    syncSlider("lay-gap", "val-lay-gap", state.layout.gap_count);
    syncSlider("lay-offset", "val-lay-offset", state.layout.start_offset);
    syncSlider("lay-hdepth", "val-lay-hdepth", Math.round(state.layout.h_depth_pct), "%");
    syncSlider("lay-vdepth", "val-lay-vdepth", Math.round(state.layout.v_depth_pct), "%");
    $("lay-start").value = state.layout.start_position || "bottom-left";
    $("lay-direction").value = state.layout.direction || "cw";
    $("lay-corners").checked = Boolean(state.layout.corner_leds);

    renderDriverFields();
    renderLedSvg();
  }

  /* -------- Profiles & Calibration Tab -------- */
  function populateEffectSelect(selectEl, selectedType, selectedName) {
    selectEl.innerHTML = "";
    const solidOpt = document.createElement("option");
    solidOpt.value = "__solid__";
    solidOpt.textContent = "Solid Color";
    selectEl.appendChild(solidOpt);
    state.effects.forEach((eff) => {
      const opt = document.createElement("option");
      opt.value = eff;
      opt.textContent = eff;
      selectEl.appendChild(opt);
    });
    selectEl.value = selectedType === "color" ? "__solid__" : selectedName;
    if (!selectEl.value) selectEl.value = solidOpt.value;
  }

  async function loadProfileListAndCurrent(appId = state.currentProfileId) {
    const [profiles, effects, fg] = await Promise.all([
      rpc("list_game_profiles"),
      rpc("get_available_effects"),
      rpc("get_startup_effect"),
    ]);
    state.effects = Array.isArray(effects) ? effects : [];
    state.startupEffect = fg || {};

    const sel = $("prof-select");
    sel.innerHTML = "";
    const hasDefault = profiles.some((p) => p.app_id === "default");
    const allProfs = hasDefault ? profiles : [{ app_id: "default", name: "Global profile" }, ...profiles];
    allProfs.forEach((p) => {
      const opt = document.createElement("option");
      opt.value = p.app_id;
      opt.textContent = p.app_id === "default" ? "Global profile" : `${p.name} (${p.app_id})`;
      sel.appendChild(opt);
    });
    state.currentProfileId = allProfs.some((p) => p.app_id === appId) ? appId : "default";
    sel.value = state.currentProfileId;

    const prof = await rpc("get_game_profile", state.currentProfileId);
    state.currentProfile = prof;
    $("btn-delete-prof").classList.toggle("hidden", state.currentProfileId === "default");

    const ch0 = (prof.color?.channelAdjustment && prof.color.channelAdjustment[0]) || {};
    $("prof-enabled").checked = prof.enabled !== false;
    $("prof-mapping").value = prof.color?.imageToLedMappingType || "advanced";
    $("prof-temp").value = ch0.temperatureSetting || "warm";
    $("prof-sparse").checked = Boolean(prof.color?.sparse_processing);
    $("prof-ice").checked = !Boolean(ch0.classic_config);
    $("prof-bl-color").checked = Boolean(ch0.backlightColored);

    const setRange = (id, labelId, val, fmt) => {
      $(id).value = val;
      $(labelId).textContent = fmt(val);
    };
    setRange("prof-gamma", "val-prof-gamma", Number(ch0.gamma ?? 1.5), (v) => Number(v).toFixed(2));
    setRange("prof-lum", "val-prof-lum", Number(ch0.luminanceGain ?? 1.0), (v) => Number(v).toFixed(2));
    setRange("prof-sat", "val-prof-sat", Number(ch0.saturationGain ?? 1.0), (v) => Number(v).toFixed(2));
    setRange("prof-scale", "val-prof-scale", Number(ch0.scaleOutput ?? 1.0), (v) => Number(v).toFixed(2));
    setRange("prof-bl", "val-prof-bl", Math.round(Number(ch0.backlightThreshold ?? 0) * 100), (v) => `${v}%`);
    setRange("prof-pwr", "val-prof-pwr", Math.round(Number(ch0.powerLimit ?? 1.0) * 100), (v) => `${v}%`);

    const sm = prof.smoothing || {};
    $("sm-enable").checked = sm.enable !== false;
    $("sm-type").value = sm.type || "HybridRgbInterpolator";
    setRange("sm-time", "val-sm-time", Number(sm.time_ms ?? 150), (v) => `${v} ms`);
    setRange("sm-freq", "val-sm-freq", Number(sm.updateFrequency ?? 50), (v) => `${v} Hz`);

    const bb = prof.blackborderdetector || {};
    $("bb-enable").checked = bb.enable !== false;
    $("bb-mode").value = bb.mode || "default";
    setRange("bb-thresh", "val-bb-thresh", Number(bb.threshold ?? 5), (v) => `${v}%`);
    setRange("bb-blur", "val-bb-blur", Number(bb.blurRemoveCnt ?? 1), (v) => `${v} px`);

    const bg = prof.backgroundEffect || {};
    $("bg-enable").checked = Boolean(bg.enable);
    populateEffectSelect($("bg-effect"), bg.type, bg.effect || "Warm mood blobs");
    $("bg-color").value = rgbToHex(bg.color || [255, 138, 0]);

    $("fg-enable").checked = Boolean(fg.enable);
    populateEffectSelect($("fg-effect"), fg.type, fg.effect || "Rainbow swirl fast");
    $("fg-color").value = rgbToHex(fg.color || [0, 0, 255]);
    $("fg-duration").value = Number(fg.duration_ms ?? 3000);
  }

  /* -------- Plugin Settings Tab -------- */
  async function loadSettingsTab() {
    const [cfg, hwInfo, monitors] = await Promise.all([
      rpc("get_config"),
      rpc("get_hardware_info").catch(() => ({ has_internal_panel: true })),
      rpc("get_kms_monitors").catch(() => []),
    ]);
    state.pluginConfig = cfg;
    state.hasInternalPanel = hwInfo?.has_internal_panel !== false;
    $("wrap-cfg-undocked").classList.toggle("hidden", !state.hasInternalPanel);

    const monSel = $("cfg-monitor");
    monSel.innerHTML = "";
    const baseOpts = [
      { v: "auto", l: "Auto (Prefer External)" },
      { v: "external", l: "External Display" },
    ];
    if (state.hasInternalPanel) baseOpts.push({ v: "internal", l: "Internal Display" });
    baseOpts.forEach((o) => {
      const opt = document.createElement("option");
      opt.value = o.v;
      opt.textContent = o.l;
      monSel.appendChild(opt);
    });
    (Array.isArray(monitors) ? monitors : []).forEach((m) => {
      if (![...monSel.options].some((o) => o.value === m)) {
        const opt = document.createElement("option");
        opt.value = m;
        opt.textContent = m;
        monSel.appendChild(opt);
      }
    });
    monSel.value = cfg.kms_monitor || "auto";

    $("cfg-fps").value = cfg.fps ?? 30;
    $("cfg-width").value = cfg.width ?? 128;
    $("cfg-height").value = cfg.height ?? 72;
    $("cfg-autostart-hdr").checked = Boolean(cfg.autostart_hyperhdr);
    $("cfg-autostart-bridge").checked = Boolean(cfg.autostart_bridge);
    $("cfg-undocked").checked = Boolean(cfg.disable_when_undocked);
    $("cfg-overlay").checked = cfg.exclude_steam_overlay !== false;
    $("cfg-desktop-cap").checked = cfg.desktop_mode_capture !== false;
    $("cfg-auto-hdr").checked = cfg.auto_hdr !== false;
    $("cfg-tray").checked = cfg.desktop_tray_icon !== false;
    $("cfg-debug").checked = Boolean(cfg.debug_logging);
  }

  /* -------- Live Status & SSE -------- */
  function applyStatusSnapshot(snap) {
    if (!snap) return;
    state.running = Boolean(snap.running);
    const br = snap.bridge || {};
    state.bridgeRunning = Boolean(br.running);
    state.bridgePaused = Boolean(br.paused);

    $("hdr-dot").className = "status-dot " + (state.running ? "on" : "off");
    $("btn-toggle-hyperhdr").textContent = state.running ? "Stop HyperHDR" : "Start HyperHDR";
    $("btn-toggle-capture").textContent = state.bridgeRunning ? "Pause Capture" : "Start Capture";

    const sig = br.source && br.source !== "none" ? (br.hdr ? "HDR" : "SDR") : "Idle";
    const src = br.source && br.source !== "none" ? `${br.source}${br.monitor ? " (" + br.monitor + ")" : ""}` : "No active stream";
    $("telemetry-line").textContent = `HyperHDR: ${state.running ? "Running" : "Stopped"} · Capture: ${state.bridgeRunning ? "Active" : state.bridgePaused ? "Paused" : "Stopped"} · Signal: ${sig} · Source: ${src}`;
  }

  function startEventsStream() {
    const es = new EventSource("/api/events");
    es.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.event === "hyperled_status_changed") applyStatusSnapshot(msg.payload);
      } catch (_) {}
    };
  }

  function switchTab(tabKey) {
    const valid = ["led-hardware", "profile", "settings"].includes(tabKey) ? tabKey : "led-hardware";
    document.querySelectorAll(".tab-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === valid));
    document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("hidden", p.id !== `tab-${valid}`));
    history.replaceState(null, "", `#${valid}`);
  }

  /* -------- Event Listeners -------- */
  function bindEvents() {
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });
    window.addEventListener("hashchange", () => {
      const nextHash = (location.hash || "").replace("#", "").trim();
      if (nextHash) switchTab(nextHash);
    });

    $("btn-toggle-hyperhdr").addEventListener("click", async () => {
      try {
        await rpc(state.running ? "stop_hyperhdr" : "start_hyperhdr");
        await loadHardwareTab();
      } catch (e) {
        showBanner(e.message, "error");
      }
    });

    $("btn-toggle-capture").addEventListener("click", async () => {
      try {
        await rpc("toggle_pipe");
      } catch (e) {
        showBanner(e.message, "error");
      }
    });

    $("hw-driver-type").addEventListener("change", (e) => {
      const nextType = e.target.value;
      const desc = state.drivers.find((d) => d.type === nextType);
      state.deviceCfg = {
        ...(desc?.defaults || {}),
        type: nextType,
        colorOrder: state.deviceCfg.colorOrder || desc?.defaults?.colorOrder || "rgb",
      };
      $("hw-discovered-wrap").classList.add("hidden");
      renderDriverFields();
    });

    $("hw-color-order").addEventListener("change", (e) => {
      state.deviceCfg.colorOrder = e.target.value;
    });

    $("btn-hw-discover").addEventListener("click", async () => {
      try {
        const list = await rpc("discover_led_devices", state.deviceCfg.type);
        const sel = $("hw-discovered-select");
        sel.innerHTML = "";
        if (Array.isArray(list) && list.length > 0) {
          list.forEach((d) => {
            const opt = document.createElement("option");
            opt.value = d.value;
            opt.textContent = d.label;
            sel.appendChild(opt);
          });
          $("hw-discovered-wrap").classList.remove("hidden");
          const desc = state.drivers.find((d) => d.type === state.deviceCfg.type);
          const key = desc?.category === "serial" ? "output" : "host";
          state.deviceCfg[key] = list[0].value;
          renderDriverFields();
          showBanner(`Discovered ${list.length} ${state.deviceCfg.type.toUpperCase()} device(s)`, "ok");
        } else {
          showBanner(`No ${state.deviceCfg.type.toUpperCase()} devices found automatically—enter address manually.`);
        }
      } catch (e) {
        showBanner(e.message, "error");
      }
    });

    $("hw-discovered-select").addEventListener("change", (e) => {
      const desc = state.drivers.find((d) => d.type === state.deviceCfg.type);
      const key = desc?.category === "serial" ? "output" : "host";
      state.deviceCfg[key] = e.target.value;
      renderDriverFields();
    });

    $("btn-hw-identify").addEventListener("click", async () => {
      const btn = $("btn-hw-identify");
      const origLabel = btn.textContent;
      btn.disabled = true;
      btn.textContent = "Blinking...";
      try {
        const leds = computePreviewLeds(state.layout);
        const res = await rpc("identify_led_device", state.deviceCfg.type, {
          ...state.deviceCfg,
          currentLedCount: leds.length,
          hardwareLedCount: Math.max(1, leds.length),
        });
        showBanner(res.message || "Sent blink signal", res.ok ? "ok" : "error");
      } catch (e) {
        showBanner(e.message, "error");
      } finally {
        btn.textContent = origLabel;
        renderDriverFields();
      }
    });

    $("btn-rgb-wizard").addEventListener("click", async () => {
      try {
        await rpc("run_rgb_wizard_stage", "red");
        state.wizardStep = "red";
        state.wizardRedSeen = "";
        $("rgb-wizard-prompt").textContent = "Step 1 of 2: Sending test signal #1 — what color are your physical LEDs right now?";
        document.querySelectorAll(".rgb-pick-btn").forEach((b) => b.classList.remove("hidden"));
        $("rgb-wizard-box").classList.remove("hidden");
      } catch (e) {
        showBanner(e.message, "error");
      }
    });

    document.querySelectorAll(".rgb-pick-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const seen = btn.dataset.seen;
        try {
          if (state.wizardStep === "red") {
            state.wizardRedSeen = seen;
            await rpc("run_rgb_wizard_stage", "green");
            state.wizardStep = "green";
            $("rgb-wizard-prompt").textContent = "Step 2 of 2: Sending test signal #2 — what color are your physical LEDs now?";
            document.querySelectorAll(".rgb-pick-btn").forEach((b) => b.classList.toggle("hidden", b.dataset.seen === seen));
          } else if (state.wizardStep === "green") {
            const res = await rpc("complete_rgb_wizard", state.wizardRedSeen, seen, state.deviceCfg.colorOrder || "rgb");
            state.deviceCfg.colorOrder = res.color_order;
            $("hw-color-order").value = res.color_order;
            $("rgb-wizard-box").classList.add("hidden");
            state.wizardStep = "idle";
            showBanner(`Detected RGB byte order: ${res.color_order.toUpperCase()} — click Save LED Hardware & Layout to persist`, "ok");
          }
        } catch (e) {
          showBanner(e.message, "error");
        }
      });
    });

    $("btn-rgb-cancel").addEventListener("click", async () => {
      state.wizardStep = "idle";
      $("rgb-wizard-box").classList.add("hidden");
      await rpc("stop_led_wizard_test").catch(() => {});
    });

    const bindLayoutRange = (id, labelId, key, suffix = "") => {
      $(id).addEventListener("input", (e) => {
        const val = Number(e.target.value);
        state.layout[key] = val;
        $(labelId).textContent = `${val}${suffix}`;
        renderLedSvg();
      });
    };
    bindLayoutRange("lay-top", "val-lay-top", "top");
    bindLayoutRange("lay-bottom", "val-lay-bottom", "bottom");
    bindLayoutRange("lay-left", "val-lay-left", "left");
    bindLayoutRange("lay-right", "val-lay-right", "right");
    bindLayoutRange("lay-gap", "val-lay-gap", "gap_count");
    bindLayoutRange("lay-offset", "val-lay-offset", "start_offset");
    bindLayoutRange("lay-hdepth", "val-lay-hdepth", "h_depth_pct", "%");
    bindLayoutRange("lay-vdepth", "val-lay-vdepth", "v_depth_pct", "%");

    $("lay-start").addEventListener("change", (e) => { state.layout.start_position = e.target.value; renderLedSvg(); });
    $("lay-direction").addEventListener("change", (e) => { state.layout.direction = e.target.value; renderLedSvg(); });
    $("lay-corners").addEventListener("change", (e) => { state.layout.corner_leds = e.target.checked; renderLedSvg(); });

    $("btn-test-direction").addEventListener("click", async () => {
      if (state.testTimer) { clearTimeout(state.testTimer); state.testTimer = null; }
      state.blinkingLedIndex = null;
      renderLedSvg();
      if (state.testingDirection) {
        state.testingDirection = false;
        $("btn-test-direction").textContent = "Highlight Physical LED #1 & Direction";
        await rpc("stop_led_wizard_test").catch(() => {});
        return;
      }
      state.testingDirection = true;
      $("btn-test-direction").textContent = "Stop LED #1 Test";
      try {
        const leds = computePreviewLeds(state.layout);
        const res = await rpc("test_led_layout_direction", leds.length, state.layout);
        const durMs = Math.max(2000, Number(res?.duration_ms) || 8500);
        showBanner("Highlighting physical LED #1 and chasing along the wiring direction (#1 → #2 → ...) — watch your strip", "ok");
        state.testTimer = setTimeout(() => {
          state.testingDirection = false;
          $("btn-test-direction").textContent = "Highlight Physical LED #1 & Direction";
        }, durMs);
      } catch (e) {
        state.testingDirection = false;
        $("btn-test-direction").textContent = "Highlight Physical LED #1 & Direction";
        showBanner(e.message, "error");
      }
    });

    $("led-svg").addEventListener("click", (ev) => {
      const target = ev.target && ev.target.closest ? ev.target.closest("[data-led-idx]") : null;
      if (!target) return;
      const idx = Number.parseInt(target.getAttribute("data-led-idx"), 10);
      if (!Number.isFinite(idx) || idx < 0) return;
      state.ledCursor = idx;
      void blinkLed(idx);
    });

    bindLedPickerInput();

    async function blinkLed(idx) {
      if (state.testTimer) { clearTimeout(state.testTimer); state.testTimer = null; }
      state.testingDirection = false;
      $("btn-test-direction").textContent = "Highlight Physical LED #1 & Direction";
      state.blinkingLedIndex = idx;
      renderLedSvg();
      try {
        const leds = computePreviewLeds(state.layout);
        const res = await rpc("blink_physical_led", idx, leds.length, state.layout);
        const durMs = Math.max(1500, Number(res?.duration_ms) || 4500);
        showBanner(`Blinking only physical LED #${idx + 1} (Red → Green → Blue)`, "ok");
        state.testTimer = setTimeout(() => {
          state.blinkingLedIndex = null;
          renderLedSvg();
        }, durMs);
      } catch (e) {
        state.blinkingLedIndex = null;
        renderLedSvg();
        showBanner(e.message, "error");
      }
    }

    /* ---- Controller (Gamepad API) + keyboard navigation for the LED diagram ---- */
    function findSpatialNeighbor(leds, fromIdx, dir) {
      const from = leds[fromIdx];
      if (!from) return null;
      const cx = (r) => (r.hmin + r.hmax) * 0.5 * 16;
      const cy = (r) => (r.vmin + r.vmax) * 0.5 * 9;
      const fx = cx(from), fy = cy(from);
      let best = null, bestScore = Infinity;
      leds.forEach((led, idx) => {
        if (idx === fromIdx) return;
        const dx = cx(led) - fx, dy = cy(led) - fy;
        let primary, perp;
        if (dir === "left") { primary = -dx; perp = Math.abs(dy); }
        else if (dir === "right") { primary = dx; perp = Math.abs(dy); }
        else if (dir === "up") { primary = -dy; perp = Math.abs(dx); }
        else { primary = dy; perp = Math.abs(dx); }
        if (primary <= 1e-4) return;
        const score = primary + perp * 2.5;
        if (score < bestScore) { bestScore = score; best = idx; }
      });
      return best;
    }

    function pickerActivate() {
      const leds = computePreviewLeds(state.layout);
      if (leds.length === 0) return;
      if (!state.ledPicking) {
        state.ledPicking = true;
        renderLedSvg();
        return;
      }
      void blinkLed(state.ledCursor);
    }

    function pickerCancel() {
      if (!state.ledPicking) return false;
      state.ledPicking = false;
      renderLedSvg();
      return true;
    }

    function pickerMove(dir) {
      if (!state.ledPicking) return false;
      const leds = computePreviewLeds(state.layout);
      const next = findSpatialNeighbor(leds, state.ledCursor, dir);
      if (next === null) return true; // stay put at the edge, keep input captured
      state.ledCursor = next;
      renderLedSvg();
      return true;
    }

    function pickerStep(delta) {
      if (!state.ledPicking) return;
      const n = computePreviewLeds(state.layout).length;
      if (n === 0) return;
      state.ledCursor = (state.ledCursor + delta + n) % n;
      renderLedSvg();
    }

    function bindLedPickerInput() {
      const svg = $("led-svg");
      svg.addEventListener("focus", () => {
        state.ledSvgFocused = true;
        updateLedHint();
        startGamepadPolling();
      });
      svg.addEventListener("blur", () => {
        state.ledSvgFocused = false;
        if (state.ledPicking) {
          state.ledPicking = false;
          renderLedSvg();
        } else {
          updateLedHint();
        }
      });
      svg.addEventListener("keydown", (e) => {
        const dirs = { ArrowUp: "up", ArrowDown: "down", ArrowLeft: "left", ArrowRight: "right" };
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          pickerActivate();
        } else if (dirs[e.key]) {
          if (pickerMove(dirs[e.key])) e.preventDefault();
        } else if (e.key === "Escape") {
          if (pickerCancel()) { e.preventDefault(); e.stopPropagation(); }
        } else if (e.key === "PageUp" || e.key === "PageDown" || e.key === "[" || e.key === "]") {
          if (state.ledPicking) { e.preventDefault(); pickerStep(e.key === "PageUp" || e.key === "[" ? -1 : 1); }
        }
      });
      window.addEventListener("gamepadconnected", () => {
        if (state.ledSvgFocused) startGamepadPolling();
      });
    }

    // Standard Gamepad mapping: 0=A 1=B 4=LB 5=RB 12=up 13=down 14=left 15=right.
    const GP_ACTIONS = { 0: "a", 1: "b", 4: "lb", 5: "rb", 12: "up", 13: "down", 14: "left", 15: "right" };
    const gpHeld = {};
    let gpPolling = false;

    function readGamepadActions() {
      const active = new Set();
      const pads = navigator.getGamepads ? navigator.getGamepads() : [];
      for (const pad of pads) {
        if (!pad) continue;
        for (const [btn, action] of Object.entries(GP_ACTIONS)) {
          if (pad.buttons[btn] && pad.buttons[btn].pressed) active.add(action);
        }
        const ax = pad.axes[0] || 0, ay = pad.axes[1] || 0;
        if (ax < -0.6) active.add("left");
        if (ax > 0.6) active.add("right");
        if (ay < -0.6) active.add("up");
        if (ay > 0.6) active.add("down");
      }
      return active;
    }

    function startGamepadPolling() {
      if (gpPolling || !navigator.getGamepads) return;
      gpPolling = true;
      const tick = (now) => {
        if (!state.ledSvgFocused) {
          gpPolling = false;
          for (const k of Object.keys(gpHeld)) delete gpHeld[k];
          return;
        }
        const active = readGamepadActions();
        for (const action of new Set(Object.values(GP_ACTIONS))) {
          if (!active.has(action)) { delete gpHeld[action]; continue; }
          const held = gpHeld[action];
          const isDir = action === "up" || action === "down" || action === "left" || action === "right";
          let fire = false;
          if (!held) { gpHeld[action] = { next: now + 380 }; fire = true; }
          else if (isDir && now >= held.next) { held.next = now + 110; fire = true; }
          if (!fire) continue;
          if (action === "a") pickerActivate();
          else if (action === "b") pickerCancel();
          else if (action === "lb") pickerStep(-1);
          else if (action === "rb") pickerStep(1);
          else if (state.ledPicking) pickerMove(action);
          else if (action === "up" || action === "down") {
            // Not picking: let the controller move focus off the diagram.
            const focusables = Array.from(document.querySelectorAll("button, input, select, textarea, [tabindex]:not([tabindex='-1'])"))
              .filter((el) => !el.disabled && el.offsetParent !== null);
            const i = focusables.indexOf($("led-svg"));
            const target = focusables[i + (action === "up" ? -1 : 1)];
            if (target) target.focus();
          }
        }
        requestAnimationFrame(tick);
      };
      requestAnimationFrame(tick);
    }

    $("btn-live-colors").addEventListener("click", () => {
      state.liveColorsEnabled = !state.liveColorsEnabled;
      $("btn-live-colors").textContent = state.liveColorsEnabled ? "Pause Live LED Colors" : "Show Live LED Colors";
      if (state.liveTimer) { clearInterval(state.liveTimer); state.liveTimer = null; }
      if (!state.liveColorsEnabled) {
        state.liveColors = null;
        renderLedSvg();
        return;
      }
      state.liveTimer = setInterval(async () => {
        try {
          const res = await rpc("sample_live_led_colors");
          if (Array.isArray(res?.colors) && res.colors.length > 0) {
            state.liveColors = res.colors;
            renderLedSvg();
          }
        } catch (_) {}
      }, 300);
    });

    $("btn-save-hardware").addEventListener("click", async () => {
      try {
        const leds = computePreviewLeds(state.layout);
        const res = await rpc("save_led_hardware_config", { ...state.deviceCfg, currentLedCount: leds.length, hardwareLedCount: Math.max(1, leds.length) }, state.layout);
        showBanner(res.message || "Saved LED hardware & layout", res.ok ? "ok" : "error");
      } catch (e) {
        showBanner(e.message, "error");
      }
    });

    /* Profile tab bindings */
    const bindProfLabel = (id, labelId, fmt) => {
      $(id).addEventListener("input", (e) => { $(labelId).textContent = fmt(e.target.value); });
    };
    bindProfLabel("prof-gamma", "val-prof-gamma", (v) => Number(v).toFixed(2));
    bindProfLabel("prof-lum", "val-prof-lum", (v) => Number(v).toFixed(2));
    bindProfLabel("prof-sat", "val-prof-sat", (v) => Number(v).toFixed(2));
    bindProfLabel("prof-scale", "val-prof-scale", (v) => Number(v).toFixed(2));
    bindProfLabel("prof-bl", "val-prof-bl", (v) => `${v}%`);
    bindProfLabel("prof-pwr", "val-prof-pwr", (v) => `${v}%`);
    bindProfLabel("sm-time", "val-sm-time", (v) => `${v} ms`);
    bindProfLabel("sm-freq", "val-sm-freq", (v) => `${v} Hz`);
    bindProfLabel("bb-thresh", "val-bb-thresh", (v) => `${v}%`);
    bindProfLabel("bb-blur", "val-bb-blur", (v) => `${v} px`);

    $("prof-select").addEventListener("change", (e) => loadProfileListAndCurrent(e.target.value));

    $("btn-create-prof").addEventListener("click", async () => {
      const appId = $("new-prof-id").value.trim();
      const name = $("new-prof-name").value.trim() || `App ${appId}`;
      if (!/^[a-zA-Z0-9_-]{1,64}$/.test(appId)) {
        showBanner("Enter a valid numeric Steam App ID (e.g. 1091500)", "error");
        return;
      }
      try {
        const base = state.currentProfile || (await rpc("get_game_profile", "default"));
        await rpc("save_game_profile", appId, name, base.color, base.blackborderdetector, null, true, base.smoothing, base.backgroundEffect, false);
        $("new-prof-id").value = "";
        $("new-prof-name").value = "";
        await loadProfileListAndCurrent(appId);
        showBanner(`Created custom profile for ${name}`, "ok");
      } catch (e) {
        showBanner(e.message, "error");
      }
    });

    $("btn-delete-prof").addEventListener("click", async () => {
      if (state.currentProfileId === "default") return;
      try {
        await rpc("delete_game_profile", state.currentProfileId);
        await loadProfileListAndCurrent("default");
        showBanner("Deleted custom game profile", "ok");
      } catch (e) {
        showBanner(e.message, "error");
      }
    });

    $("btn-save-profile").addEventListener("click", async () => {
      try {
        const base = state.currentProfile || {};
        const prevCh0 = (base.color?.channelAdjustment && base.color.channelAdjustment[0]) || {};
        const color = {
          ...(base.color || {}),
          imageToLedMappingType: $("prof-mapping").value,
          sparse_processing: $("prof-sparse").checked,
          channelAdjustment: [
            {
              ...prevCh0,
              classic_config: !$("prof-ice").checked,
              temperatureSetting: $("prof-temp").value,
              gamma: Number($("prof-gamma").value),
              luminanceGain: Number($("prof-lum").value),
              saturationGain: Number($("prof-sat").value),
              scaleOutput: Number($("prof-scale").value),
              backlightThreshold: Number($("prof-bl").value) / 100,
              backlightColored: $("prof-bl-color").checked,
              powerLimit: Number($("prof-pwr").value) / 100,
            },
          ],
        };
        const smoothing = {
          ...(base.smoothing || {}),
          enable: $("sm-enable").checked,
          type: $("sm-type").value,
          time_ms: Number($("sm-time").value),
          updateFrequency: Number($("sm-freq").value),
        };
        const blackborder = {
          ...(base.blackborderdetector || {}),
          enable: $("bb-enable").checked,
          mode: $("bb-mode").value,
          threshold: Number($("bb-thresh").value),
          blurRemoveCnt: Number($("bb-blur").value),
        };
        const bgSel = $("bg-effect").value;
        const backgroundEffect = {
          enable: $("bg-enable").checked,
          type: bgSel === "__solid__" ? "color" : "effect",
          effect: bgSel === "__solid__" ? "Warm mood blobs" : bgSel,
          color: hexToRgb($("bg-color").value),
        };
        const fgSel = $("fg-effect").value;
        const foregroundEffect = {
          enable: $("fg-enable").checked,
          type: fgSel === "__solid__" ? "color" : "effect",
          effect: fgSel === "__solid__" ? "Rainbow swirl fast" : fgSel,
          color: hexToRgb($("fg-color").value),
          duration_ms: Number($("fg-duration").value) || 3000,
        };

        await rpc(
          "save_game_profile",
          state.currentProfileId,
          base.name || (state.currentProfileId === "default" ? "Global profile" : `App ${state.currentProfileId}`),
          color,
          blackborder,
          state.currentProfileId === "default" ? foregroundEffect : null,
          $("prof-enabled").checked,
          smoothing,
          backgroundEffect,
          Boolean(base.hdr)
        );
        await rpc("save_startup_effect", foregroundEffect, state.startupEffect);
        state.startupEffect = foregroundEffect;
        const msg = await rpc("apply_game_profile", state.currentProfileId);
        showBanner(msg || "Saved and applied profile", "ok");
      } catch (e) {
        showBanner(e.message, "error");
      }
    });

    /* Settings tab save */
    $("btn-save-settings").addEventListener("click", async () => {
      try {
        const nextCfg = {
          ...(state.pluginConfig || {}),
          fps: Number($("cfg-fps").value) || 30,
          width: Number($("cfg-width").value) || 128,
          height: Number($("cfg-height").value) || 72,
          kms_monitor: $("cfg-monitor").value,
          autostart_hyperhdr: $("cfg-autostart-hdr").checked,
          autostart_bridge: $("cfg-autostart-bridge").checked,
          disable_when_undocked: $("cfg-undocked").checked,
          exclude_steam_overlay: $("cfg-overlay").checked,
          desktop_mode_capture: $("cfg-desktop-cap").checked,
          auto_hdr: $("cfg-auto-hdr").checked,
          desktop_tray_icon: $("cfg-tray").checked,
          debug_logging: $("cfg-debug").checked,
        };
        await rpc("set_config", nextCfg);
        state.pluginConfig = nextCfg;
        showBanner("Saved HyperLED plugin settings", "ok");
      } catch (e) {
        showBanner(e.message, "error");
      }
    });
  }

  async function bootAuthenticatedApp(version) {
    $("auth-gate").classList.add("hidden");
    $("app-shell").classList.remove("hidden");
    if (version) $("app-version").textContent = `v${version}`;
    const initialHash = (location.hash || "").replace("#", "");
    switchTab(initialHash || "led-hardware");
    const activeProfileId = await rpc("get_active_profile_id").catch(() => "default");
    await Promise.all([loadHardwareTab(), loadProfileListAndCurrent(activeProfileId || "default"), loadSettingsTab()]);
    startEventsStream();
  }

  async function init() {
    bindEvents();
    const res = await fetch("/api/auth/status").then((r) => r.json()).catch(() => ({ authenticated: false }));
    if (res.authenticated) {
      await bootAuthenticatedApp(res.version);
      return;
    }
    $("auth-gate").classList.remove("hidden");
    if (res.pin_hint_path) {
      $("pin-hint").textContent = `Local fallback PIN file: ${res.pin_hint_path}`;
    } else {
      $("pin-hint").classList.add("hidden");
    }

    $("pin-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      $("auth-error").classList.add("hidden");
      const pin = $("pin-input").value.trim();
      const resp = await fetch("/api/auth/pin", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ pin }),
      });
      if (resp.ok) {
        await bootAuthenticatedApp(res.version);
      } else {
        $("auth-error").textContent = "Invalid or expired PIN. Check the local PIN file or click the HyperLED tray icon.";
        $("auth-error").classList.remove("hidden");
      }
    });
  }

  window.addEventListener("DOMContentLoaded", () => { void init(); });
})();
