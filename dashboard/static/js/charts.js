/* ==========================================================================
   GRAINSAFE — charts.js
   Hand-written SVG line charts. No CDN, no chart library.
   Missing values break the line instead of being drawn as zero.
   ========================================================================== */
(function (global) {
  "use strict";

  const NS = "http://www.w3.org/2000/svg";
  const registry = new Map();

  function el(name, attrs) {
    const node = document.createElementNS(NS, name);
    if (attrs) {
      Object.keys(attrs).forEach((key) => node.setAttribute(key, attrs[key]));
    }
    return node;
  }

  function timeLabel(ts, spanSeconds) {
    const date = new Date(ts * 1000);
    const hh = String(date.getHours()).padStart(2, "0");
    const mm = String(date.getMinutes()).padStart(2, "0");
    if (spanSeconds > 60 * 60 * 30) {
      return `${date.getMonth() + 1}/${date.getDate()} ${hh}:${mm}`;
    }
    return `${hh}:${mm}`;
  }

  function tooltip() {
    return document.getElementById("chart-tooltip");
  }

  function showTooltip(event, html) {
    const node = tooltip();
    if (!node) return;
    node.textContent = html;
    node.classList.add("is-visible");
    const padding = 14;
    let left = event.clientX + padding;
    let top = event.clientY + padding;
    const rect = node.getBoundingClientRect();
    if (left + rect.width > window.innerWidth - 8) left = event.clientX - rect.width - padding;
    if (top + rect.height > window.innerHeight - 8) top = event.clientY - rect.height - padding;
    node.style.left = `${Math.max(8, left)}px`;
    node.style.top = `${Math.max(8, top)}px`;
  }

  function hideTooltip() {
    const node = tooltip();
    if (node) node.classList.remove("is-visible");
  }

  function nearestPointIndex(points, timestamp) {
    let low = 0;
    let high = points.length - 1;
    while (low < high) {
      const mid = Math.floor((low + high) / 2);
      if (points[mid].ts < timestamp) low = mid + 1;
      else high = mid;
    }
    if (low > 0 && Math.abs(points[low - 1].ts - timestamp) <= Math.abs(points[low].ts - timestamp)) {
      return low - 1;
    }
    return low;
  }

  function draw(container, config) {
    const points = config.points || [];
    const series = config.series || [];
    const hasData = points.some((point) =>
      series.some((item) => Number.isFinite(point[item.key]))
    );

    container.innerHTML = "";

    if (!points.length || !hasData) {
      const empty = document.createElement("div");
      empty.className = "chart-empty";
      empty.textContent = config.emptyText || "No readings in this range.";
      container.appendChild(empty);
      return;
    }

    const width = Math.max(320, container.clientWidth || 620);
    const height = Math.max(160, container.clientHeight || 220);
    const margin = { top: 24, right: 16, bottom: 26, left: 52 };
    const plotW = Math.max(20, width - margin.left - margin.right);
    const plotH = Math.max(20, height - margin.top - margin.bottom);

    const times = points.map((point) => point.ts);
    const xMin = Math.min.apply(null, times);
    const xMax = Math.max.apply(null, times);
    const span = Math.max(1, xMax - xMin);

    const values = [];
    series.forEach((item) => {
      points.forEach((point) => {
        if (Number.isFinite(point[item.key])) values.push(point[item.key]);
      });
    });

    let yMin = Math.min.apply(null, values);
    let yMax = Math.max.apply(null, values);
    if (yMax - yMin < 1e-6) {
      yMin -= 1;
      yMax += 1;
    }
    const pad = (yMax - yMin) * 0.1;
    yMin -= pad;
    yMax += pad;
    if (Number.isFinite(config.yMin)) yMin = config.yMin;
    if (Number.isFinite(config.yMax)) yMax = config.yMax;

    const xScale = (ts) =>
      margin.left + ((ts - xMin) / span) * plotW;
    const yScale = (value) =>
      margin.top + plotH - ((value - yMin) / (yMax - yMin)) * plotH;

    const svg = el("svg", {
      viewBox: `0 0 ${width} ${height}`,
      preserveAspectRatio: "none",
      role: "img",
      "aria-label": config.label || "Line chart",
    });

    /* Plot background */
    svg.appendChild(
      el("rect", {
        x: margin.left,
        y: margin.top,
        width: plotW,
        height: plotH,
        fill: "#fffdf7",
        stroke: "#dcd8ca",
        "stroke-width": 1,
      })
    );

    /* Horizontal grid + y labels */
    const ticks = config.yTicks || 4;
    for (let i = 0; i <= ticks; i += 1) {
      const value = yMin + ((yMax - yMin) * i) / ticks;
      const y = yScale(value);
      svg.appendChild(
        el("line", {
          x1: margin.left,
          y1: y,
          x2: margin.left + plotW,
          y2: y,
          stroke: i === 0 ? "#c3bfae" : "#e9e6db",
          "stroke-width": 1,
        })
      );
      const label = el("text", {
        x: margin.left - 8,
        y: y + 3.5,
        "text-anchor": "end",
        "font-size": "10",
        "font-family": "ui-monospace, monospace",
        fill: "#56625b",
      });
      label.textContent = (config.formatValue || ((v) => v.toFixed(1)))(value);
      svg.appendChild(label);
    }

    /* X labels */
    [0, 0.5, 1].forEach((fraction) => {
      const ts = xMin + span * fraction;
      const label = el("text", {
        x: xScale(ts),
        y: margin.top + plotH + 16,
        "text-anchor": fraction === 0 ? "start" : fraction === 1 ? "end" : "middle",
        "font-size": "10",
        "font-family": "ui-monospace, monospace",
        fill: "#8a938c",
      });
      label.textContent = timeLabel(ts, span);
      svg.appendChild(label);
    });

    /* Series lines with gap breaking */
    series.forEach((item) => {
      let path = "";
      let drawing = false;
      points.forEach((point) => {
        const value = point[item.key];
        if (!Number.isFinite(value)) {
          drawing = false;
          return;
        }
        const x = xScale(point.ts);
        const y = yScale(value);
        path += `${drawing ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)} `;
        drawing = true;
      });

      if (path) {
        svg.appendChild(
          el("path", {
            d: path.trim(),
            fill: "none",
            stroke: item.color,
            "stroke-width": item.width || 1.7,
            "stroke-linejoin": "round",
            "stroke-linecap": "round",
            "stroke-dasharray": item.dash ? "5 3" : "none",
          })
        );
      }

      if (points.length === 1) {
        const value = points[0][item.key];
        if (Number.isFinite(value)) {
          svg.appendChild(
            el("circle", {
              cx: xScale(points[0].ts),
              cy: yScale(value),
              r: 2.4,
              fill: item.color,
            })
          );
        }
      }
    });

    /* Legend along the top */
    let legendX = margin.left;
    series.forEach((item) => {
      svg.appendChild(
        el("line", {
          x1: legendX,
          y1: 10,
          x2: legendX + 14,
          y2: 10,
          stroke: item.color,
          "stroke-width": 2.5,
          "stroke-dasharray": item.dash ? "4 2" : "none",
        })
      );
      const label = el("text", {
        x: legendX + 19,
        y: 13,
        "font-size": "10",
        "font-family": "system-ui, sans-serif",
        fill: "#56625b",
      });
      label.textContent = item.label;
      svg.appendChild(label);
      legendX += 30 + item.label.length * 5.4;
    });

    /* Hover interaction */
    const hoverLine = el("line", {
      x1: 0,
      y1: margin.top,
      x2: 0,
      y2: margin.top + plotH,
      stroke: "#1c241f",
      "stroke-width": 1,
      "stroke-dasharray": "3 3",
      opacity: 0,
    });
    svg.appendChild(hoverLine);

    const dots = series.map((item) => {
      const dot = el("circle", {
        r: 3.2,
        fill: item.color,
        stroke: "#fffdf7",
        "stroke-width": 1,
        opacity: 0,
      });
      svg.appendChild(dot);
      return { dot, item };
    });

    const overlay = el("rect", {
      x: margin.left,
      y: margin.top,
      width: plotW,
      height: plotH,
      fill: "transparent",
      style: "cursor: crosshair",
    });
    svg.appendChild(overlay);

    overlay.addEventListener("mousemove", (event) => {
      const bounds = svg.getBoundingClientRect();
      const scaleX = bounds.width / width;
      const localX = (event.clientX - bounds.left) / scaleX;
      const fraction = Math.min(1, Math.max(0, (localX - margin.left) / plotW));
      const pointerTimestamp = xMin + fraction * span;
      const index = nearestPointIndex(points, pointerTimestamp);
      const point = points[index];
      if (!point) return;

      const px = xScale(point.ts);
      hoverLine.setAttribute("x1", px);
      hoverLine.setAttribute("x2", px);
      hoverLine.setAttribute("opacity", 0.55);

      dots.forEach((entry) => {
        const value = point[entry.item.key];
        if (Number.isFinite(value)) {
          entry.dot.setAttribute("cx", px);
          entry.dot.setAttribute("cy", yScale(value));
          entry.dot.setAttribute("opacity", 1);
        } else {
          entry.dot.setAttribute("opacity", 0);
        }
      });

      const lines = [new Date(point.ts * 1000).toLocaleString()];
      series.forEach((item) => {
        const value = point[item.key];
        const estimated = point[`${item.key}_estimated`];
        lines.push(
          `${item.label}: ${Number.isFinite(value) ? (config.formatValue || ((v) => v.toFixed(1)))(value) : "no data"}${config.unit ? " " + config.unit : ""}${estimated ? " (DHT11 estimate)" : ""}`
        );
      });
      showTooltip(event, lines.join("\n"));
    });

    overlay.addEventListener("mouseleave", () => {
      hoverLine.setAttribute("opacity", 0);
      dots.forEach((entry) => entry.dot.setAttribute("opacity", 0));
      hideTooltip();
    });

    container.appendChild(svg);
  }

  function render(container, config) {
    if (!container) return;
    registry.set(container, config);
    draw(container, config);
  }

  function rerenderAll() {
    registry.forEach((config, container) => {
      if (container.isConnected) draw(container, config);
    });
  }

  /* ------------------------------------------------------------------ */
  /* Named charts                                                        */
  /* ------------------------------------------------------------------ */
  const TEMP_SERIES = [
    { key: "upper", label: "Upper layer", color: "#a86c1d" },
    { key: "middle", label: "Middle layer", color: "#2f6b52" },
    { key: "lower", label: "Lower layer", color: "#2b5b76" },
  ];

  const RH_SERIES = [
    { key: "bme_internal", label: "BME680 internal", color: "#2f6b52" },
    { key: "dht_internal", label: "DHT11 internal", color: "#a86c1d" },
    { key: "dht_external", label: "DHT11 external", color: "#2b5b76" },
  ];

  function mapPoints(rows) {
    return (rows || []).map((row) => ({
      ts: row.received_ts,
      at: row.received_at,
      upper: layerTemperature(row.temperature, "upper").value,
      middle: layerTemperature(row.temperature, "middle").value,
      lower: layerTemperature(row.temperature, "lower").value,
      upper_estimated: layerTemperature(row.temperature, "upper").estimated,
      middle_estimated: layerTemperature(row.temperature, "middle").estimated,
      lower_estimated: layerTemperature(row.temperature, "lower").estimated,
      bme_internal: row.humidity ? row.humidity.bme680_internal : null,
      dht_internal: row.humidity ? row.humidity.dht11_internal : null,
      dht_external: row.humidity ? row.humidity.dht11_external : null,
      gas_kohm:
        Number.isFinite(row.gas_resistance_ohms) && row.gas_resistance_ohms > 0
          ? row.gas_resistance_ohms / 1000
          : null,
    }));
  }

  /* No layer-specific correction is defensible without co-located calibration.
   * A missing layer therefore displays the internal DHT11 reference unchanged. */
  const DHT_LAYER_OFFSETS_C = Object.freeze({ upper: 0, middle: 0, lower: 0 });

  function layerTemperature(temperature, layer) {
    const measured = temperature && temperature[layer];
    if (Number.isFinite(measured)) return { value: measured, estimated: false, offsetC: 0 };
    const internalDht = temperature && temperature.dht11_internal;
    const offset = DHT_LAYER_OFFSETS_C[layer];
    return Number.isFinite(internalDht) && Number.isFinite(offset)
      ? { value: internalDht + offset, estimated: true, offsetC: offset }
      : { value: null, estimated: false, offsetC: null };
  }

  function temperature(container, rows, options) {
    const points = mapPoints(rows);
    render(container, {
      points,
      series: options && options.onlyLayers ? TEMP_SERIES.slice(0, 3) : TEMP_SERIES,
      unit: "°C",
      formatValue: (v) => v.toFixed(1),
      label: "Grain layer temperatures (DS18B20 or DHT11-derived estimate)",
      emptyText: "No temperature readings in this range.",
    });
  }

  function humidity(container, rows) {
    const points = mapPoints(rows);
    render(container, {
      points,
      series: RH_SERIES,
      unit: "%RH",
      formatValue: (v) => v.toFixed(0),
      yMin: 0,
      label: "Relative humidity",
      emptyText: "No humidity readings in this range.",
    });
  }

  function gas(container, rows) {
    const points = mapPoints(rows);
    render(container, {
      points,
      series: [{ key: "gas_kohm", label: "Gas resistance", color: "#4c8a6b" }],
      unit: "kΩ",
      formatValue: (v) => v.toFixed(1),
      label: "BME680 gas resistance",
      emptyText: "No gas-resistance readings in this range.",
    });
  }

  global.GrainSafeCharts = {
    render,
    rerenderAll,
    temperature,
    humidity,
    gas,
    tempSeries: TEMP_SERIES,
    rhSeries: RH_SERIES,
    layerTemperature,
  };

  let resizeTimer = null;
  window.addEventListener("resize", () => {
    window.clearTimeout(resizeTimer);
    resizeTimer = window.setTimeout(rerenderAll, 150);
  });
})(window);
