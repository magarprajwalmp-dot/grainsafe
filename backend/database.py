"""
GRAINSAFE — backend/database.py
==============================================================================
SQLite schema, connections and queries.

Design rules enforced here:
  * Missing measurements are SQL NULL, never 0.
  * Every row records where it came from (live hardware vs simulator) so real
    and simulated data can never be silently mixed.
  * History survives a laptop restart because everything is on disk.
==============================================================================
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator

import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS sensor_readings (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    received_at           TEXT    NOT NULL,
    received_ts           REAL    NOT NULL,
    device_id             TEXT    NOT NULL,
    source                TEXT    NOT NULL CHECK (source IN ('live','simulated')),
    device_uptime_ms      INTEGER,
    firmware_version      TEXT,

    temp_upper            REAL,
    temp_middle           REAL,
    temp_lower            REAL,
    temp_bme680           REAL,
    temp_dht_internal     REAL,
    temp_dht_external     REAL,

    rh_bme680_internal    REAL,
    rh_dht_internal       REAL,
    rh_dht_external       REAL,

    pressure_hpa          REAL,
    gas_resistance_ohms   REAL,
    delta_temperature     REAL,

    risk_status           TEXT,
    risk_reason           TEXT,
    risk_affected         TEXT,
    risk_action           TEXT,

    ai_status             TEXT,
    ai_score              REAL,
    ai_explanation        TEXT,

    fan_commanded_state   TEXT,
    fan_mode              TEXT,
    fan_reason            TEXT,

    distance_cm           REAL,
    fill_percent          REAL,

    payload_issues        TEXT,
    raw_json              TEXT
);

CREATE INDEX IF NOT EXISTS idx_readings_source_ts
    ON sensor_readings (source, received_ts);
CREATE INDEX IF NOT EXISTS idx_readings_ts
    ON sensor_readings (received_ts);

CREATE TABLE IF NOT EXISTS sensor_health_events (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    received_at    TEXT    NOT NULL,
    received_ts    REAL    NOT NULL,
    device_id      TEXT    NOT NULL,
    source         TEXT    NOT NULL,
    sensor_id      TEXT    NOT NULL,
    sensor_label   TEXT,
    state          TEXT    NOT NULL,
    reason         TEXT,
    value          REAL,
    reading_id     INTEGER REFERENCES sensor_readings (id)
);

CREATE INDEX IF NOT EXISTS idx_health_source_ts
    ON sensor_health_events (source, received_ts);

CREATE TABLE IF NOT EXISTS risk_alerts (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at        TEXT    NOT NULL,
    created_ts        REAL    NOT NULL,
    device_id         TEXT    NOT NULL,
    source            TEXT    NOT NULL,
    status            TEXT    NOT NULL,
    previous_status   TEXT,
    severity          TEXT    NOT NULL,
    affected          TEXT,
    reason            TEXT,
    action            TEXT,
    resolved_at       TEXT,
    resolved_ts       REAL,
    is_active         INTEGER NOT NULL DEFAULT 1,
    reading_id        INTEGER REFERENCES sensor_readings (id)
);

CREATE INDEX IF NOT EXISTS idx_alerts_active
    ON risk_alerts (source, is_active, created_ts);

CREATE TABLE IF NOT EXISTS fan_events (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    received_at    TEXT    NOT NULL,
    received_ts    REAL    NOT NULL,
    device_id      TEXT    NOT NULL,
    source         TEXT    NOT NULL,
    event          TEXT    NOT NULL CHECK (event IN ('ON','OFF')),
    mode           TEXT,
    reason         TEXT,
    runtime_s      INTEGER,
    total_runtime_s INTEGER,
    cycles         INTEGER,
    locked_out     INTEGER NOT NULL DEFAULT 0,
    reading_id     INTEGER REFERENCES sensor_readings (id)
);

CREATE INDEX IF NOT EXISTS idx_fan_source_ts
    ON fan_events (source, received_ts);

CREATE TABLE IF NOT EXISTS fan_control_state (
    device_id TEXT PRIMARY KEY,
    requested_mode TEXT NOT NULL DEFAULT 'AUTO',
    requested_state TEXT NOT NULL DEFAULT 'OFF',
    updated_at TEXT NOT NULL,
    updated_ts REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS fan_control_commands (
    command_id TEXT PRIMARY KEY,
    device_id TEXT NOT NULL,
    mode TEXT NOT NULL CHECK (mode IN ('AUTO','MANUAL','OFF')),
    requested_state TEXT NOT NULL CHECK (requested_state IN ('ON','OFF')),
    created_at TEXT NOT NULL,
    created_ts REAL NOT NULL,
    expires_at TEXT NOT NULL,
    expires_ts REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'PENDING',
    ack_at TEXT,
    ack_ts REAL,
    ack_state TEXT,
    ack_mode TEXT,
    reason TEXT NOT NULL DEFAULT '',
    origin TEXT NOT NULL DEFAULT 'dashboard'
);
CREATE INDEX IF NOT EXISTS idx_fan_command_pending
    ON fan_control_commands (device_id, status, created_ts);

CREATE TABLE IF NOT EXISTS fan_control_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    command_id TEXT,
    device_id TEXT NOT NULL,
    event TEXT NOT NULL,
    mode TEXT,
    requested_state TEXT,
    acknowledged_state TEXT,
    actual_state TEXT,
    reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    created_ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_fan_control_events_ts
    ON fan_control_events (created_ts DESC);

CREATE TABLE IF NOT EXISTS device_status (
    device_id         TEXT PRIMARY KEY,
    last_seen_at      TEXT NOT NULL,
    last_seen_ts      REAL NOT NULL,
    source            TEXT,
    uptime_ms         INTEGER,
    firmware_version  TEXT,
    remote_addr       TEXT,
    readings_count    INTEGER NOT NULL DEFAULT 0
);
"""


