/* ==========================================================================
   GRAINSAFE — heatmap.js
   Three-point thermal profile (upper / middle / lower) and the vertical
   container illustration. DOM grid, not a canvas image: every cell keeps its
   real value, timestamp and accessibility label.
   ========================================================================== */
(function (global) {
  "use strict";

  const LAYERS = [
    { key: "upper", label: "UPPER" },
    { key: "middle", label: "MIDDLE" },
    { key: "lower", label: "LOWER" },
  ];

  const BAND_COLORS = {
    cool: "#3f6478",
    mild: "#7d9a83",
    warm: "#c9ab63",
    hot: "#c07f36",
    critical: "#a8482c",
    missing: null,
  };

  function hexToRgb(hex) {
    const value = hex.replace("#", "");
    return {
      r: parseInt(value.slice(0, 2), 16),
      g: parseInt(value.slice(2, 4), 16),
      b: parseInt(value.slice(4, 6), 16),
    };
  }

  function mix(a, b, t) {
    return `rgb(${Math.round(a.r + (b.r - a.r) * t)},${Math.round(
      a.g + (b.g - a.g) * t
    )},${Math.round(a.b + (b.b - a.b) * t)})`;
  }

  function thresholdsOf(options) {
    const risk = (options && options.thresholds && options.thresholds.risk) || {};
    return {
      watch: Number.isFinite(risk.temp_watch_c) ? risk.temp_watch_c : 30,
      elevated: Number.isFinite(risk.temp_elevated_c) ? risk.temp_elevated_c : 34,
      critical: Number.isFinite(risk.temp_critical_c) ? risk.temp_critical_c : 38,
    };
  }

  /* Absolute temperature colour: cool -> green -> sand -> amber -> red. */
  function absoluteColor(value, thresholds) {
    if (!Number.isFinite(value)) return BAND_COLORS.missing;
    if (global.GrainSafeThermalMatrix) {
      return global.GrainSafeThermalMatrix.temperatureColor(value);
    }
    const cold = hexToRgb(BAND_COLORS.cool);
    const mild = hexToRgb(BAND_COLORS.mild);
    const warm = hexToRgb(BAND_COLORS.warm);
    const hot = hexToRgb(BAND_COLORS.hot);
    const critical = hexToRgb(BAND_COLORS.critical);

    const stops = [
      { value: 12, color: cold },
      { value: thresholds.watch - 4, color: mild },
      { value: thresholds.watch, color: warm },
      { value: thresholds.elevated, color: hot },
      { value: thresholds.critical, color: critical },
    ];

    if (value <= stops[0].value) return BAND_COLORS.cool;
    if (value >= stops[stops.length - 1].value) return BAND_COLORS.critical;

    for (let i = 0; i < stops.length - 1; i += 1) {
      const a = stops[i];
      const b = stops[i + 1];
      if (value >= a.value && value <= b.value) {
        const t = (value - a.value) / Math.max(1e-6, b.value - a.value);
        return mix(a.color, b.color, t);
      }
    }
    return BAND_COLORS.critical;
  }

  /* Deviation colour: diverging blue (cooler) -> neutral -> amber (warmer). */
  function deviationColor(delta) {
    if (!Number.isFinite(delta)) return BAND_COLORS.missing;
    const limit = 2.5;
    const t = Math.max(-1, Math.min(1, delta / limit));
    const neutral = hexToRgb("#f1eee2");
    const cold = hexToRgb("#5b7f93");
    const warm = hexToRgb("#a8482c");
    return t >= 0 ? mix(neutral, warm, t) : mix(neutral, cold, -t);
  }

  function textColor(brightnessValue) {
    return "#1c241f";
  }

  function formatTime(ts) {
    const date = new Date(ts * 1000);
    const hh = String(date.getHours()).padStart(2, "0");
    const mm = String(date.getMinutes()).padStart(2, "0");
    return `${hh}:${mm}`;
  }

  function formatStamp(iso) {
    if (!iso) return "unknown time";
    const date = new Date(iso);
    return date.toLocaleString();
  }

  /* ------------------------------------------------------------------ */
  /* Heatmap                                                            */
  /* ------------------------------------------------------------------ */
  function render(container, points, options) {
    if (!container) return;
    const opts = options || {};
    const thresholds = thresholdsOf(opts);
    const maxCols = opts.maxCols || 24;
    const rows = (points || []).slice(-maxCols);
    const followingLatest =
      container.scrollWidth === 0 ||
      container.scrollLeft + container.clientWidth >= container.scrollWidth - 8;

    container.innerHTML = "";

    if (!rows.length) {
      const empty = document.createElement("p");
      empty.className = "empty";
      empty.textContent = "No readings yet — no thermal profile to display.";
      container.appendChild(empty);
      return;
    }

    const usable = rows.filter((row) =>
      LAYERS.some((layer) => row.temperature && Number.isFinite(row.temperature[layer.key]))
    );
    if (!usable.length) {
      const empty = document.createElement("p");
      empty.className = "empty";
      empty.textContent = "No valid grain temperatures in this window.";
      container.appendChild(empty);
      return;
    }

    /* Baseline per layer = mean of the first third of the window. */
    const baselines = {};
    LAYERS.forEach((layer) => {
      const values = rows
        .map((row) => (row.temperature ? row.temperature[layer.key] : null))
        .filter((value) => Number.isFinite(value));
      if (values.length) {
        const edge = Math.max(1, Math.round(values.length / 3));
        const head = values.slice(0, edge);
        baselines[layer.key] = head.reduce((a, b) => a + b, 0) / head.length;
      }
    });

    const healthByLayer = {};
    ((opts.health && opts.health.sensors) || []).forEach((sensor) => {
      if (sensor.sensor_id && sensor.sensor_id.indexOf("ds18b20_") === 0) {
        healthByLayer[sensor.sensor_id.replace("ds18b20_", "")] = sensor.state;
      }
    });

    /* Column axis labels */
    const axis = document.createElement("div");
    axis.className = "heatmap-row";
    axis.style.setProperty("--cols", rows.length);
    const spacer = document.createElement("div");
    spacer.className = "heat-row-label";
    axis.appendChild(spacer);
    const tickPositions = new Set([
      0,
      Math.floor((rows.length - 1) / 2),
      rows.length - 1,
    ]);
    rows.forEach((row, index) => {
      const cell = document.createElement("div");
      cell.className = "heat-axis-label";
      cell.textContent = tickPositions.has(index)
        ? formatTime(row.received_ts)
        : "";
      axis.appendChild(cell);
    });
    container.appendChild(axis);

    /* One row per layer */
    LAYERS.forEach((layer) => {
      const rowEl = document.createElement("div");
      rowEl.className = "heatmap-row";
      rowEl.style.setProperty("--cols", rows.length);

      const label = document.createElement("div");
      label.className = "heat-row-label";
      label.textContent = layer.label;
      rowEl.appendChild(label);

      rows.forEach((row, index) => {
        const reading = row.temperature ? row.temperature[layer.key] : null;
        const cell = document.createElement("div");
        cell.className = "heat-cell";

        const target = document.createElement("div");
        target.className = "heat-cell-inner";
        cell.appendChild(target);

        if (!Number.isFinite(reading)) {
          cell.classList.add("is-empty");
          cell.textContent = "—";
          cell.setAttribute(
            "aria-label",
            `${layer.label} layer, ${formatStamp(row.received_at)}: no valid reading`
          );
          cell.title = `${layer.label} · ${formatStamp(row.received_at)}\nNo valid reading (sensor missing or rejected)`;
        } else {
          const value =
            opts.mode === "deviation"
              ? reading - (baselines[layer.key] || reading)
              : reading;
          cell.style.background =
            opts.mode === "deviation"
              ? deviationColor(value)
              : absoluteColor(reading, thresholds);
          cell.style.color = textColor();
          cell.textContent =
            opts.mode === "deviation"
              ? `${value >= 0 ? "+" : ""}${value.toFixed(1)}`
              : reading.toFixed(1);
          cell.title = `${layer.label} · ${formatStamp(row.received_at)}\n${reading.toFixed(
            2
          )} °C`;
          cell.setAttribute(
            "aria-label",
            `${layer.label} layer at ${formatStamp(row.received_at)}: ${reading.toFixed(
              2
            )} degrees Celsius${row.sensor_health && row.sensor_health[layer.key] && row.sensor_health[layer.key].state === "ESTIMATED" ? ", estimated from internal DHT11" : ""}`
          );
          if (row.sensor_health && row.sensor_health[layer.key] && row.sensor_health[layer.key].state === "ESTIMATED") {
            cell.classList.add("is-estimated");
            cell.title += "\nDHT11-derived display estimate; DS18B20 measurement unavailable";
          }
        }

        if (index === rows.length - 1) cell.classList.add("is-latest");

        const state = healthByLayer[layer.key];
        if (state === "ESTIMATED") {
          cell.classList.add("is-estimated");
          cell.title += "\nDHT11-derived display estimate; DS18B20 measurement unavailable";
        }
        if (index === rows.length - 1 && (state === "SUSPICIOUS" || state === "FAILED")) {
          cell.classList.add("is-suspicious");
          cell.title += `\nSensor state: ${state} — independent verification required`;
        }

        /* AI anomaly indicator on the warmest cell of that column */
        const isWarmest = LAYERS.every((other) => {
          const otherValue = row.temperature ? row.temperature[other.key] : null;
          return !Number.isFinite(otherValue) || otherValue <= reading;
        });
        if (
          Number.isFinite(reading) &&
          Number.isFinite(row.ai_score) &&
          row.ai_score > 0 &&
          isWarmest
        ) {
          cell.classList.add("is-anomaly");
          cell.title += "\nFlagged as unusual by the anomaly model";
        }

        rowEl.appendChild(cell);
      });

      container.appendChild(rowEl);
    });

    /* Keep the newest sample visible while following live updates. If the
       user scrolls back through history, leave their position alone. */
    if (followingLatest) container.scrollLeft = container.scrollWidth;
  }

  /* ------------------------------------------------------------------ */
  /* Legend                                                             */
  /* ------------------------------------------------------------------ */
  function legend(container, options) {
    if (!container) return;
    const opts = options || {};
    const thresholds = thresholdsOf(opts);
    container.innerHTML = "";

    const items = opts.mode === "deviation"
      ? [
          { color: "#5b7f93", label: "≤ −2.5 °C below baseline" },
          { color: "#cfdbd2", label: "near baseline" },
          { color: "#d9a37f", label: "+1 to +2 °C" },
          { color: "#a8482c", label: "≥ +2.5 °C above baseline" },
        ]
      : [
          { color: absoluteColor(10, thresholds), label: "10 °C and below" },
          { color: absoluteColor(19, thresholds), label: "19 °C" },
          { color: absoluteColor(25, thresholds), label: "25 °C" },
          { color: absoluteColor(32, thresholds), label: "32 °C" },
          { color: absoluteColor(40, thresholds), label: "40 °C and above" },
        ];

    items.forEach((item) => {
      const wrap = document.createElement("span");
      wrap.className = "legend-note";
      const swatch = document.createElement("span");
      swatch.className = "legend-swatch";
      swatch.style.background = item.color;
      wrap.appendChild(swatch);
      wrap.appendChild(document.createTextNode(item.label));
      container.appendChild(wrap);
    });

    const spacer = document.createElement("span");
    spacer.className = "legend-spacer";
    container.appendChild(spacer);

    const emptyCell = document.createElement("span");
    emptyCell.className = "legend-note";
    const sw = document.createElement("span");
    sw.className = "legend-swatch";
    sw.style.background =
      "repeating-linear-gradient(45deg,#e3dfd2,#e3dfd2 4px,#eceade 4px,#eceade 8px)";
    emptyCell.appendChild(sw);
    emptyCell.appendChild(document.createTextNode("no valid reading"));
    container.appendChild(emptyCell);

    const outline = document.createElement("span");
    outline.className = "legend-note";
    const box = document.createElement("span");
    box.className = "legend-outline";
    outline.appendChild(box);
    outline.appendChild(document.createTextNode("sensor needs verification"));
    container.appendChild(outline);

    const dot = document.createElement("span");
    dot.className = "legend-note";
    const dotEl = document.createElement("span");
    dotEl.className = "legend-dot";
    dot.appendChild(dotEl);
    dot.appendChild(document.createTextNode("anomaly flag"));
    container.appendChild(dot);
  }

  /* ------------------------------------------------------------------ */
  /* Vertical profile                                                   */
  /* ------------------------------------------------------------------ */
  function profile(container, layers, options) {
    if (!container) return;
    const opts = options || {};
    const thresholds = thresholdsOf(opts);
    const healthById = {};
    ((opts.health && opts.health.sensors) || []).forEach((sensor) => {
      healthById[sensor.sensor_id] = sensor;
    });
    const rows = layers.map((layer, index) => {
      const sensorId = layer.sensorId || `ds18b20_${layer.key}`;
      const health = healthById[sensorId] || {};
      const sensorState = health.state || "UNAVAILABLE";
      const state = layer.estimated ? "ESTIMATED" : sensorState;
      const temp = sensorState === "FAILED" && !layer.estimated ? null : layer.temp;
      const previous = index > 0 ? layers[index - 1] : null;
      const previousTemp = previous && Number.isFinite(previous.temp) ? previous.temp : null;
      const delta = Number.isFinite(temp) && Number.isFinite(previousTemp)
        ? temp - previousTemp
        : null;
      return { ...layer, sensorId, health, state, temp, delta };
    });
    const deltas = rows.map((row) => row.delta).filter(Number.isFinite);
    const largestDelta = deltas.length ? Math.max(...deltas.map(Math.abs)) : null;
    const largestDeltaRow = largestDelta === null
      ? null
      : rows.find((row) => Number.isFinite(row.delta) && Math.abs(row.delta) === largestDelta);

    const width = 500;
    const height = 340;
    const box = { x: 60, y: 38, width: 188, height: 250 };
    const grain = { x: box.x + 5, y: box.y + 18, width: box.width - 10, height: box.height - 24 };
    const labelsX = 270;
    const positions = { upper: 0.2, middle: 0.5, lower: 0.8 };

    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
    svg.setAttribute("role", "img");
    svg.setAttribute(
      "aria-label",
          `Grain layer display profile. ${rows.map((layer) => `${layer.label}: ${Number.isFinite(layer.temp) ? `${layer.temp.toFixed(1)} degrees Celsius` : "unavailable"}, source ${layer.estimated ? "internal DHT11 estimate" : layer.sensorId}, status ${layer.estimated ? "estimated; DS18B20 failed" : layer.state}${layer.delta === null ? "" : `, difference ${layer.delta.toFixed(2)} degrees Celsius from previous layer`}`).join(". ")}`
    );

    function node(name, attrs, text) {
      const element = document.createElementNS("http://www.w3.org/2000/svg", name);
      Object.keys(attrs || {}).forEach((key) => element.setAttribute(key, attrs[key]));
      if (text !== undefined) element.textContent = text;
      return element;
    }

    /* Grain bin and its three measured depth zones. Each zone uses its
       corresponding probe value; the fill does not imply interpolation. */
    svg.appendChild(
      node("rect", {
        x: box.x,
        y: box.y,
        width: box.width,
        height: box.height,
        rx: 16,
        fill: "#e8ece8",
      })
    );

    const layerByKey = Object.fromEntries(rows.map((layer) => [layer.key, layer]));
    const layerBands = [
      { key: "upper", start: 0, end: 0.35 },
      { key: "middle", start: 0.35, end: 0.65 },
      { key: "lower", start: 0.65, end: 1 },
    ];
    layerBands.forEach((band) => {
      const layer = layerByKey[band.key] || {};
      const y = grain.y + grain.height * band.start;
      const bandHeight = grain.height * (band.end - band.start);
      const measured = Number.isFinite(layer.temp);
      svg.appendChild(node("rect", {
        x: grain.x,
        y,
        width: grain.width,
        height: bandHeight,
        fill: measured ? absoluteColor(layer.temp, thresholds) : "#d8ded9",
        "fill-opacity": measured ? "0.42" : "0.75",
      }));

      /* Small grain kernels add material texture without obscuring the live
         temperature color for each measured layer. */
      const seed = band.key === "upper" ? 3 : band.key === "middle" ? 8 : 13;
      for (let i = 0; i < 18; i += 1) {
        const cx = grain.x + 12 + ((i * 37 + seed * 11) % Math.max(1, grain.width - 24));
        const cy = y + 7 + ((i * 19 + seed * 5) % Math.max(1, bandHeight - 14));
        svg.appendChild(node("ellipse", {
          cx, cy, rx: 3.2, ry: 1.7,
          transform: `rotate(${i % 2 ? 28 : -28} ${cx} ${cy})`,
          fill: "#5a4930",
          "fill-opacity": "0.17",
        }));
      }
    });

    /* Bin rim and legs */
    svg.appendChild(node("rect", {
      x: box.x - 4, y: box.y - 5, width: box.width + 8, height: 18, rx: 5,
      fill: "#dfe5e0", stroke: "#607168", "stroke-width": 2,
    }));
    svg.appendChild(node("rect", {
      x: box.x, y: box.y, width: box.width, height: box.height, rx: 16,
      fill: "none", stroke: "#607168", "stroke-width": 2.5,
    }));
    [box.x + 30, box.x + box.width - 30].forEach((x) => {
      svg.appendChild(node("path", {
        d: `M ${x} ${box.y + box.height} l -7 22 h 14 l -7 -22`,
        fill: "#dfe5e0", stroke: "#607168", "stroke-width": 2,
      }));
    });

    svg.appendChild(
      node("text", {
        x: box.x + box.width / 2,
        y: 22,
        "text-anchor": "middle",
        "font-size": "12",
        "font-weight": "700",
        "font-family": "system-ui, sans-serif",
        "letter-spacing": "1.2",
        fill: "#58675f",
      }, "GRAIN BIN · SENSOR DEPTH")
    );

    /* One cable carries all three probes. Live values and colored bands are
       keyed to the latest upper, middle and lower measurements. */
    svg.appendChild(node("line", {
      x1: box.x + box.width / 2, y1: grain.y + 4,
      x2: box.x + box.width / 2, y2: grain.y + grain.height - 4,
      stroke: "#3f5147", "stroke-width": 2.5, "stroke-linecap": "round",
    }));

    rows.forEach((layer) => {
      const fraction = positions[layer.key] || 0.5;
      const y = grain.y + grain.height * fraction;
      const needsCheck = layer.state === "SUSPICIOUS";
      const hasLargestDelta = largestDeltaRow === layer;

      svg.appendChild(
        node("line", {
          x1: grain.x + 2,
          y1: y,
          x2: grain.x + grain.width - 2,
          y2: y,
          stroke: "#ffffff",
          "stroke-opacity": "0.82",
          "stroke-width": 1.5,
          "stroke-dasharray": "5 5",
        })
      );

      svg.appendChild(
        node("circle", {
          cx: box.x + box.width / 2,
          cy: y,
          r: 11,
          fill: "#ffffff",
          "fill-opacity": "0.9",
          class: "profile-sensor-halo",
        })
      );
      svg.appendChild(
        node("circle", {
          cx: box.x + box.width / 2,
          cy: y,
          r: 6.5,
          fill: Number.isFinite(layer.temp) ? absoluteColor(layer.temp, thresholds) : "#8a938c",
          stroke: needsCheck ? "#a86c1d" : "#243b2e",
          "stroke-width": needsCheck ? 3 : 2,
        })
      );
      if (needsCheck) {
        svg.appendChild(node("text", {
          x: box.x + box.width / 2,
          y: y + 4,
          "text-anchor": "middle",
          "font-size": "10",
          "font-weight": "800",
          "font-family": "system-ui, sans-serif",
          fill: "#7a4b0b",
        }, "!"));
      }

      const valueText = Number.isFinite(layer.temp)
        ? `${layer.temp.toFixed(1)} °C`
        : layer.state === "FAILED" ? "UNAVAILABLE" : "no data";

      svg.appendChild(
        node("text", {
          x: labelsX,
          y: y - 5,
          "font-size": "12",
          "font-weight": "700",
          "font-family": "system-ui, sans-serif",
          "letter-spacing": "0.7",
          fill: "#58675f",
        }, layer.estimated ? `${layer.label} ESTIMATE` : `${layer.label} PROBE`)
      );

      svg.appendChild(
        node("text", {
          x: labelsX,
          y: y + 18,
          "font-size": "19",
          "font-weight": "700",
          "font-family": "ui-monospace, monospace",
          fill: Number.isFinite(layer.temp) ? "#17251e" : "#7b8981",
        }, valueText)
      );

      const stateColor = layer.state === "HEALTHY" ? "#28704e" : layer.state === "SUSPICIOUS" ? "#8a5a12" : layer.state === "FAILED" ? "#9c3423" : "#69766e";
      svg.appendChild(node("text", {
        x: labelsX, y: y + 34, "font-size": "10.5", "font-weight": "700",
        "font-family": "system-ui, sans-serif", fill: stateColor,
        }, layer.estimated ? "ESTIMATE · DS18B20 FAILED" : layer.state));
      svg.appendChild(node("text", {
        x: labelsX + 92, y: y + 34, "font-size": "10.5",
        "font-family": "ui-monospace, monospace", fill: "#58675f",
      }, layer.estimated
        ? "internal DHT11 reference · zero layer offset"
        : layer.sensorId));
      svg.appendChild(node("text", {
        x: labelsX, y: y + 49, "font-size": "10.5",
        "font-family": "system-ui, sans-serif", fill: "#58675f",
      }, layer.delta === null
        ? "Δ vs previous layer: —"
        : `Δ vs previous layer: ${layer.delta >= 0 ? "+" : ""}${layer.delta.toFixed(2)} °C`));
      if (hasLargestDelta) {
        svg.appendChild(node("text", {
          x: labelsX + 160, y: y + 49, "font-size": "9.5", "font-weight": "700",
          "font-family": "system-ui, sans-serif", fill: "#8a5a12",
        }, "LARGEST GAP"));
      }
    });

    /* Depth markers */
    ["TOP", "MID", "BASE"].forEach((label, index) => {
      const y = grain.y + (grain.height * index) / 2;
      svg.appendChild(
        node("text", {
          x: box.x - 13,
          y: y + 4,
          "text-anchor": "end",
          "font-size": "11",
          "font-weight": "700",
          "font-family": "system-ui, sans-serif",
          fill: "#65766c",
        }, label)
      );
    });

    container.innerHTML = "";
    container.appendChild(svg);

    const note = document.createElement("div");
    note.className = "profile-legend";
    const updated = opts.updatedAt ? new Date(opts.updatedAt).toLocaleTimeString() : "waiting for first sample";
    note.textContent = `Updated ${updated} · missing DS18B20 values use the internal DHT11 reading unchanged; estimates are not grain measurements. Color scale is environmental context only.`;
    container.appendChild(note);
  }

  global.GrainSafeHeatmap = { render, legend, profile };
})(window);
