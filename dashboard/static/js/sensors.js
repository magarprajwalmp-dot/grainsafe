/* ==========================================================================
   GRAINSAFE — sensors.js
   Sensor reliability table, BME680/DHT11 comparison and health events.
   ========================================================================== */
(function (global) {
  "use strict";

  const UNITS = {
    ds18b20_upper: "°C",
    ds18b20_middle: "°C",
    ds18b20_lower: "°C",
    bme680_internal: "°C",
    dht11_internal: "%RH",
    dht11_external: "%RH",
    ultrasonic: "cm",
  };

  const STATE_CLASS = {
    HEALTHY: "badge-healthy",
    SUSPICIOUS: "badge-suspicious",
    FAILED: "badge-failed",
    UNAVAILABLE: "badge-unavailable",
  };

  const STATE_LABEL = {
    HEALTHY: "Healthy",
    SUSPICIOUS: "Needs verification",
    FAILED: "Communication failure",
  };

  function badge(state) {
    const span = document.createElement("span");
    span.className = "badge " + (STATE_CLASS[state] || "badge-unavailable");
    span.textContent = STATE_LABEL[state] || state || "Unknown";
    return span;
  }

  function formatValue(sensor) {
    if (sensor.value === null || sensor.value === undefined) return "no value";
    const unit = UNITS[sensor.sensor_id] || "";
    const digits = sensor.sensor_id && sensor.sensor_id.indexOf("ds18b20") === 0 ? 2 : 1;
    return `${Number(sensor.value).toFixed(digits)} ${unit}`.trim();
  }

  function deviationText(sensor, comparison) {
    if (!comparison || !comparison.available) return "—";
    if (sensor.sensor_id === "bme680_internal") {
      return `${comparison.temperature_difference_c.toFixed(1)} °C / ${comparison.humidity_difference_pct.toFixed(1)} %RH vs DHT11`;
    }
    if (sensor.sensor_id === "dht11_internal") {
      return `${comparison.temperature_difference_c.toFixed(1)} °C / ${comparison.humidity_difference_pct.toFixed(1)} %RH vs BME680`;
    }
    return "—";
  }

  function formatTime(iso) {
    if (!iso) return "—";
    return new Date(iso).toLocaleString(undefined, {
      month: "short",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  function renderTable(tbody, sensors, comparison) {
    if (!tbody) return;
    tbody.innerHTML = "";
    if (!sensors || !sensors.length) {
      const row = document.createElement("tr");
      const cell = document.createElement("td");
      cell.colSpan = 7;
      cell.className = "empty";
      cell.textContent = "No sensor data has been received yet.";
      row.appendChild(cell);
      tbody.appendChild(row);
      return;
    }

    sensors.forEach((sensor) => {
      const row = document.createElement("tr");

      const name = document.createElement("td");
      name.textContent = sensor.sensor_label || sensor.sensor_id;
      row.appendChild(name);

      const value = document.createElement("td");
      value.className = "num";
      value.textContent = formatValue(sensor);
      row.appendChild(value);

      const range = document.createElement("td");
      range.textContent = sensor.expected_range || "—";
      row.appendChild(range);

      const health = document.createElement("td");
      health.appendChild(badge(sensor.state));
      row.appendChild(health);

      const deviation = document.createElement("td");
      deviation.className = "reason-cell";
      deviation.textContent = deviationText(sensor, comparison);
      row.appendChild(deviation);

      const updated = document.createElement("td");
      updated.className = "num";
      updated.textContent = formatTime(sensor.last_update);
      row.appendChild(updated);

      const reason = document.createElement("td");
      reason.className = "reason-cell";
      reason.textContent = sensor.reason || "—";
      row.appendChild(reason);

      tbody.appendChild(row);
    });
  }

  function renderCompactTable(tbody, sensors) {
    if (!tbody) return;
    tbody.innerHTML = "";
    if (!sensors || !sensors.length) {
      const row = document.createElement("tr");
      const cell = document.createElement("td");
      cell.colSpan = 3;
      cell.className = "empty";
      cell.textContent = "Waiting for sensor data…";
      row.appendChild(cell);
      tbody.appendChild(row);
      return;
    }
    sensors.slice(0, 6).forEach((sensor) => {
      const row = document.createElement("tr");
      const name = document.createElement("td");
      name.textContent = sensor.sensor_label || sensor.sensor_id;
      row.appendChild(name);

      const value = document.createElement("td");
      value.className = "num";
      value.textContent = formatValue(sensor);
      row.appendChild(value);

      const health = document.createElement("td");
      health.appendChild(badge(sensor.state));
      row.appendChild(health);
      tbody.appendChild(row);
    });
  }

  function renderCounts(container, summary) {
    if (!container) return;
    const total = (summary && summary.total) || 0;
    container.innerHTML = "";
    const chips = [
      { label: "healthy", value: (summary && summary.healthy) || 0 },
      { label: "need verification", value: (summary && summary.suspicious) || 0 },
      { label: "failed", value: (summary && summary.failed) || 0 },
      { label: "sensors", value: total },
    ];
    chips.forEach((chip) => {
      const span = document.createElement("span");
      span.className = "count-chip";
      const strong = document.createElement("strong");
      strong.textContent = chip.value;
      span.appendChild(strong);
      span.appendChild(document.createTextNode(chip.label));
      container.appendChild(span);
    });
  }

  function renderComparison(container, comparison) {
    if (!container) return;
    container.innerHTML = "";
    if (!comparison || !comparison.available) {
      const p = document.createElement("p");
      p.className = "empty";
      p.textContent =
        (comparison && comparison.message) ||
        "Both sensors must report before a comparison is possible.";
      container.appendChild(p);
      return;
    }

    const grid = document.createElement("div");
    grid.className = "comparison-grid";

    [
      { title: "BME680 (internal)", data: comparison.bme680 },
      { title: "DHT11 (internal)", data: comparison.dht11 },
    ].forEach((entry) => {
      const card = document.createElement("div");
      card.className = "comparison-card";
      const heading = document.createElement("h4");
      heading.textContent = entry.title;
      card.appendChild(heading);
      const values = document.createElement("div");
      values.className = "comparison-values";
      [
        { value: entry.data.temperature, unit: "temperature °C", digits: 1 },
        { value: entry.data.humidity, unit: "humidity %RH", digits: 1 },
      ].forEach((item) => {
        const span = document.createElement("span");
        span.textContent = Number.isFinite(item.value)
          ? item.value.toFixed(item.digits)
          : "—";
        const small = document.createElement("small");
        small.textContent = item.unit;
        span.appendChild(small);
        values.appendChild(span);
      });
      card.appendChild(values);
      grid.appendChild(card);
    });
    container.appendChild(grid);

    const message = document.createElement("div");
    message.className = "comparison-message";
    if (comparison.disagreeing) message.dataset.state = "disagree";
    message.textContent = comparison.message;
    container.appendChild(message);

    const tolerances = document.createElement("p");
    tolerances.className = "panel-foot";
    tolerances.textContent =
      `Tolerances: ${comparison.temperature_tolerance_c.toFixed(1)} °C and ` +
      `${comparison.humidity_tolerance_pct.toFixed(1)} %RH, based on the sum of the ` +
      "two sensors' specified accuracy plus a margin. Replace with your own calibration results.";
    container.appendChild(tolerances);
  }

  function renderEvents(container, events) {
    if (!container) return;
    container.innerHTML = "";
    if (!events || !events.length) {
      const item = document.createElement("li");
      item.className = "empty";
      item.textContent = "No health events recorded yet.";
      container.appendChild(item);
      return;
    }
    events.slice(0, 12).forEach((event) => {
      const item = document.createElement("li");
      item.dataset.state = event.state;
      const time = document.createElement("span");
      time.className = "event-time";
      time.textContent = formatTime(event.timestamp);
      item.appendChild(time);
      const text = document.createElement("span");
      const strong = document.createElement("strong");
      strong.textContent = `${event.sensor_label || event.sensor_id}: ${STATE_LABEL[event.state] || event.state}`;
      text.appendChild(strong);
      text.appendChild(document.createTextNode(event.reason ? ` — ${event.reason}` : ""));
      item.appendChild(text);
      container.appendChild(item);
    });
  }

  global.GrainSafeSensors = {
    renderTable,
    renderCompactTable,
    renderCounts,
    renderComparison,
    renderEvents,
    badge,
    formatValue,
    formatTime,
  };
})(window);