# ---------------------------------------------------------------------------
# Connections
# ---------------------------------------------------------------------------
def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def get_connection(db_path: str | Path) -> Iterator[sqlite3.Connection]:
    """Yield a connection with row access by name and a committed transaction."""
    conn = sqlite3.connect(str(db_path), timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: str | Path | None = None) -> Path:
    """Create the database file and schema if needed. Safe to call repeatedly."""
    path = Path(db_path or config.DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    with get_connection(path) as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
    return path


# ---------------------------------------------------------------------------
# Writes
# ---------------------------------------------------------------------------
READING_COLUMNS = (
    "received_at",
    "received_ts",
    "device_id",
    "source",
    "device_uptime_ms",
    "firmware_version",
    "temp_upper",
    "temp_middle",
    "temp_lower",
    "temp_bme680",
    "temp_dht_internal",
    "temp_dht_external",
    "rh_bme680_internal",
    "rh_dht_internal",
    "rh_dht_external",
    "pressure_hpa",
    "gas_resistance_ohms",
    "delta_temperature",
    "risk_status",
    "risk_reason",
    "risk_affected",
    "risk_action",
    "ai_status",
    "ai_score",
    "ai_explanation",
    "fan_commanded_state",
    "fan_mode",
    "fan_reason",
    "distance_cm",
    "fill_percent",
    "payload_issues",
    "raw_json",
)


def insert_reading(db_path: str | Path, record: dict[str, Any]) -> int:
    columns = [c for c in READING_COLUMNS if c in record]
    placeholders = ", ".join("?" for _ in columns)
    sql = (
        f"INSERT INTO sensor_readings ({', '.join(columns)}) VALUES ({placeholders})"
    )
    with get_connection(db_path) as conn:
        cur = conn.execute(sql, [record[c] for c in columns])
        return int(cur.lastrowid)


def insert_health_events(
    db_path: str | Path, events: Iterable[dict[str, Any]]
) -> int:
    rows = list(events)
    if not rows:
        return 0
    with get_connection(db_path) as conn:
        conn.executemany(
            """
            INSERT INTO sensor_health_events
                (received_at, received_ts, device_id, source, sensor_id,
                 sensor_label, state, reason, value, reading_id)
            VALUES (:received_at, :received_ts, :device_id, :source, :sensor_id,
                    :sensor_label, :state, :reason, :value, :reading_id)
            """,
            rows,
        )
    return len(rows)


def insert_fan_event(db_path: str | Path, event: dict[str, Any]) -> int:
    with get_connection(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO fan_events
                (received_at, received_ts, device_id, source, event, mode, reason,
                 runtime_s, total_runtime_s, cycles, locked_out, reading_id)
            VALUES (:received_at, :received_ts, :device_id, :source, :event, :mode,
                    :reason, :runtime_s, :total_runtime_s, :cycles, :locked_out,
                    :reading_id)
            """,
            event,
        )
        return int(cur.lastrowid)


def create_fan_command(db_path: str | Path, command: dict[str, Any]) -> None:
    with get_connection(db_path) as conn:
        conn.execute("""INSERT INTO fan_control_commands
            (command_id,device_id,mode,requested_state,created_at,created_ts,
             expires_at,expires_ts,status,reason,origin)
            VALUES (:command_id,:device_id,:mode,:requested_state,:created_at,
             :created_ts,:expires_at,:expires_ts,'PENDING',:reason,:origin)""", command)
        conn.execute("""INSERT INTO fan_control_state
            (device_id,requested_mode,requested_state,updated_at,updated_ts)
            VALUES (:device_id,:mode,:requested_state,:created_at,:created_ts)
            ON CONFLICT(device_id) DO UPDATE SET requested_mode=excluded.requested_mode,
             requested_state=excluded.requested_state,updated_at=excluded.updated_at,
             updated_ts=excluded.updated_ts""", command)
        conn.execute("""INSERT INTO fan_control_events
            (command_id,device_id,event,mode,requested_state,reason,created_at,created_ts)
            VALUES (:command_id,:device_id,'REQUESTED',:mode,:requested_state,
             :reason,:created_at,:created_ts)""", command)


def claim_fan_command(db_path: str | Path, device_id: str, now_ts: float) -> dict | None:
    """Return a pending command once; expire stale items before claiming."""
    with get_connection(db_path) as conn:
        expired = conn.execute("""SELECT command_id,mode,requested_state FROM fan_control_commands
            WHERE device_id=? AND status IN ('PENDING','DELIVERED') AND expires_ts<=?""",
            (device_id, now_ts)).fetchall()
        if expired:
            now = datetime.fromtimestamp(now_ts, timezone.utc)
            for item in expired:
                conn.execute("UPDATE fan_control_commands SET status='EXPIRED' WHERE command_id=?", (item["command_id"],))
                conn.execute("""INSERT INTO fan_control_events
                    (command_id,device_id,event,mode,requested_state,reason,created_at,created_ts)
                    VALUES (?,?,'EXPIRED',?,?, 'Command expired before device execution.',?,?)""",
                    (item["command_id"], device_id, item["mode"], item["requested_state"],
                     now.isoformat(timespec="seconds"), now_ts))
        row = conn.execute("""SELECT * FROM fan_control_commands
            WHERE device_id=? AND status IN ('PENDING','DELIVERED') AND expires_ts>? ORDER BY created_ts
            LIMIT 1""", (device_id, now_ts)).fetchone()
        if not row:
            return None
        conn.execute("UPDATE fan_control_commands SET status='DELIVERED' WHERE command_id=? AND status IN ('PENDING','DELIVERED')", (row['command_id'],))
        command = row_to_dict(row)
        command["status"] = "DELIVERED"
        return command


def acknowledge_fan_command(db_path: str | Path, command_id: str, device_id: str,
                            status: str, mode: str, commanded_state: str,
                            reason: str, at: str, ts: float) -> bool:
    with get_connection(db_path) as conn:
        cur = conn.execute("""UPDATE fan_control_commands SET status=?,ack_at=?,ack_ts=?,
            ack_state=?,ack_mode=?,reason=? WHERE command_id=? AND device_id=?
            AND status IN ('PENDING','DELIVERED')""",
            (status,at,ts,commanded_state,mode,reason,command_id,device_id))
        if cur.rowcount:
            conn.execute("""INSERT INTO fan_control_events
                (command_id,device_id,event,mode,requested_state,acknowledged_state,
                 actual_state,reason,created_at,created_ts)
                SELECT command_id,device_id,?,mode,requested_state,?,NULL,?,?,?
                FROM fan_control_commands WHERE command_id=?""",
                ('ACKNOWLEDGED' if status == 'ACKED' else 'REJECTED',commanded_state,
                 reason,at,ts,command_id))
            return True
        existing = conn.execute("""SELECT status,ack_state,ack_mode FROM fan_control_commands
            WHERE command_id=? AND device_id=?""", (command_id, device_id)).fetchone()
        if existing and existing["status"] == status and existing["ack_state"] == commanded_state and existing["ack_mode"] == mode:
            return True
        return False


def upsert_device_status(db_path: str | Path, status: dict[str, Any]) -> None:
    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO device_status
                (device_id, last_seen_at, last_seen_ts, source, uptime_ms,
                 firmware_version, remote_addr, readings_count)
            VALUES (:device_id, :last_seen_at, :last_seen_ts, :source, :uptime_ms,
                    :firmware_version, :remote_addr, 1)
            ON CONFLICT(device_id) DO UPDATE SET
                last_seen_at = excluded.last_seen_at,
                last_seen_ts = excluded.last_seen_ts,
                source = excluded.source,
                uptime_ms = excluded.uptime_ms,
                firmware_version = COALESCE(excluded.firmware_version, firmware_version),
                remote_addr = COALESCE(excluded.remote_addr, remote_addr),
                readings_count = readings_count + 1
            """,
            status,
        )


# ---------------------------------------------------------------------------
# Alerts
# ---------------------------------------------------------------------------
SEVERITY_BY_STATUS = {
    "NORMAL": "info",
    "WATCH": "notice",
    "ELEVATED": "warning",
    "CRITICAL": "critical",
    "SENSOR_FAULT": "critical",
    "INSUFFICIENT_DATA": "info",
}
_ALERTABLE = {"WATCH", "ELEVATED", "CRITICAL", "SENSOR_FAULT"}


def sync_risk_alerts(
    db_path: str | Path,
    *,
    source: str,
    device_id: str,
    status: str,
    previous_status: str | None,
    reason: str,
    action: str,
    affected: str,
    reading_id: int,
    moment: datetime,
) -> dict[str, Any] | None:
    """Open or resolve alerts so the alert table always reflects the risk state.

    An alert is opened when the status enters WATCH/ELEVATED/CRITICAL/FAULT and
    resolved when the status returns to NORMAL or INSUFFICIENT_DATA.
    """
    opened = None
    with get_connection(db_path) as conn:
        active = conn.execute(
            "SELECT id FROM risk_alerts WHERE source = ? AND is_active = 1",
            (source,),
        ).fetchall()

        if status in _ALERTABLE:
            if active and previous_status == status:
                return None  # already logged for this condition
            for row in active:
                conn.execute(
                    "UPDATE risk_alerts SET is_active = 0, resolved_at = ?, resolved_ts = ? "
                    "WHERE id = ?",
                    (iso(moment), moment.timestamp(), row["id"]),
                )
            cur = conn.execute(
                """
                INSERT INTO risk_alerts
                    (created_at, created_ts, device_id, source, status,
                     previous_status, severity, affected, reason, action,
                     is_active, reading_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (
                    iso(moment),
                    moment.timestamp(),
                    device_id,
                    source,
                    status,
                    previous_status,
                    SEVERITY_BY_STATUS.get(status, "warning"),
                    affected,
                    reason,
                    action,
                    reading_id,
                ),
            )
            opened = {"id": int(cur.lastrowid), "status": status, "reason": reason}
        else:
            for row in active:
                conn.execute(
                    "UPDATE risk_alerts SET is_active = 0, resolved_at = ?, resolved_ts = ? "
                    "WHERE id = ?",
                    (iso(moment), moment.timestamp(), row["id"]),
                )
    return opened


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------
def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {k: row[k] for k in row.keys()}


def latest_reading(db_path: str | Path, source: str | None = None) -> dict | None:
    sql = "SELECT * FROM sensor_readings"
    params: tuple = ()
    if source:
        sql += " WHERE source = ?"
        params = (source,)
    sql += " ORDER BY received_ts DESC, id DESC LIMIT 1"
    with get_connection(db_path) as conn:
        return row_to_dict(conn.execute(sql, params).fetchone())


def previous_reading(
    db_path: str | Path, source: str, before_ts: float
) -> dict | None:
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM sensor_readings WHERE source = ? AND received_ts < ? "
            "ORDER BY received_ts DESC LIMIT 1",
            (source, before_ts),
        ).fetchone()
    return row_to_dict(row)


def history(
    db_path: str | Path,
    *,
    source: str | None = None,
    hours: float | None = None,
    limit: int = config.HISTORY_DEFAULT_LIMIT,
    ascending: bool = True,
) -> list[dict]:
    limit = max(1, min(int(limit), config.HISTORY_MAX_LIMIT))
    sql = "SELECT * FROM sensor_readings WHERE 1 = 1"
    params: list[Any] = []
    if source:
        sql += " AND source = ?"
        params.append(source)
    if hours is not None:
        cutoff = (utc_now() - timedelta(hours=float(hours))).timestamp()
        sql += " AND received_ts >= ?"
        params.append(cutoff)
    sql += " ORDER BY received_ts DESC LIMIT ?"
    params.append(limit)
    with get_connection(db_path) as conn:
        rows = [row_to_dict(r) for r in conn.execute(sql, params).fetchall()]
    rows = [r for r in rows if r is not None]
    return list(reversed(rows)) if ascending else rows


def recent_rows(
    db_path: str | Path, *, source: str, count: int
) -> list[dict]:
    rows = history(db_path, source=source, limit=count)
    return rows


def latest_health_states(db_path: str | Path, source: str) -> dict[str, dict]:
    """Most recent health event per sensor for one source."""
    with get_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT h.* FROM sensor_health_events h
            JOIN (
                SELECT sensor_id, MAX(id) AS max_id
                FROM sensor_health_events
                WHERE source = ?
                GROUP BY sensor_id
            ) latest ON latest.max_id = h.id
            """,
            (source,),
        ).fetchall()
    return {r["sensor_id"]: row_to_dict(r) for r in rows}


def health_events(db_path: str | Path, source: str, limit: int = 50) -> list[dict]:
    with get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM sensor_health_events WHERE source = ? "
            "ORDER BY received_ts DESC LIMIT ?",
            (source, max(1, min(int(limit), 500))),
        ).fetchall()
    return [row_to_dict(r) for r in rows if r]


