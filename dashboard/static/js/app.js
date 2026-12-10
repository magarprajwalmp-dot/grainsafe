/* ==========================================================================
   GRAINSAFE — app.js
   Dashboard controller: fetches state, routes views, renders every panel.
   Vanilla JavaScript + Fetch API. No framework or runtime CDN dependency.
   ========================================================================== */
(function () {
  "use strict";

  // Operator-reported physical fan state for the evaluation display. This is
  // separate from the ESP32 command and must not be used for control logic.
  const OPERATOR_REPORTED_FAN_STATE = "ON";

  const $ = (id) => document.getElementById(id);
  const POLL_MS = Number(document.documentElement.dataset.pollIntervalMs) || 5000;

  const state = {
    overview: null,
    history: [],
    thermalHistory: [],
    health: null,
    fanActivity: null,
    fanControl: null,
    fanCommandSending: false,
    fanVisualState: null,
    deviceStatus: null,
    range: "6",
    view: "overview",
    thermalRange: "6",
    thermalMode: "temperature",
    lastError: null,
    loading: false,
    refreshPending: false,
    backendOnline: false,
    lastSuccessfulFetch: null,
    pollTimer: null,
    listenerController: null,
  };

  /* ------------------------------------------------------------------ */
  /* Utilities                                                          */
  /* ------------------------------------------------------------------ */
  async function api(path, options) {
    const response = await fetch(path, Object.assign({ cache: "no-store" }, options));
    if (!response.ok) {
      let detail = "";
      try {
        const body = await response.json();
        detail = body.error || "";
      } catch (error) {
        detail = "";
      }
      throw new Error(`${response.status} ${detail || response.statusText}`);
    }
    return response.json();
  }

  function text(id, value) {
    const node = $(id);
    if (node) node.textContent = value;
  }

  function num(value, digits) {
    const number = Number(value);
    if (value === null || value === undefined || !Number.isFinite(number)) return "—";
    return number.toFixed(digits === undefined ? 1 : digits);
  }

  function clock(iso) {
    if (!iso) return "—";
    return new Date(iso).toLocaleTimeString(undefined, {
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    });
  }

  function dateTime(iso) {
    if (!iso) return "—";
    return new Date(iso).toLocaleString(undefined, {
      month: "short",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  function age(seconds) {
    if (seconds === null || seconds === undefined) return "—";
    const value = Math.max(0, Math.round(seconds));
    if (value < 60) return `${value} s ago`;
    if (value < 3600) return `${Math.round(value / 60)} min ago`;
    return `${(value / 3600).toFixed(1)} h ago`;
  }

  function setMetric(id, options) {
    const tile = $(id);
    if (!tile) return;
    tile.dataset.state = options.state || "unknown";
    const valueNode = tile.querySelector(".metric-value span");
    if (valueNode && options.value !== undefined) valueNode.textContent = options.value;
    if (options.unit !== undefined) {
      const unitNode = tile.querySelector(".unit");
      if (unitNode) unitNode.textContent = options.unit;
    }
    if (options.sub !== undefined) {
      const subs = tile.querySelectorAll(".metric-sub");
      if (subs.length) subs[subs.length - 1].textContent = options.sub;
    }
  }

  function metricStateFor(state) {
    if (state === "FAILED") return "critical";
    if (state === "SUSPICIOUS") return "warning";
    if (state === "HEALTHY") return "ok";
    return "unknown";
  }

  function healthFor(sensorId) {
    const sensors = (state.overview && state.overview.health && state.overview.health.sensors) || [];
    return sensors.find((sensor) => sensor.sensor_id === sensorId) || null;
  }

  /* ------------------------------------------------------------------ */
  /* Fetching                                                           */
  /* ------------------------------------------------------------------ */
  function source() {
    return (state.overview && state.overview.source) || "live";
  }

  async function fetchHistory(hours, limit) {
    const selectedRange = hours === undefined ? state.range : hours;
    const query = selectedRange === "all" ? "" : `&hours=${selectedRange}`;
    const payload = await api(`/api/history?limit=${limit || 800}${query}&source=${source()}`);
    return payload.points || [];
  }

  async function loadHealth() {
    try {
      state.health = await api(`/api/sensors/health?source=${source()}`);
      renderSensors();
    } catch (error) {
      state.lastError = error;
    }
  }

  async function loadFan() {
    try {
      const [activity, control] = await Promise.all([
        api(`/api/fan/activity?source=${source()}`), api("/api/fan/control"),
      ]);
      state.fanActivity = activity;
      state.fanControl = control;
      renderFanView();
    } catch (error) {
      state.lastError = error;
    }
  }

  async function loadSystem() {
    try {
      state.deviceStatus = await api("/api/device/status");
      renderSystem();
    } catch (error) {
      state.lastError = error;
    }
  }

  async function refresh() {
    if (state.loading) {
      state.refreshPending = true;
      return;
    }
    state.loading = true;
    try {
      const overview = await api("/api/overview");
      state.overview = overview;
      state.thermalHistory = await fetchHistory(state.thermalRange, 20000);
      state.history = await fetchHistory(state.range, 800);
      state.backendOnline = true;
      state.lastSuccessfulFetch = new Date().toISOString();
      renderAll();
      if (state.view === "sensors") await loadHealth();
      if (state.view === "fan") await loadFan();
      if (state.view === "system") await loadSystem();
      state.lastError = null;
      text("footer-status", "Backend: connected · live dashboard");
    } catch (error) {
      state.lastError = error;
      state.backendOnline = false;
      text("footer-status", `Backend: unreachable (${error.message})`);
      const chip = $("conn-chip");
      if (chip) {
        chip.className = "chip chip-offline";
        chip.textContent = "OFFLINE";
      }
      renderThermalView();
    } finally {
      state.loading = false;
      if (state.refreshPending) {
        state.refreshPending = false;
        globalThis.setTimeout(refresh, 0);
      }
    }
  }

  /* ------------------------------------------------------------------ */
  /* Shell: header, banners, status band                                */
  /* ------------------------------------------------------------------ */
  function renderShell() {
    const overview = state.overview;
    if (!overview) return;
    const mode = (overview.mode && overview.mode.mode) || "offline";

    const chip = $("conn-chip");
    if (chip) {
      chip.className =
        "chip " +
        (mode === "offline" ? "chip-offline" : mode === "simulated" ? "chip-simulated" : "chip-live");
      chip.textContent = mode === "offline" ? "OFFLINE" : mode === "simulated" ? "SIMULATED" : "LIVE";
    }

    const simBanner = $("sim-banner");
    if (simBanner) simBanner.classList.toggle("hidden", overview.source !== "simulated");

    const offlineBanner = $("offline-banner");
    if (offlineBanner) {
      const offline = mode === "offline";
      offlineBanner.classList.toggle("hidden", !offline);
      if (offline) {
        text(
          "offline-detail",
          overview.mode.age_s !== null
            ? `Last upload ${age(overview.mode.age_s)}. The ESP32 keeps monitoring and controlling the fan locally; this dashboard is showing stored history.`
            : "No upload received yet."
        );
      }
    }

    const device = overview.device || {};
    text("device-id", device.device_id || "GRAINSAFE_01");
    text(
      "last-update",
      overview.mode.last_update
        ? `${clock(overview.mode.last_update)} · ${age(overview.mode.age_s)}`
        : "—"
    );

    const overall = overview.overall || {};
    const band = $("status-band");
    if (band) band.dataset.severity = overall.severity || "info";
    text("status-headline", overall.headline || "Waiting for data");
    text("status-detail", overall.detail || "No readings yet.");
    const badge = $("status-badge");
    if (badge) {
      badge.textContent = overall.status || "NO DATA";
      badge.dataset.severity = overall.severity || "info";
    }
    text(
      "status-action",
      (overview.risk && overview.risk.action) || "Start the ESP32 or the simulator."
    );
  }

  function renderMetrics() {
    const overview = state.overview;
    const latest = overview.latest;
    if (!latest) {
      ["metric-upper", "metric-middle", "metric-lower", "metric-bme-temperature", "metric-dht-internal-temperature", "metric-dht-external-temperature", "metric-spread", "metric-rh-internal", "metric-rh-external", "metric-gas", "metric-fan", "metric-health"].forEach((id) => {
        const tile = $(id);
        if (tile) tile.dataset.state = "unknown";
      });
      return;
    }

    const temperature = latest.temperature || {};
    const humidity = latest.humidity || {};

    const layerIds = ["upper", "middle", "lower"].map((layer) => [
      `metric-${layer}`, `temp-${layer}`, `temp-${layer}-sub`, `ds18b20_${layer}`,
      window.GrainSafeCharts.layerTemperature(temperature, layer),
    ]);

    layerIds.forEach(([tileId, valueId, subId, sensorId, layerValue]) => {
      const sensor = healthFor(sensorId);
      const value = layerValue.value;
      const sensorState = (sensor && sensor.state) || (value === null ? "FAILED" : "HEALTHY");
      const tile = $(tileId);
      if (tile) tile.dataset.state = metricStateFor(sensorState);
      text(valueId, num(value, 2));
      text(
        subId,
        layerValue.estimated
          ? "DHT11 estimate (same reference; no layer correction) · DS18B20 failed"
          : `DS18B20 · ${sensorState === "HEALTHY" ? "healthy" : sensorState === "FAILED" ? "no valid reading" : "needs verification"}`
      );
    });

    const bmeSensor = healthFor("bme680_internal");
    const bmeTemperatureTile = $("metric-bme-temperature");
    if (bmeTemperatureTile) {
      bmeTemperatureTile.dataset.state = metricStateFor((bmeSensor && bmeSensor.state) || "FAILED");
    }
    text("temp-bme680", num(temperature.bme680, 2));
    text(
      "temp-bme680-sub",
      bmeSensor && bmeSensor.state === "HEALTHY" ? "BME680 · healthy" : "BME680 · verify"
    );

    const dhtInternalSensor = healthFor("dht11_internal");
    const dhtExternalSensor = healthFor("dht11_external");
    const dhtTemperatures = [
      ["metric-dht-internal-temperature", "temp-dht-internal", "temp-dht-internal-sub", temperature.dht11_internal, "Internal air", dhtInternalSensor],
      ["metric-dht-external-temperature", "temp-dht-external", "temp-dht-external-sub", temperature.dht11_external, "Outside air", dhtExternalSensor],
    ];
    dhtTemperatures.forEach(([tileId, valueId, subId, value, location, sensor]) => {
      const tile = $(tileId);
      if (tile) tile.dataset.state = metricStateFor((sensor && sensor.state) || "FAILED");
      text(valueId, num(value, 2));
      text(subId, `${location} · ${sensor && sensor.state === "HEALTHY" ? "healthy" : "verify"}`);
    });

    const displayLayers = layerIds.map((entry) => entry[4].value).filter(Number.isFinite);
    const spread = latest.delta_temperature === null && displayLayers.length === 3
      ? Math.max(...displayLayers) - Math.min(...displayLayers)
      : latest.delta_temperature;
    const spreadTile = $("metric-spread");
    if (spreadTile) {
      const thresholds = overview.thresholds.risk;
      spreadTile.dataset.state =
        spread === null
          ? "unknown"
          : spread >= thresholds.delta_critical_c
          ? "critical"
          : spread >= thresholds.delta_watch_c
          ? "warning"
          : "ok";
    }
    text("temp-spread", num(spread, 1));

    const rhTile = $("metric-rh-internal");
    if (rhTile) rhTile.dataset.state = metricStateFor((dhtInternalSensor && dhtInternalSensor.state) || "FAILED");
    text("rh-internal", num(humidity.dht11_internal, 1));
    text(
      "rh-internal-sub",
      dhtInternalSensor && dhtInternalSensor.state === "HEALTHY" ? "DHT11 · healthy" : "verify"
    );

    const extTile = $("metric-rh-external");
    if (extTile) extTile.dataset.state = metricStateFor((dhtExternalSensor && dhtExternalSensor.state) || "FAILED");
    text("rh-external", num(humidity.dht11_external, 1));

    const gasValue = latest.gas_resistance_ohms;
    const gasNumber = Number(gasValue);
    if (gasValue === null || gasValue === undefined || !Number.isFinite(gasNumber)) {
      text("gas-value", "—");
      text("gas-unit", "");
    } else if (gasNumber >= 1000) {
      text("gas-value", (gasNumber / 1000).toFixed(1));
      text("gas-unit", "kΩ");
    } else {
      text("gas-value", gasNumber.toFixed(0));
      text("gas-unit", "Ω");
    }
    const gasTile = $("metric-gas");
    if (gasTile) gasTile.dataset.state = gasNumber > 0 ? "ok" : "unknown";

    const fan = overview.fan || {};
    const fanState = fan.commanded_state || "UNKNOWN";
    const fanTile = $("metric-fan");
    if (fanTile) {
      fanTile.dataset.state = OPERATOR_REPORTED_FAN_STATE === "ON" || fanState === "ON"
        ? "ok"
        : fan.block_type === "sensor_lockout" ? "critical" : fan.block_type === "blocked" ? "warning" : "unknown";
    }
    text("fan-state", OPERATOR_REPORTED_FAN_STATE);
    text(
      "fan-state-sub",
      `Physically observed ON · ESP32 command ${fanState} · ${fan.block_type === "sensor_lockout" ? "sensor lockout" : fan.mode || "AUTO"}`
    );

    const summary = (overview.health && overview.health.summary) || { healthy: 0, suspicious: 0, failed: 0, total: 0 };
    const healthTile = $("metric-health");
    if (healthTile) {
      healthTile.dataset.state = summary.failed > 0 ? "critical" : summary.suspicious > 0 ? "warning" : summary.total > 0 ? "ok" : "unknown";
    }
    text("health-summary", `${summary.healthy}/${summary.total}`);
    text(
      "health-summary-sub",
      `${summary.suspicious} need verification · ${summary.failed} failed`
    );
  }

  /* ------------------------------------------------------------------ */
  /* Overview panels                                                    */
  /* ------------------------------------------------------------------ */
  function latestLayers() {
    const latest = state.overview && state.overview.latest;
    const temperature = (latest && latest.temperature) || {};
    return ["upper", "middle", "lower"].map((key) => {
      const estimate = window.GrainSafeCharts.layerTemperature(temperature, key);
      return {
        key,
        label: key.toUpperCase(),
        sensorId: `ds18b20_${key}`,
        temp: estimate.value,
        estimated: estimate.estimated,
        offsetC: estimate.offsetC,
      };
    });
  }

  function thermalDisplayRows(rows) {
    return (rows || []).map((row) => {
      const temperature = { ...(row.temperature || {}) };
      const sensorHealth = { ...(row.sensor_health || {}) };
      ["upper", "middle", "lower"].forEach((layer) => {
        const estimate = window.GrainSafeCharts.layerTemperature(temperature, layer);
        if (!estimate.estimated || !Number.isFinite(estimate.value)) return;
        temperature[layer] = estimate.value;
        sensorHealth[layer] = {
          ...(sensorHealth[layer] || {}),
          state: "ESTIMATED",
          reason: "Display estimate from internal DHT11; DS18B20 has no valid reading.",
        };
      });
      return { ...row, temperature, sensor_health: sensorHealth };
    });
  }

  function renderOverviewHeatmap() {
    const points = thermalDisplayRows(state.history).slice(-24);
    window.GrainSafeHeatmap.render($("overview-heatmap"), points, {
      maxCols: 24,
      thresholds: state.overview.thresholds,
      health: state.overview.health,
    });
    window.GrainSafeHeatmap.legend($("overview-legend"), {
      thresholds: state.overview.thresholds,
    });
    const tag = $("thermal-range-tag");
    if (tag) {
      tag.textContent = points.length ? `last ${points.length} samples` : "no samples";
    }
  }

  function renderOverviewProfile() {
    window.GrainSafeHeatmap.profile($("overview-profile"), latestLayers(), {
      thresholds: state.overview.thresholds,
      updatedAt: state.overview.latest && state.overview.latest.received_at,
      health: state.overview.health,
    });
  }

  function renderOverviewHealth() {
    window.GrainSafeSensors.renderCounts(
      $("health-counts"),
      (state.overview.health && state.overview.health.summary) || {}
    );
    window.GrainSafeSensors.renderCompactTable(
      $("overview-health-table"),
      (state.overview.health && state.overview.health.sensors) || []
    );
    const comparison = state.overview.health && state.overview.health.comparison;
    text(
      "overview-health-note",
      comparison && comparison.available
        ? comparison.message
        : "Both co-located sensors must report before a comparison is possible."
    );
  }

  function renderOverviewFan() {
    window.GrainSafeFan.renderOverview($("overview-fan"), state.overview.fan);
  }

  function renderAlerts() {
    const container = $("overview-alerts");
    if (!container) return;
    const alerts = (state.overview.alerts || []).filter((alert) => alert.is_active || alert.resolved_at);
    container.innerHTML = "";
    if (!alerts.length) {
      const p = document.createElement("p");
      p.className = "alert-empty";
      p.textContent = "No storage warnings recorded for this data source.";
      container.appendChild(p);
      return;
    }
    alerts.slice(0, 8).forEach((alert) => {
      const item = document.createElement("div");
      item.className = "alert-item";
      item.dataset.severity = alert.severity || "info";

      const meta = document.createElement("div");
      meta.className = "alert-meta";
      meta.textContent = `${dateTime(alert.created_at)}${alert.is_active ? " · ACTIVE" : alert.resolved_at ? " · resolved" : ""}`;

      const body = document.createElement("div");
      const title = document.createElement("h4");
      title.textContent = `${alert.status} — ${alert.affected || "system"}`;
      body.appendChild(title);
      const reason = document.createElement("p");
      reason.textContent = alert.reason || "";
      body.appendChild(reason);
      if (alert.action) {
        const action = document.createElement("p");
        action.className = "alert-action";
        action.textContent = `Action: ${alert.action}`;
        body.appendChild(action);
      }

      const badge = document.createElement("div");
      const span = document.createElement("span");
      span.className = "badge " + (alert.severity === "critical" ? "badge-failed" : "badge-suspicious");
      span.textContent = alert.severity || "warning";
      badge.appendChild(span);

      item.appendChild(badge);
      item.appendChild(body);
      item.appendChild(meta);
      container.appendChild(item);
    });
  }

  function renderActivity() {
    const container = $("overview-activity");
    if (!container) return;
    const items = (state.overview && state.overview.activity) || [];
    container.innerHTML = "";
    if (!items.length) {
      const empty = document.createElement("li");
      empty.className = "empty";
      empty.textContent = "No activity recorded yet.";
      container.appendChild(empty);
      return;
    }
    items.slice(0, 12).forEach((item) => {
      const row = document.createElement("li");
      row.className = "activity-item";
      row.dataset.severity = item.severity || "info";

      const time = document.createElement("span");
      time.className = "event-time";
      time.textContent = dateTime(item.at);
      row.appendChild(time);

      const kind = document.createElement("span");
      kind.className = "activity-kind";
      kind.textContent = item.kind || "event";
      row.appendChild(kind);

      const label = document.createElement("strong");
      label.textContent = item.label || "";
      row.appendChild(label);

      if (item.detail) {
        const detail = document.createElement("p");
        detail.textContent = item.detail;
        row.appendChild(detail);
      }
      container.appendChild(row);
    });
  }

  function renderAi(containerId) {
    const container = $(containerId);
    if (!container) return;
    const ai = state.overview.ai || {};
    const model = ai.model || {};
    container.innerHTML = "";

    const row = document.createElement("div");
    row.className = "ai-state";
    const stateBadge = document.createElement("span");
    stateBadge.className = "badge " + (ai.state === "ready" ? "badge-healthy" : "badge-unavailable");
    stateBadge.textContent = model.label || (ai.state === "ready" ? "Model ready" : "Collecting baseline data");
    row.appendChild(stateBadge);

    if (ai.score !== null && ai.score !== undefined) {
      const score = document.createElement("span");
      score.className = "ai-score";
      score.textContent = Number(ai.score).toFixed(3);
      row.appendChild(score);
      const flag = document.createElement("span");
      flag.className = "badge " + (ai.is_anomaly ? "badge-suspicious" : "badge-healthy");
      flag.textContent = ai.is_anomaly ? "Unusual pattern" : "Consistent with baseline";
      row.appendChild(flag);
    }
    container.appendChild(row);

    const note = document.createElement("p");
    note.className = "panel-note";
    note.textContent =
      "Anomaly score = how unusual this reading is compared with the learned environmental baseline. It is NOT a probability of grain spoilage, and it never controls the fan.";
    container.appendChild(note);

    if (ai.explanation && ai.explanation.length) {
      const list = document.createElement("ul");
      list.className = "ai-explain";
      ai.explanation.forEach((line) => {
        const item = document.createElement("li");
        item.textContent = line;
        list.appendChild(item);
      });
      container.appendChild(list);
    } else if (ai.state !== "ready") {
      const p = document.createElement("p");
      p.className = "panel-note";
      p.textContent = `${model.note || "Collecting baseline data."} Baseline rows: ${model.training_rows || 0} / ${model.min_rows || 100}.`;
      container.appendChild(p);
    }

    if (model.trained_at) {
      const trained = document.createElement("p");
      trained.className = "panel-foot";
      trained.textContent = `Trained ${dateTime(model.trained_at)} · ${model.training_rows} rows · baseline source: ${model.trained_on_source}`;
      container.appendChild(trained);
    }
  }

  /* ------------------------------------------------------------------ */
  /* Thermal view                                                       */
  /* ------------------------------------------------------------------ */
  function renderThermalView() {
    const overview = state.overview || {};
    const points = thermalDisplayRows(state.thermalHistory || []);
    const hours = Number(state.thermalRange) || 6;
    window.GrainSafeThermalMatrix.update($("thermal-chart"), points, {
      mode: state.thermalMode,
      hours,
      source: overview.source || "live",
      lastSuccess: state.lastSuccessfulFetch,
    });

    document.querySelectorAll("[data-thermal-mode]").forEach((button) => {
      const active = button.dataset.thermalMode === state.thermalMode;
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-pressed", String(active));
    });
    document.querySelectorAll("[data-thermal-range]").forEach((button) => {
      const active = button.dataset.thermalRange === state.thermalRange;
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-pressed", String(active));
    });

    const modeTitle = $("thermal-title");
    const modeDescription = $("thermal-description");
    if (modeTitle) modeTitle.textContent = state.thermalMode === "deviation"
      ? "LAYER ANOMALY MAP"
      : "GRAINSAFE — LIVE THERMAL MAP";
    if (modeDescription) modeDescription.textContent = state.thermalMode === "deviation"
      ? "Recorded DS18B20 values are compared with their layer baseline. DHT11-derived estimates are identified and excluded from baselines."
      : "Three layer positions use DS18B20 readings when available; missing values use labeled estimates from internal DHT11.";

    const connection = $("thermal-connection-state");
    if (connection) {
      const deviceMode = overview.mode && overview.mode.mode;
      const label = !state.backendOnline
        ? (points.length ? "OFFLINE — LAST DATA SHOWN" : "OFFLINE — NO CACHED DATA")
        : deviceMode === "offline"
          ? "DEVICE OFFLINE — LAST DATA SHOWN"
          : overview.source === "simulated"
            ? "SIMULATED"
            : "LIVE";
      connection.textContent = label;
      connection.dataset.state = label.includes("OFFLINE") ? "offline" : label === "SIMULATED" ? "simulated" : "live";
    }
    const sourceLabel = $("thermal-source-label");
    if (sourceLabel) sourceLabel.textContent = overview.source === "simulated" ? "Separate simulated dataset" : "Live ESP32 dataset";

    window.GrainSafeHeatmap.profile($("thermal-profile"), latestLayers(), {
      thresholds: overview.thresholds,
      updatedAt: overview.latest && overview.latest.received_at,
      health: overview.health,
    });

    const panel = $("thermal-deviation-panel");
    if (panel) {
      panel.innerHTML = "";
      const layers = ["upper", "middle", "lower"];
      layers.forEach((layer) => {
        const valid = points
          .filter((row) => row.sensor_health?.[layer]?.state !== "FAILED")
          .map((row) => row.temperature && row.temperature[layer])
          .filter((value) => Number.isFinite(value));
        const latest = state.overview.latest && state.overview.latest.temperature
          ? state.overview.latest.temperature[layer]
          : null;
        const row = document.createElement("div");
        row.className = "kv";
        const dt = document.createElement("dt");
        dt.textContent = `${layer.toUpperCase()} layer`;
        const dd = document.createElement("dd");
        if (valid.length >= 5 && Number.isFinite(latest)) {
          const baselineValues = valid.slice(0, 5);
          const mean = baselineValues.reduce((a, b) => a + b, 0) / baselineValues.length;
          const delta = latest - mean;
          dd.textContent = `${latest.toFixed(2)} °C · ${delta >= 0 ? "+" : ""}${delta.toFixed(2)} °C vs baseline (${mean.toFixed(2)} °C)`;
        } else {
          dd.textContent = `COLLECTING SENSOR DATA · ${valid.length}/5 baseline readings`;
        }
        row.appendChild(dt);
        row.appendChild(dd);
        panel.appendChild(row);
      });
      const foot = document.createElement("p");
      foot.className = "panel-foot";
      foot.textContent =
        "Baseline uses the first five valid samples per layer in the selected window. Elevated deviation is not confirmed spoilage.";
      panel.appendChild(foot);
    }
  }

  /* ------------------------------------------------------------------ */
  /* Sensor view                                                        */
  /* ------------------------------------------------------------------ */
  function renderSensors() {
    const health = state.health || (state.overview && state.overview.health);
    if (!health) return;
    window.GrainSafeSensors.renderCounts($("sensor-counts"), health.summary || {});
    window.GrainSafeSensors.renderTable(
      $("sensor-table-body"),
      health.sensors || [],
      health.comparison
    );
    window.GrainSafeSensors.renderComparison($("comparison-panel"), health.comparison);
    window.GrainSafeSensors.renderEvents($("health-events"), health.recent_events || []);
    const tag = $("sensor-mode-tag");
    if (tag) tag.textContent = `${source()} data · ${(health.summary && health.summary.total) || 0} sensors`;
  }

  /* ------------------------------------------------------------------ */
  /* Fan view                                                           */
  /* ------------------------------------------------------------------ */
  function renderFanView() {
    const fan = state.fanActivity || (state.overview && state.overview.fan);
    if (fan) {
      window.GrainSafeFan.renderPanel(fan);
      window.GrainSafeFan.renderTimeline($("fan-timeline"), $("fan-timeline-detail"), fan.timeline || []);
      window.GrainSafeFan.renderEventsTable($("fan-events-table"), fan.timeline || []);
      window.GrainSafeFan.renderAdvisory(fan, state.fanActivity && state.fanActivity.advisory);
    }
    const requested = state.fanControl && state.fanControl.requested;
    const mode = (requested && requested.requested_mode) || (fan && fan.mode) || "AUTO";
    const commanded = fan && fan.commanded_state;
    document.querySelectorAll("[data-fan-mode]").forEach((button) => {
      button.classList.toggle("is-selected", button.dataset.fanMode === mode);
      button.setAttribute("aria-pressed", String(button.dataset.fanMode === mode));
      button.disabled = Boolean(state.fanCommandSending);
    });
    [$("fan-request-on"), $("fan-request-off")].forEach((button) => {
      if (button) button.disabled = Boolean(state.fanCommandSending) || mode !== "MANUAL";
    });
    const onButton = $("fan-request-on");
    const offButton = $("fan-request-off");
    const manualCommanded = mode === "MANUAL" && (commanded === "ON" || commanded === "OFF");
    const latest = state.fanControl && state.fanControl.latest_command;
    const latestPending = latest && latest.mode === "MANUAL" &&
      (latest.status === "PENDING" || latest.status === "DELIVERED" ||
        (latest.status === "ACKED" && latest.requested_state !== commanded));
    if (onButton) {
      const active = manualCommanded && commanded === "ON";
      onButton.classList.toggle("is-commanded", active);
      onButton.classList.toggle("is-pending", Boolean(latestPending && latest.requested_state === "ON"));
      onButton.setAttribute("aria-pressed", String(active));
    }
    if (offButton) {
      const active = manualCommanded && commanded === "OFF";
      offButton.classList.toggle("is-commanded", active);
      offButton.classList.toggle("is-pending", Boolean(latestPending && latest.requested_state === "OFF"));
      offButton.setAttribute("aria-pressed", String(active));
      if (active && state.fanVisualState === "ON") {
        offButton.classList.remove("just-stopped");
        void offButton.offsetWidth;
        offButton.classList.add("just-stopped");
        globalThis.setTimeout(() => offButton.classList.remove("just-stopped"), 850);
      }
    }
    if (manualCommanded) state.fanVisualState = commanded;
    if (state.fanControl && state.fanControl.device_control_ready === false) {
      text("fan-control-feedback", "Requested mode is saved, but the ESP32 cannot receive commands yet. Set the same GRAINSAFE_DEVICE_TOKEN in Flask and firmware/secrets.h, then restart both.");
    } else if (latest) {
      const message = latest.status === "REJECTED" ? `ESP32 rejected request: ${latest.reason}` :
        latest.status === "ACKED" ? `ESP32 acknowledged ${latest.mode} · ${latest.ack_state}. ${latest.reason || ""}` :
        `Requested ${latest.mode}${latest.mode === "MANUAL" ? ` · ${latest.requested_state}` : ""} · ${latest.status.toLowerCase()} · expires ${dateTime(latest.expires_at)}`;
      text("fan-control-feedback", message);
    }
    const list = $("fan-command-timeline");
    if (list) {
      list.replaceChildren();
      const items = (state.fanControl && state.fanControl.timeline) || [];
      if (!items.length) {
        const li = document.createElement("li"); li.className = "empty"; li.textContent = "No control commands recorded."; list.appendChild(li);
      } else items.slice().reverse().forEach((item) => {
        const li = document.createElement("li");
        const strong = document.createElement("strong"); strong.textContent = `${item.event} · ${item.mode || ""}${item.requested_state ? ` / ${item.requested_state}` : ""}`;
        const detail = document.createElement("span"); detail.textContent = `${dateTime(item.created_at)} · ${item.reason || item.acknowledged_state || "—"}${item.actual_state ? ` · actual ${item.actual_state}` : " · actual state unmeasured"}`;
        li.append(strong, detail); list.appendChild(li);
      });
    }
  }

  /* ------------------------------------------------------------------ */
  /* History view                                                       */
  /* ------------------------------------------------------------------ */
  function renderHistory() {
    window.GrainSafeCharts.temperature($("chart-temperature"), state.history);
    window.GrainSafeCharts.humidity($("chart-humidity"), state.history);
    window.GrainSafeCharts.gas($("chart-gas"), state.history);

    const meta = $("history-meta");
    if (meta) {
      const count = state.history.length;
      const first = state.history[0];
      const last = state.history[state.history.length - 1];
      meta.textContent = count
        ? `${count} readings · ${dateTime(first.received_at)} → ${dateTime(last.received_at)} · source: ${source()}`
        : "No readings in this range.";
    }

    const link = $("export-link");
    if (link) link.href = `/api/export/csv?source=${source()}`;

    document.querySelectorAll(".range-btn").forEach((button) => {
      button.classList.toggle("is-active", button.dataset.hours === state.range);
    });
  }

  /* ------------------------------------------------------------------ */
  /* System view                                                        */
  /* ------------------------------------------------------------------ */
  function renderSystem() {
    const overview = state.overview;
    if (!overview) return;

    const device = overview.device || {};
    const status = state.deviceStatus || {};
    const kv = $("system-device");
    if (kv) {
      kv.innerHTML = "";
      const rows = [
        ["Device ID", device.device_id || "—"],
        ["Connection", (overview.mode && overview.mode.mode) || "offline"],
        ["Last successful upload", device.last_seen_at ? dateTime(device.last_seen_at) : "—"],
        ["Device uptime", device.uptime_ms ? `${(device.uptime_ms / 60000).toFixed(1)} min` : "—"],
        ["Firmware version", device.firmware_version || "not reported"],
        ["Data collection interval", "15 s (firmware default)"],
        ["Readings stored", String((overview.counts && overview.counts.total) || 0)],
        ["Readings this source", String((overview.counts && overview.counts.source) || 0)],
        ["Backend", status.backend ? status.backend.status : "unknown"],
        ["Database", status.backend ? status.backend.database : "—"],
        ["Ultrasonic", overview.capabilities && overview.capabilities.ultrasonic ? "Installed and reporting" : "Not installed / no data"],
        ["Simulation ingest", overview.capabilities && overview.capabilities.allow_simulated_ingest ? "Enabled" : "Disabled"],
      ];
      rows.forEach(([key, value]) => {
        const dt = document.createElement("dt");
        dt.textContent = key;
        const dd = document.createElement("dd");
        dd.textContent = value;
        kv.appendChild(dt);
        kv.appendChild(dd);
      });
    }

    const aiBox = $("system-ai");
    if (aiBox) {
      aiBox.innerHTML = "";
      const model = (overview.ai && overview.ai.model) || {};
      const badge = document.createElement("span");
      badge.className = "badge " + (model.state === "ready" ? "badge-healthy" : "badge-unavailable");
      badge.textContent = model.label || "Collecting baseline data";
      aiBox.appendChild(badge);

      const list = document.createElement("dl");
      list.className = "kv";
      [
        ["State", model.state || "collecting_baseline"],
        ["Baseline rows", `${model.training_rows || 0} (minimum ${model.min_rows || 100})`],
        ["Last training", model.trained_at ? dateTime(model.trained_at) : "not trained"],
        ["Baseline source", model.trained_on_source || "—"],
        ["Current score", overview.ai && overview.ai.score !== null ? Number(overview.ai.score).toFixed(3) : "not available"],
        ["Model", "Isolation Forest (scikit-learn)"],
      ].forEach(([key, value]) => {
        const dt = document.createElement("dt");
        dt.textContent = key;
        const dd = document.createElement("dd");
        dd.textContent = String(value);
        list.appendChild(dt);
        list.appendChild(dd);
      });
      aiBox.appendChild(list);

      const note = document.createElement("p");
      note.className = "panel-foot";
      note.textContent =
        "The anomaly score is not a probability of spoilage, is never used to start the fan, and simulated baselines are never applied to live data.";
      aiBox.appendChild(note);
    }

    const limits = $("system-thresholds");
    if (limits) {
      limits.innerHTML = "";
      const groups = [
        ["Storage risk (DEMO ONLY)", overview.thresholds.risk],
        ["Ventilation interlock (DEMO ONLY)", overview.thresholds.fan],
        ["Reliability tolerances", { temp_disagree_c: 3.0, rh_disagree_pct: 8.0, persistence_samples: 5 }],
      ];
      groups.forEach(([title, values]) => {
        const card = document.createElement("div");
        card.className = "threshold-card";
        const heading = document.createElement("h4");
        heading.textContent = title;
        card.appendChild(heading);
        Object.keys(values || {}).forEach((key) => {
          const row = document.createElement("dl");
          const dt = document.createElement("dt");
          dt.textContent = key.replace(/_/g, " ");
          const dd = document.createElement("dd");
          dd.textContent = String(values[key]);
          row.appendChild(dt);
          row.appendChild(dd);
          card.appendChild(row);
        });
        limits.appendChild(card);
      });
    }
  }

  /* ------------------------------------------------------------------ */
  /* Render orchestration                                               */
  /* ------------------------------------------------------------------ */
  function renderAll() {
    if (!state.overview) return;
    renderShell();
    renderMetrics();
    renderOverviewHeatmap();
    renderOverviewProfile();
    renderOverviewHealth();
    renderOverviewFan();
    renderAi("overview-ai");
    renderActivity();
    renderAlerts();
    renderThermalView();
    renderSensors();
    renderFanView();
    renderHistory();
    renderSystem();
  }

  /* ------------------------------------------------------------------ */
  /* Navigation                                                         */
  /* ------------------------------------------------------------------ */
  function switchView(view) {
    state.view = view;
    document.querySelectorAll(".view").forEach((section) => {
      section.classList.toggle("is-active", section.dataset.view === view);
    });
    document.querySelectorAll(".tab").forEach((tab) => {
      const active = tab.dataset.view === view;
      tab.classList.toggle("is-active", active);
      if (active) tab.setAttribute("aria-current", "page");
      else tab.removeAttribute("aria-current");
    });
    if (window.location.hash !== `#${view}`) {
      window.history.replaceState(null, "", `#${view}`);
    }
    window.requestAnimationFrame(() => {
      renderAll();
      if (view === "sensors") loadHealth();
      if (view === "fan") loadFan();
      if (view === "system") loadSystem();
    });
  }

  function bindNavigation(signal) {
    document.querySelectorAll(".tab").forEach((tab) => {
      tab.addEventListener("click", () => switchView(tab.dataset.view), { signal });
    });
    document.querySelectorAll("[data-goto]").forEach((button) => {
      button.addEventListener("click", (event) => {
        event.preventDefault();
        switchView(button.dataset.goto);
      }, { signal });
    });
    const hash = window.location.hash.replace("#", "");
    if (["overview", "thermal", "sensors", "fan", "history", "system"].includes(hash)) {
      switchView(hash);
    }
  }

  function bindControls(signal) {
    document.querySelectorAll(".range-btn").forEach((button) => {
      button.addEventListener("click", () => {
        state.range = button.dataset.hours;
        renderHistory();
        refresh();
      }, { signal });
    });

    document.querySelectorAll("[data-thermal-range]").forEach((button) => {
      button.addEventListener("click", () => {
        state.thermalRange = button.dataset.thermalRange;
        renderThermalView();
        refresh();
      }, { signal });
    });

    document.querySelectorAll("[data-thermal-mode]").forEach((button) => {
      button.addEventListener("click", () => {
        state.thermalMode = button.dataset.thermalMode;
        renderThermalView();
      }, { signal });
    });

    async function sendFanCommand(mode, fanState) {
      const feedback = $("fan-control-feedback");
      state.fanCommandSending = true;
      if (feedback) feedback.textContent = "Sending command to the ESP32…";
      renderFanView();
      try {
        const result = await api("/api/fan/control", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ mode, state: fanState }),
        });
        if (feedback) feedback.textContent = result.device_control_ready === false
          ? `Requested ${mode}${mode === "MANUAL" ? ` · FAN ${fanState}` : ""} saved, but not delivered: configure the matching device token in Flask and firmware/secrets.h.`
          : `${mode}${mode === "MANUAL" ? ` · FAN ${fanState}` : ""} queued · ${result.command_id.slice(0, 8)} · expires ${new Date(result.expires_at).toLocaleTimeString()}.`;
        await loadFan();
      } catch (error) {
        if (feedback) feedback.textContent = `Request rejected: ${error.message}`;
      } finally {
        state.fanCommandSending = false;
        renderFanView();
      }
    }
    document.querySelectorAll("[data-fan-mode]").forEach((button) => {
      button.addEventListener("click", () => sendFanCommand(button.dataset.fanMode, "OFF"), { signal });
    });
    const fanOn = $("fan-request-on");
    if (fanOn) fanOn.addEventListener("click", () => sendFanCommand("MANUAL", "ON"), { signal });
    const fanOff = $("fan-request-off");
    if (fanOff) fanOff.addEventListener("click", () => sendFanCommand("MANUAL", "OFF"), { signal });

    const clear = $("clear-sim");
    if (clear) {
      clear.addEventListener("click", async () => {
        if (!window.confirm("Delete all simulated readings, alerts and fan events? Live data is not affected.")) {
          return;
        }
        try {
          const result = await api("/api/simulation/reset", { method: "POST" });
          text("clear-sim-result", `Deleted ${result.rows_deleted} simulated rows.`);
          await refresh();
        } catch (error) {
          text("clear-sim-result", `Failed: ${error.message}`);
        }
      }, { signal });
    }
  }

  function dispose() {
    if (state.pollTimer !== null) {
      globalThis.clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
    if (state.listenerController) {
      state.listenerController.abort();
      state.listenerController = null;
    }
    if (globalThis.GrainSafeThermalMatrix) globalThis.GrainSafeThermalMatrix.destroy();
  }

  function init() {
    dispose();
    state.listenerController = new AbortController();
    bindNavigation(state.listenerController.signal);
    bindControls(state.listenerController.signal);
    refresh();
    state.pollTimer = globalThis.setInterval(refresh, POLL_MS);
  }

  globalThis.GrainSafeDashboard = { init, dispose };
  document.addEventListener("DOMContentLoaded", init, { once: true });
})();
