/* GRAINSAFE live thermal matrix — Chart.js 4 + chartjs-chart-matrix 2. */
(function (global) {
  "use strict";

  const LAYERS = [
    { key: "upper", label: "UPPER GRAIN LAYER", sensorId: "ds18b20_upper" },
    { key: "middle", label: "MIDDLE GRAIN LAYER", sensorId: "ds18b20_middle" },
    { key: "lower", label: "LOWER GRAIN LAYER", sensorId: "ds18b20_lower" },
  ];
  const TEMPERATURE_SCALE = Object.freeze({
    minC: 10,
    midpointC: 25,
    maxC: 40,
    stops: [
      { value: 10, color: "#456a83" },
      { value: 19, color: "#9bb7a7" },
      { value: 25, color: "#eff3ec" },
      { value: 32, color: "#e2b96b" },
      { value: 40, color: "#a84333" },
    ],
  });
  const DEVIATION_SCALE_C = 3;
  const MIN_BASELINE_SAMPLES = 5;
  const DEVIATION_ALERT_C = 2.5;
  const MISSING_COLOR = "#d8ded9";
  let chart = null;

  function parseTemperature(value) {
    return typeof value === "number" && Number.isFinite(value) ? value : null;
  }

  function parseTimestamp(point) {
    if (Number.isFinite(point.received_ts)) return point.received_ts * 1000;
    if (point.received_at) {
      const parsed = Date.parse(point.received_at);
      return Number.isFinite(parsed) ? parsed : null;
    }
    return null;
  }

  function colorRgb(hex) {
    const value = hex.replace("#", "");
    return [0, 2, 4].map((offset) => parseInt(value.slice(offset, offset + 2), 16));
  }

  function mixColor(first, second, fraction) {
    const t = Math.max(0, Math.min(1, fraction));
    const a = colorRgb(first);
    const b = colorRgb(second);
    return `#${a.map((value, index) => Math.round(value + (b[index] - value) * t).toString(16).padStart(2, "0")).join("")}`;
  }

  function interpolate(value, stops) {
    if (value <= stops[0].value) return stops[0].color;
    if (value >= stops[stops.length - 1].value) return stops[stops.length - 1].color;
    for (let index = 0; index < stops.length - 1; index += 1) {
      const first = stops[index];
      const second = stops[index + 1];
      if (value <= second.value) {
        return mixColor(first.color, second.color, (value - first.value) / (second.value - first.value));
      }
    }
    return stops[stops.length - 1].color;
  }

  function temperatureColor(value) {
    return Number.isFinite(value) ? interpolate(value, TEMPERATURE_SCALE.stops) : MISSING_COLOR;
  }

  function deviationColor(value) {
    return Number.isFinite(value)
      ? interpolate(value, [
          { value: -DEVIATION_SCALE_C, color: "#456a83" },
          { value: 0, color: "#eff3ec" },
          { value: DEVIATION_SCALE_C, color: "#a84333" },
        ])
      : MISSING_COLOR;
  }

  function textColor(background) {
    const [red, green, blue] = colorRgb(background);
    const luminance = (0.2126 * red + 0.7152 * green + 0.0722 * blue) / 255;
    return luminance < 0.53 ? "#ffffff" : "#26342d";
  }

  function baselineFor(points) {
    const result = {};
    LAYERS.forEach((layer) => {
      const valid = points
        .filter((point) => point.healthState === "HEALTHY" && Number.isFinite(point.temperature))
        .map((point) => point.temperature);
      if (valid.length >= MIN_BASELINE_SAMPLES) {
        const reference = valid.slice(0, MIN_BASELINE_SAMPLES);
        result[layer.key] = reference.reduce((sum, value) => sum + value, 0) / reference.length;
      }
    });
    return result;
  }

  function localTimestamp(value) {
    if (!Number.isFinite(value)) return "Timestamp unavailable";
    return new Date(value).toLocaleString(undefined, {
      year: "numeric", month: "short", day: "2-digit",
      hour: "2-digit", minute: "2-digit", second: "2-digit",
    });
  }

  function tooltipLabel(raw) {
    const lines = [];
    lines.push(raw.healthState === "FAILED" || !Number.isFinite(raw.temperature)
      ? "Temperature: unavailable"
      : `Temperature: ${raw.temperature.toFixed(2)} °C`);
    lines.push(`Timestamp: ${localTimestamp(raw.x)}`);
    lines.push(`Sensor: ${raw.sensorId}`);
    lines.push(`Health: ${raw.healthState}`);
    if (raw.healthState === "ESTIMATED") {
      lines.push("Display estimate from internal DHT11; not a DS18B20 measurement.");
    }
    if (raw.healthReason) lines.push(`Health detail: ${raw.healthReason}`);
    if (raw.baselineAvailable && !raw.unavailable) {
      lines.push(`Baseline: ${raw.baseline.toFixed(2)} °C`);
      lines.push(`Deviation: ${raw.deviation >= 0 ? "+" : ""}${raw.deviation.toFixed(2)} °C`);
      lines.push(`Deviation status: ${raw.anomaly ? "ELEVATED DEVIATION" : "WITHIN BASELINE BAND"}`);
    } else if (raw.mode === "deviation" && raw.unavailable) {
      lines.push("Deviation: unavailable for this sensor reading");
    } else if (raw.mode === "deviation") {
      lines.push(`Baseline: collecting (${MIN_BASELINE_SAMPLES} valid samples required)`);
    }
    return lines;
  }

  function historicalRows(points) {
    return (points || [])
      .map((point) => ({ point, timestamp: parseTimestamp(point) }))
      .filter((item) => Number.isFinite(item.timestamp))
      .sort((a, b) => a.timestamp - b.timestamp);
  }

  function dataFor(points, mode) {
    const rows = historicalRows(points);
    const prepared = [];
    LAYERS.forEach((layer, rowIndex) => {
      const series = rows.map(({ point, timestamp }) => {
        const health = (point.sensor_health && point.sensor_health[layer.key]) || {};
        return {
          x: timestamp,
          y: rowIndex,
          temperature: parseTemperature(point.temperature && point.temperature[layer.key]),
          sensorId: health.state === "ESTIMATED"
            ? `internal DHT11 estimate → ${layer.key} position`
            : layer.sensorId,
          layerKey: layer.key,
          layerLabel: layer.label,
          healthState: health.state || "UNAVAILABLE",
          healthReason: health.reason || "",
          source: point.source || "unknown",
          readingId: point.id,
        };
      });
      const baseline = baselineFor(series)[layer.key];
      series.forEach((item) => {
        item.baselineAvailable = Number.isFinite(baseline);
        item.baseline = baseline;
        item.deviation = Number.isFinite(baseline) && Number.isFinite(item.temperature) && item.healthState !== "FAILED"
          ? item.temperature - baseline
          : null;
        item.anomaly = Number.isFinite(item.deviation) && Math.abs(item.deviation) >= DEVIATION_ALERT_C;
        item.mode = mode;
        item.unavailable = item.healthState === "FAILED" || !Number.isFinite(item.temperature);
        prepared.push(item);
      });
    });
    return { data: prepared, timestamps: rows.map((row) => row.timestamp) };
  }

  function medianInterval(timestamps) {
    const deltas = [];
    for (let index = 1; index < timestamps.length; index += 1) {
      const delta = timestamps[index] - timestamps[index - 1];
      if (delta > 0) deltas.push(delta);
    }
    if (!deltas.length) return null;
    deltas.sort((a, b) => a - b);
    return deltas[Math.floor(deltas.length / 2)];
  }

  function buildLegend(container, mode) {
    if (!container) return;
    container.replaceChildren();
    const title = document.createElement("strong");
    title.className = "thermal-legend-title";
    title.textContent = mode === "deviation" ? "Layer deviation from baseline" : "Temperature scale";
    container.appendChild(title);

    const scale = document.createElement("div");
    scale.className = "thermal-scale";
    const ramp = document.createElement("span");
    ramp.className = "thermal-scale-ramp";
    ramp.style.background = mode === "deviation"
      ? "linear-gradient(90deg, #456a83, #eff3ec 50%, #a84333)"
      : "linear-gradient(90deg, #456a83, #9bb7a7 30%, #eff3ec 50%, #e2b96b 72%, #a84333)";
    const low = document.createElement("span");
    const mid = document.createElement("span");
    const high = document.createElement("span");
    if (mode === "deviation") {
      low.textContent = `−${DEVIATION_SCALE_C} °C`;
      mid.textContent = "0 °C";
      high.textContent = `+${DEVIATION_SCALE_C} °C`;
    } else {
      low.textContent = `${TEMPERATURE_SCALE.minC} °C`;
      mid.textContent = `${TEMPERATURE_SCALE.midpointC} °C`;
      high.textContent = `${TEMPERATURE_SCALE.maxC} °C`;
    }
    scale.append(low, ramp, mid, high);
    container.appendChild(scale);

    const missing = document.createElement("span");
    missing.className = "thermal-missing-key";
    missing.innerHTML = `<span aria-hidden="true"></span>${mode === "deviation" ? "baseline collecting / unavailable" : "missing or failed measurement"}`;
    container.appendChild(missing);
    const suspicious = document.createElement("span");
    suspicious.className = "thermal-suspicious-key";
    suspicious.innerHTML = '<span aria-hidden="true"></span>Suspicious sensor · reading retained';
    container.appendChild(suspicious);
  }

  function createCanvas(container) {
    container.replaceChildren();
    const canvas = document.createElement("canvas");
    canvas.setAttribute("role", "img");
    canvas.setAttribute("aria-label", "Three-row live thermal heatmap. Use the chart cells for detailed sensor readings.");
    container.appendChild(canvas);
    return canvas;
  }

  function createChart(canvas) {
    if (!global.Chart || !global.Chart.registry.getController("matrix")) {
      throw new Error("Chart.js matrix extension did not load.");
    }
    const cellTextPlugin = {
      id: "grainsafeMatrixCellLabels",
      afterDatasetsDraw(chartInstance) {
        const meta = chartInstance.getDatasetMeta(0);
        const context = chartInstance.ctx;
        meta.data.forEach((element, index) => {
          const raw = chartInstance.data.datasets[0].data[index];
          const width = element.width || 0;
          if (width < 36 || element.height < 20) return;
          context.save();
          context.fillStyle = raw.unavailable ? "#56645c" : textColor(raw.mode === "deviation" ? deviationColor(raw.deviation) : temperatureColor(raw.temperature));
          context.font = "600 9px system-ui, sans-serif";
          context.textAlign = "center";
          context.textBaseline = "middle";
          const label = raw.unavailable
            ? "—"
            : raw.mode === "deviation"
              ? raw.baselineAvailable
                ? `${raw.deviation >= 0 ? "+" : ""}${raw.deviation.toFixed(1)}°C`
                : "—"
              : `${raw.temperature.toFixed(1)}°C`;
          context.fillText(label, element.x, element.y, Math.max(0, width - 4));
          context.restore();
        });
      },
    };

    return new global.Chart(canvas, {
      type: "matrix",
      data: { datasets: [{ label: "Grain temperature", data: [] }] },
      plugins: [cellTextPlugin],
      options: {
        responsive: true,
        maintainAspectRatio: false,
        animation: false,
        parsing: false,
        layout: { padding: { right: 10 } },
        scales: {
          x: {
            type: "linear",
            min: Date.now() - 6 * 60 * 60 * 1000,
            max: Date.now(),
            grid: { color: "rgba(50, 70, 58, 0.08)" },
            border: { display: false },
            title: { display: true, text: "LOCAL TIME", color: "#56675d", font: { size: 12, weight: "600" } },
            ticks: {
              maxTicksLimit: 8,
              color: "#58675f",
              font: { size: 12 },
              callback: (value) => new Date(Number(value)).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" }),
            },
          },
          y: {
            type: "linear",
            min: -0.5,
            max: 2.5,
            reverse: true,
            grid: { display: false },
            border: { display: false },
            ticks: {
              stepSize: 1,
              color: "#26342d",
              padding: 10,
              font: { size: 13, weight: "600" },
              callback: (value) => LAYERS[Number(value)] ? LAYERS[Number(value)].label : "",
            },
          },
        },
        plugins: {
          legend: { display: false },
          tooltip: {
            displayColors: false,
            callbacks: {
              title(items) {
                const raw = items[0] && items[0].raw;
                return raw ? `${raw.layerLabel} · ${raw.sensorId}` : "Sensor reading";
              },
              label(context) { return tooltipLabel(context.raw); },
            },
          },
        },
      },
    });
  }

  function update(container, points, options) {
    const opts = options || {};
    const mode = opts.mode === "deviation" ? "deviation" : "temperature";
    const hours = Number(opts.hours) || 6;
    const end = Date.now();
    const start = end - hours * 60 * 60 * 1000;
    const built = dataFor(points, mode);
    const data = built.data;
    const baselinesReady = LAYERS.every((layer) => data.some((item) => item.layerKey === layer.key && item.baselineAvailable));

    buildLegend(document.getElementById("thermal-color-legend"), mode);
    const message = document.getElementById("thermal-chart-message");
    if (mode === "deviation" && !baselinesReady) {
      message.hidden = false;
      message.textContent = `COLLECTING SENSOR DATA — each layer needs at least ${MIN_BASELINE_SAMPLES} valid historical readings before its deviation baseline is shown.`;
    } else if (!data.length) {
      message.hidden = false;
      message.textContent = "COLLECTING SENSOR DATA — no timestamped readings are available in this range.";
    } else {
      message.hidden = true;
      message.textContent = "";
    }

    if (!chart || chart.canvas.parentElement !== container) {
      if (chart) chart.destroy();
      chart = createChart(createCanvas(container));
    }

    const timestamps = built.timestamps;
    const interval = medianInterval(timestamps);
    const chartAreaWidth = chart.chartArea ? chart.chartArea.width : container.clientWidth;
    const fallbackWidth = Math.max(8, chartAreaWidth / Math.max(8, timestamps.length) * 0.84);
    chart.data.datasets[0].data = data;
    chart.data.datasets[0].backgroundColor = (context) => {
      const raw = context.raw;
      if (!raw || raw.unavailable || (raw.mode === "deviation" && !raw.baselineAvailable)) return MISSING_COLOR;
      return raw.mode === "deviation" ? deviationColor(raw.deviation) : temperatureColor(raw.temperature);
    };
    chart.data.datasets[0].borderColor = (context) => {
      const raw = context.raw || {};
      if (raw.healthState === "SUSPICIOUS") return "#a86c1d";
      if (raw.healthState === "FAILED" || raw.unavailable) return "#8a938c";
      if (raw.anomaly && mode === "deviation") return "#8f3528";
      return "rgba(255,255,255,0.82)";
    };
    chart.data.datasets[0].borderWidth = (context) => {
      const raw = context.raw || {};
      return raw.healthState === "SUSPICIOUS" || (raw.anomaly && mode === "deviation") ? 2.5 : 1;
    };
    chart.data.datasets[0].borderDash = (context) =>
      ["UNAVAILABLE", "ESTIMATED"].includes((context.raw || {}).healthState) ? [3, 2] : [];
    chart.data.datasets[0].width = ({ chart: chartInstance }) => {
      if (!interval || !chartInstance.scales.x) return fallbackWidth;
      const scale = chartInstance.scales.x;
      const pixelDelta = Math.abs(scale.getPixelForValue(start + interval) - scale.getPixelForValue(start));
      return Math.max(3, Math.min(48, pixelDelta * 0.86));
    };
    chart.data.datasets[0].height = ({ chart: chartInstance }) =>
      chartInstance.chartArea ? Math.max(18, chartInstance.chartArea.height / 3 - 7) : 54;
    chart.options.scales.x.min = start;
    chart.options.scales.x.max = end;
    chart.update("none");

    const updateNode = document.getElementById("thermal-last-success");
    if (updateNode && opts.lastSuccess) updateNode.textContent = new Date(opts.lastSuccess).toLocaleTimeString();
    const latestNode = document.getElementById("thermal-latest-reading");
    if (latestNode) {
      const latest = data.reduce((winner, item) => (!winner || item.x > winner.x ? item : winner), null);
      latestNode.textContent = latest ? localTimestamp(latest.x) : "No readings";
    }
    const count = document.getElementById("thermal-reading-count");
    if (count) count.textContent = `${timestamps.length} samples · ${data.length} probe cells`;
  }

  function destroy() {
    if (chart) chart.destroy();
    chart = null;
  }

  global.GrainSafeThermalMatrix = {
    update,
    destroy,
    prepareData: dataFor,
    temperatureScale: TEMPERATURE_SCALE,
    baselineMinimum: MIN_BASELINE_SAMPLES,
    deviationAlertC: DEVIATION_ALERT_C,
    temperatureColor,
  };
})(window);