def health_events_for_interval(
    db_path: str | Path, source: str, start_ts: float, end_ts: float
) -> list[dict]:
    """Return the last pre-window state per sensor plus transitions in a window."""
    with get_connection(db_path) as conn:
        prior = conn.execute(
            """
            SELECT h.* FROM sensor_health_events h
            JOIN (
                SELECT sensor_id, MAX(id) AS max_id
                FROM sensor_health_events
                WHERE source = ? AND received_ts < ?
                GROUP BY sensor_id
            ) latest ON latest.max_id = h.id
            ORDER BY h.received_ts, h.id
            """,
            (source, start_ts),
        ).fetchall()
        events = conn.execute(
            """
            SELECT * FROM sensor_health_events
            WHERE source = ? AND received_ts >= ? AND received_ts <= ?
            ORDER BY received_ts, id
            """,
            (source, start_ts, end_ts),
        ).fetchall()
    return [row_to_dict(row) for row in (*prior, *events) if row]


def alerts(
    db_path: str | Path, source: str, limit: int = 50, active_only: bool = False
) -> list[dict]:
    sql = "SELECT * FROM risk_alerts WHERE source = ?"
    params: list[Any] = [source]
    if active_only:
        sql += " AND is_active = 1"
    sql += " ORDER BY created_ts DESC LIMIT ?"
    params.append(max(1, min(int(limit), 500)))
    with get_connection(db_path) as conn:
        rows = conn.execute(sql, params).fetchall()
    return [row_to_dict(r) for r in rows if r]


