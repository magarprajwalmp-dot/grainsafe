/* ==========================================================================
   GRAINSAFE — fan.js
   Fan command panel, interlock table, activity timeline and event table.
   Everything here describes the COMMANDED state.
   ========================================================================== */
(function (global) {
  "use strict";

  // Temporary evaluation display based on the operator's physical observation.
  // The device-reported command remains separately visible and unchanged.
  const OPERATOR_REPORTED_FAN_STATE = "ON";

  function duration(seconds) {
    if (seconds === null || seconds === undefined) return "—";
    const total = Math.max(0, Math.round(seconds));
    if (total < 60) return `${total} s`;
    const minutes = Math.floor(total / 60);
    const rest = total % 60;
    if (minutes < 60) return `${minutes} min ${String(rest).padStart(2, "0")} s`;
    const hours = Math.floor(minutes / 60);
    return `${hours} h ${String(minutes % 60).padStart(2, "0")} min`;
  }

  function formatTime(iso) {
    if (!iso) return "—";
    return new Date(iso).toLocaleString(undefined, {
      month: "short",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    });
  }

  function num(value, digits) {
    return Number.isFinite(value) ? value.toFixed(digits) : "—";
  }

  function text(id, value) {
    const node = document.getElementById(id);
    if (node) node.textContent = value;
  }

  function renderOverview(container, fan) {
    if (!container) return;
    if (!fan) {
      container.innerHTML = '<p class="empty">No fan activity recorded yet.</p>';
      return;
    }
    const state = fan.commanded_state || "UNKNOWN";
    const rows = [
      ["Mode", fan.mode || "AUTO"],
      ["Physical observation", OPERATOR_REPORTED_FAN_STATE],
      ["ESP32 command", state],
      ["Reason", fan.reason || "—"],
      ["Current runtime", duration(fan.current_runtime_s)],
      ["Cycles recorded", fan.cycles === undefined ? "0" : String(fan.cycles)],
    ];
    container.innerHTML = "";
    const dl = document.createElement("dl");
    dl.className = "kv";
    rows.forEach((pair) => {
      const dt = document.createElement("dt");
      dt.textContent = pair[0];
      const dd = document.createElement("dd");
      dd.textContent = pair[1];
      dl.appendChild(dt);
      dl.appendChild(dd);
    });
    container.appendChild(dl);

    const note = document.createElement("p");
    note.className = "panel-foot";
    note.textContent =
      "Physical ON is operator-reported for this evaluation. ESP32 command is shown separately; no tachometer is fitted.";
    container.appendChild(note);
  }

  function renderPanel(fan) {
    if (!fan) return;

    const commandState = fan.commanded_state || "UNKNOWN";
    const state = OPERATOR_REPORTED_FAN_STATE;
    const blockType = fan.block_type || "idle";
    const panel = document.querySelector(".panel-fan");
    if (panel) {
      panel.dataset.state =
        state === "ON" ? "on" : blockType === "sensor_lockout" ? "locked" : blockType === "blocked" ? "blocked" : "off";
    }

    text("fan-big-state", state);
    text("fan-big-reason", `Physically observed ON · ESP32 command ${commandState} · ${fan.reason || "No decision recorded yet."}`);
    text("fan-runtime", duration(fan.current_runtime_s));
    text("fan-total", duration(fan.total_runtime_s ?? fan.total_runtime_today_s));
    text("fan-cycles", String(fan.cycles === undefined ? 0 : fan.cycles));
    text("fan-last-off", fan.last_shutdown_reason || "No shutdown recorded");
    text("fan-mode-tag", fan.mode || "AUTO");

    const lamp = document.getElementById("fan-lamp");
    if (lamp) {
      lamp.dataset.state =
        state === "ON" ? "on" : blockType === "sensor_lockout" ? "locked" : blockType === "blocked" ? "blocked" : "off";
    }

    const conditions = fan.conditions || {};
    text(
      "cond-internal",
      conditions.internal_temp !== undefined && conditions.internal_temp !== null
        ? `${num(conditions.internal_temp, 2)} °C · ${num(conditions.internal_rh, 1)} %RH`
        : "—"
    );
    text(
      "cond-external",
      conditions.external_temp !== undefined && conditions.external_temp !== null
        ? `${num(conditions.external_temp, 1)} °C · ${num(conditions.external_rh, 1)} %RH`
        : "—"
    );
    text(
      "cond-ah",
      conditions.ah_internal_g_m3 !== undefined
        ? `${num(conditions.ah_internal_g_m3, 1)} → ${num(conditions.ah_external_g_m3, 1)} g/m³`
        : "—"
    );
    text(
      "cond-dew",
      conditions.dew_point_external_c !== undefined
        ? `${num(conditions.dew_point_external_c, 1)} °C vs ${num(conditions.coldest_grain_c, 1)} °C`
        : "—"
    );
    text("cond-need", conditions.need_ventilation ? "Yes" : "No");
    text("cond-suitable", conditions.data_ok === false ? "Unknown · sensor lockout" : conditions.external_air_suitable ? "Suitable" : "Unsuitable");
    text("cond-block", conditions.block_reason || "None — external air passes both checks");
  }

  function renderAdvisory(fan, advisory) {
    const node = document.getElementById("fan-advisory");
    if (!node) return;
    if (advisory && advisory.description) {
      node.textContent =
        "Backend advisory (read-only): " +
        advisory.description +
        " The ESP32 makes the actual decision locally.";
    } else if (fan) {
      node.textContent = fan.disclaimer || "";
    }
  }

  function renderTimeline(container, detailEl, timeline) {
    if (!container) return;
    container.innerHTML = "";
    if (!timeline || !timeline.length) {
      const empty = document.createElement("div");
      empty.className = "tl-empty";
      empty.textContent =
        "No ON/OFF transitions recorded yet. The fan starts OFF and only logs changes.";
      container.appendChild(empty);
      return;
    }

    timeline.forEach((segment) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "tl-segment";
      button.dataset.state = segment.state === "running" ? "running" : "stopped";
      if (segment.locked_out) button.dataset.state = "locked";
      button.style.flexGrow = String(Math.max(segment.duration_s || 60, 60));
      button.style.flexBasis = "0";
      button.title = `${segment.event} · ${formatTime(segment.timestamp)}\n${segment.reason || ""}`;
      button.setAttribute(
        "aria-label",
        `Fan ${segment.event} at ${formatTime(segment.timestamp)}: ${segment.reason || "no reason recorded"}`
      );
      button.textContent = segment.duration_s && segment.duration_s > 600 ? segment.event : "";
      button.addEventListener("click", () => {
        if (!detailEl) return;
        detailEl.innerHTML = "";
        const strong = document.createElement("strong");
        strong.textContent = `${segment.event} · ${formatTime(segment.timestamp)}`;
        detailEl.appendChild(strong);
        detailEl.appendChild(
          document.createTextNode(
            ` · duration ${duration(segment.duration_s)} · ${segment.mode || "AUTO"} · ${
              segment.reason || "no reason recorded"
            }`
          )
        );
      });
      container.appendChild(button);
    });
  }

  function renderEventsTable(tbody, timeline) {
    if (!tbody) return;
    tbody.innerHTML = "";
    if (!timeline || !timeline.length) {
      const row = document.createElement("tr");
      const cell = document.createElement("td");
      cell.colSpan = 4;
      cell.className = "empty";
      cell.textContent = "No transitions recorded yet.";
      row.appendChild(cell);
      tbody.appendChild(row);
      return;
    }
    timeline
      .slice()
      .reverse()
      .forEach((segment) => {
        const row = document.createElement("tr");
        const time = document.createElement("td");
        time.className = "num";
        time.textContent = formatTime(segment.timestamp);
        row.appendChild(time);

        const command = document.createElement("td");
        const badge = document.createElement("span");
        badge.className = "badge " + (segment.event === "ON" ? "badge-healthy" : "badge-unavailable");
        badge.textContent = segment.event;
        command.appendChild(badge);
        row.appendChild(command);

        const dur = document.createElement("td");
        dur.className = "num";
        dur.textContent = duration(segment.duration_s);
        row.appendChild(dur);

        const reason = document.createElement("td");
        reason.className = "reason-cell";
        reason.textContent = segment.reason || "—";
        row.appendChild(reason);

        tbody.appendChild(row);
      });
  }

  global.GrainSafeFan = {
    renderOverview,
    renderPanel,
    renderAdvisory,
    renderTimeline,
    renderEventsTable,
    duration,
    formatTime,
  };
})(window);