def fan_events(
    db_path: str | Path, source: str, limit: int = 100, hours: float | None = None
) -> list[dict]:
    sql = "SELECT * FROM fan_events WHERE source = ?"
    params: list[Any] = [source]
    if hours is not None:
        sql += " AND received_ts >= ?"
        params.append((utc_now() - timedelta(hours=float(hours))).timestamp())
    sql += " ORDER BY received_ts DESC, id DESC LIMIT ?"
    params.append(max(1, min(int(limit), 500)))
    with get_connection(db_path) as conn:
        rows = conn.execute(sql, params).fetchall()
    return [row_to_dict(r) for r in rows if r]


def ai_anomaly_rows(db_path: str | Path, source: str, limit: int = 20) -> list[dict]:
    """Readings flagged as unusual by a ready anomaly model."""
    with get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT id, received_at, received_ts, ai_score, ai_explanation "
            "FROM sensor_readings WHERE source = ? AND ai_status = 'ready' "
            "AND ai_score > 0 ORDER BY received_ts DESC LIMIT ?",
            (source, max(1, min(int(limit), 200))),
        ).fetchall()
    return [row_to_dict(r) for r in rows if r]


def fan_runtime_today(db_path: str | Path, source: str) -> int:
    """Sum of commanded ON runtime recorded today (seconds)."""
    start = utc_now().replace(hour=0, minute=0, second=0, microsecond=0)
    with get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT received_ts, event, runtime_s FROM fan_events "
            "WHERE source = ? AND received_ts >= ? ORDER BY received_ts",
            (source, start.timestamp()),
        ).fetchall()

    total = 0
    last_on_ts: float | None = None
    for row in rows:
        if row["event"] == "ON":
            last_on_ts = row["received_ts"]
        elif row["event"] == "OFF" and last_on_ts is not None:
            total += int(max(0.0, row["received_ts"] - last_on_ts))
            last_on_ts = None
    if last_on_ts is not None:
        total += int(max(0.0, utc_now().timestamp() - last_on_ts))
    return total


def device_status(db_path: str | Path) -> dict | None:
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM device_status ORDER BY last_seen_ts DESC LIMIT 1"
        ).fetchone()
    return row_to_dict(row)


def count_readings(db_path: str | Path, source: str | None = None) -> int:
    sql = "SELECT COUNT(*) AS n FROM sensor_readings"
    params: tuple = ()
    if source:
        sql += " WHERE source = ?"
        params = (source,)
    with get_connection(db_path) as conn:
        return int(conn.execute(sql, params).fetchone()["n"])


def purge_source(db_path: str | Path, source: str) -> int:
    """Delete every row belonging to one source (used by 'reset simulated data')."""
    deleted = 0
    with get_connection(db_path) as conn:
        for table in ("sensor_health_events", "risk_alerts", "fan_events", "sensor_readings"):
            cur = conn.execute(f"DELETE FROM {table} WHERE source = ?", (source,))
            deleted += cur.rowcount
    return deleted


def export_rows(db_path: str | Path, source: str | None, limit: int) -> list[dict]:
    rows = history(db_path, source=source, limit=limit, ascending=True)
    return rows


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def issues_to_text(issues: list[str]) -> str:
    return json.dumps(issues) if issues else ""
