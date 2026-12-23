"""Leitungsmonitor — Continuous DS-Lite & ISP line quality monitor.

Periodically probes five network paths in parallel (local router ICMP, IPv4 ICMP,
IPv6 ICMP, and two direct DNS AAAA lookups for the DS-Lite AFTR hostname), stores
compact time-series samples in SQLite (WAL mode), and serves a zero-dependency
web dashboard, CSV export, Prometheus `/metrics`, and optional webhook alerts.
"""

from __future__ import annotations

import csv
import errno
import gzip
import io
import ipaddress
import json
import os
import re
import signal
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Thread
from typing import Any, Sequence
from urllib.parse import parse_qs, urlsplit

# ---------------------------------------------------------------------------
# Configuration & Validation
# ---------------------------------------------------------------------------

env = os.getenv

PING_COUNT = 3
COMMAND_TIMEOUT_SECONDS = 5.0
ALLOWED_HOURS = frozenset({1, 6, 24, 168, 720})

# RFC 1123 hostname validation (1..253 chars, labels 1..63 chars, no leading '-').
_HOSTNAME_RE = re.compile(
    r"^(?=.{1,253}$)[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?"
    r"(?:\.[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?)*$"
)

# Errno values indicating missing local route or disabled IPv6 stack (not a tool crash).
_NO_ROUTE_ERRNOS = frozenset({
    errno.ENETUNREACH,
    errno.EHOSTUNREACH,
    errno.EADDRNOTAVAIL,
    errno.EAFNOSUPPORT,
    errno.ENETDOWN,
})

# Statuses representing local container/host measurement limitations rather than ISP faults.
_UNMEASURABLE_STATUSES = frozenset({"Keine Route", "Messfehler"})

# Formula prefixes that spreadsheet apps (Excel, LibreOffice, Numbers) execute on open.
_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

# Force English CLI output across locales so regex parsers work reliably everywhere.
SUBPROCESS_ENV = {**os.environ, "LC_ALL": "C"}


def _env_int(name: str, default: int, minimum: int, maximum: int | None = None) -> int:
    """Parse an integer environment variable and clamp/validate bounds."""
    raw = (env(name) or str(default)).strip()
    try:
        val = int(raw)
    except ValueError as exc:
        raise ValueError(f"Environment variable {name} must be an integer, got {raw!r}") from exc
    if maximum is not None and val > maximum:
        raise ValueError(f"Environment variable {name} must be <= {maximum}, got {val}")
    return max(minimum, val)


def _validate_ip(raw: str, name: str) -> str:
    """Validate and normalize an IPv4 or IPv6 literal address."""
    try:
        return str(ipaddress.ip_address(raw.strip()))
    except ValueError as exc:
        raise ValueError(f"Invalid IP address for {name}: {raw!r}") from exc


def _validate_hostname(raw: str, name: str = "AFTR") -> str:
    """Validate an RFC 1123 DNS hostname (prevents CLI flag injection in dig)."""
    cleaned = raw.strip().rstrip(".")
    if not _HOSTNAME_RE.fullmatch(cleaned):
        raise ValueError(f"Invalid hostname for {name}: {raw!r}")
    return cleaned


def _validate_webhook_url(raw: str, name: str = "ALERT_URL") -> str:
    """Validate an optional HTTP(S) webhook URL (blocks file:// and malformed schemes)."""
    cleaned = raw.strip()
    if not cleaned:
        return ""
    parsed = urlsplit(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"Invalid HTTP(S) webhook URL for {name}: {raw!r}")
    return cleaned


DB = (env("DB") or "monitor.db").strip()
BIND = (env("BIND") or "127.0.0.1").strip()
PORT = _env_int("PORT", 8787, minimum=1, maximum=65535)
STEP = _env_int("INTERVAL", 15, minimum=10)
DAYS = _env_int("DAYS", 30, minimum=1)
LOG_HTTP = (env("LOG_HTTP") or "").strip().lower() in ("1", "true", "yes")
HOST = _validate_hostname(env("AFTR", "b-vulk.bsr.telefonica.de"), "AFTR")

ALERT_URL = _validate_webhook_url(env("ALERT_URL", ""), "ALERT_URL")
ALERT_THRESHOLD = _env_int("ALERT_THRESHOLD", 3, minimum=1)
ALERT_COOLDOWN = _env_int("ALERT_COOLDOWN", 300, minimum=0)

TARGETS = [
    _validate_ip(env("ROUTER", "10.10.10.1"), "ROUTER"),
    _validate_ip(env("PING4", "1.1.1.1"), "PING4"),
    _validate_ip(env("PING6", "2606:4700:4700::1111"), "PING6"),
    _validate_ip(env("DNS1", "2a01:c30::531"), "DNS1"),
    _validate_ip(env("DNS2", "2a01:c30::530"), "DNS2"),
]
LABELS = ["FRITZ!Box", "Internet IPv4", "Internet IPv6", "AFTR · DNS 1", "AFTR · DNS 2"]

PAGE = Path(__file__).with_name("index.html")

# Unix epoch timestamp (seconds) of the latest persisted measurement round.
# Remains 0 until the first round completes so /health signals readiness accurately.
last = 0

# Latest in-memory measurement array for zero-DB-query Prometheus `/metrics` scraping.
_last_values: list[list[Any]] | None = None

# Unix epoch timestamp when target configuration changed over an existing non-empty DB.
_config_changed_at = 0

# Simple mtime-keyed cache for index.html: avoids disk I/O on repeat visits while
# hot-reloading automatically whenever index.html is edited during development.
_page_cache: tuple[int, int, bytes] | None = None


def _current_config_json() -> str:
    """Return a canonical JSON fingerprint of active probe targets and AFTR hostname."""
    return json.dumps({"targets": TARGETS, "host": HOST}, separators=(",", ":"))


# ---------------------------------------------------------------------------
# Subprocess & Network Probing
# ---------------------------------------------------------------------------

def _to_text(data: bytes | str | None) -> str:
    """Safely normalize subprocess output (bytes, str, or None) to str."""
    if data is None:
        return ""
    return data.decode("utf-8", errors="replace") if isinstance(data, bytes) else data


def command(args: Sequence[str], timeout: float = COMMAND_TIMEOUT_SECONDS) -> str:
    """Execute a CLI probe without a shell and return combined stdout + stderr.

    If the command exceeds `timeout`, SIGINT is sent before SIGKILL so tools like
    ping/ping6 flush any already-received packet lines instead of losing buffered I/O.
    """
    try:
        with subprocess.Popen(
            args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            env=SUBPROCESS_ENV,
        ) as proc:
            try:
                out, err = proc.communicate(timeout=timeout)
                return _to_text(out) + _to_text(err)
            except subprocess.TimeoutExpired:
                # Let ping/ping6 catch SIGINT to flush partial replies before hard kill.
                try:
                    proc.send_signal(signal.SIGINT)
                    out, err = proc.communicate(timeout=0.3)
                except (subprocess.TimeoutExpired, OSError):
                    proc.kill()
                    out, err = proc.communicate()
                return _to_text(out) + _to_text(err) + " timeout"
    except OSError as exc:
        return str(exc)


def issue(out: str) -> str:
    """Classify failed probe output into tool error, missing local route, or timeout."""
    if re.search(
        r"not permitted|permission denied|no such file|"
        r"invalid option|illegal option|usage:|nodename nor servname|"
        r"unknown host|protocol not supported",
        out,
        re.I,
    ):
        return "Messfehler"
    if re.search(
        r"no route|network is unreachable|network unreachable|network is down|"
        r"cannot assign requested address|address family not supported",
        out,
        re.I,
    ):
        return "Keine Route"
    return "Timeout"


def result(
    status: str,
    ms: float | int | None = None,
    loss: int | None = None,
    answer: str = "",
) -> list[Any]:
    """Build a compact 4-element sample tuple: [status, latency_ms, loss_pct, dns_answer]."""
    return [status, ms, loss, answer]


def _ping_args(ip: str, platform: str | None = None) -> list[str]:
    """Build platform-appropriate ping CLI arguments for IPv4 or IPv6.

    Note on macOS (darwin):
    - IPv4 `ping` accepts `-W <ms>` (per-packet wait time in milliseconds).
    - BSD `ping6` does NOT have a `-W <timeout>` option (`-W` is a boolean flag for
      ICMPv6 Node Information queries, causing the next token to be parsed as a hop!).
      Timeouts for macOS `ping6` are enforced via `command()`'s SIGINT timeout.
    """
    plat = sys.platform if platform is None else platform
    if plat == "darwin":
        if ":" in ip:
            return ["ping6", "-n", "-c", str(PING_COUNT), "-i", "0.5", ip]
        return ["ping", "-n", "-c", str(PING_COUNT), "-i", "0.5", "-W", "1500", ip]
    return ["ping", "-n", "-c", str(PING_COUNT), "-i", "0.5", "-W", "2", ip]


def ping(ip: str) -> list[Any]:
    """Send 3 ICMP echo requests 0.5s apart and compute mean RTT and packet loss %."""
    out = command(_ping_args(ip))
    # Exclude duplicate echo replies ("(DUP!)") so duplicates cannot mask lost packets.
    reply_lines = [line for line in out.splitlines() if "(DUP!)" not in line]
    times = [
        float(match)
        for line in reply_lines
        for match in re.findall(r"time[=<]([\d.]+)", line)
    ]
    if not times:
        error = issue(out)
        return result(error, None, 100 if error == "Timeout" else None)

    received = min(PING_COUNT, len(times))
    considered = times[:PING_COUNT]
    avg_ms = round(sum(considered) / len(considered), 2)
    loss_pct = round(100 * (PING_COUNT - received) / PING_COUNT)
    return result("OK" if received >= PING_COUNT else "Verlust", avg_ms, loss_pct)


def _normalize_aaaa(matches: Sequence[str]) -> str:
    """Canonicalize, deduplicate, and sort AAAA literals so DNS round-robin order stays stable."""
    normalized: set[str] = set()
    for raw in matches:
        try:
            normalized.add(str(ipaddress.IPv6Address(raw)))
        except ValueError:
            normalized.add(raw.lower())
    return " ".join(sorted(normalized))


def dns(ip: str) -> list[Any]:
    """Query `ip` directly for AAAA records of `HOST` via `dig`."""
    out = command([
        "dig",
        f"@{ip}",
        f"{HOST}.",
        "AAAA",
        "+time=2",
        "+tries=1",
        "+noall",
        "+comments",
        "+answer",
        "+stats",
    ])
    code = re.search(r"status: (\w+)", out)
    # Only extract AAAA records from non-comment answer lines (lines not starting with ';').
    answer_lines = [line for line in out.splitlines() if not line.lstrip().startswith(";")]
    raw_addrs = [
        match
        for line in answer_lines
        for match in re.findall(r"\sAAAA\s+([0-9a-fA-F:.]+)", line)
    ]
    answer = _normalize_aaaa(raw_addrs)
    ms = re.search(r"Query time: (\d+)", out)

    status = code[1] if code else issue(out)
    if status == "NOERROR":
        status = "OK" if answer else "Kein AAAA"
    return result(status, int(ms[1]) if ms else None, None, answer)


def sample(i: int) -> list[Any]:
    """Run probe `i` (0..2 = ICMP ping, 3..4 = DNS AAAA query)."""
    ip = TARGETS[i]
    if ":" in ip:
        # UDP connect() on SOCK_DGRAM sends zero network packets; it asks the OS kernel
        # whether an IPv6 route and source address exist, failing instantaneously in
        # containers/VMs without IPv6 instead of spawning a subprocess that hangs.
        try:
            with socket.socket(socket.AF_INET6, socket.SOCK_DGRAM) as sock:
                sock.connect((ip, 53))
        except PermissionError:
            return result("Messfehler")
        except OSError as exc:
            if exc.errno is None or exc.errno in _NO_ROUTE_ERRNOS:
                return result("Keine Route")
            return result("Messfehler")
    return ping(ip) if i < 3 else dns(ip)


# ---------------------------------------------------------------------------
# Webhook Alerting (Zero-Dependency)
# ---------------------------------------------------------------------------

def _post_webhook(url: str, event_type: str, title: str, message: str, ts: int) -> bool:
    """Deliver a webhook notification (auto-adapting payload for Discord, Slack, ntfy, or JSON)."""
    lower_url = url.lower()
    headers = {"User-Agent": "Leitungsmonitor/1.0"}
    if "discord.com/api/webhooks" in lower_url or "discordapp.com/api/webhooks" in lower_url:
        payload = json.dumps({"content": f"**{title}**\n{message}"}).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    elif "hooks.slack.com/" in lower_url:
        payload = json.dumps({"text": f"*{title}*\n{message}"}).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    elif "ntfy" in lower_url:
        payload = message.encode("utf-8")
        headers["Content-Type"] = "text/plain; charset=utf-8"
        headers["Title"] = title
    else:
        payload = json.dumps(
            {
                "event": event_type,
                "title": title,
                "message": message,
                "timestamp": ts,
                "host": HOST,
                "targets": TARGETS,
            },
            separators=(",", ":"),
        ).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"

    req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return 200 <= resp.status < 300
    except (urllib.error.URLError, OSError, ValueError) as exc:
        print(f"[leitungsmonitor] webhook delivery failed ({event_type}): {exc}", file=sys.stderr)
        return False


class AlertTracker:
    """Stateful consecutive-failure detector with cooldown and offline-outage recovery."""

    def __init__(self, url: str, threshold: int = 3, cooldown: int = 300) -> None:
        self.url = url
        self.threshold = max(1, threshold)
        self.cooldown = max(0, cooldown)
        self.fail_streak = 0
        self.incident_start_ts = 0
        self.in_incident = False
        self.alert_delivered = False
        self.last_alert_ts = 0

    def observe(self, ts: int, values: Sequence[Sequence[Any]]) -> None:
        """Process one round of 5 probe results and dispatch incident/recovery webhooks."""
        if not self.url:
            return

        degraded = [
            f"{LABELS[i]}: {v[0]}" + (f" ({v[2]}%)" if v[2] else "")
            for i, v in enumerate(values)
            if v[0] != "OK" and v[0] not in _UNMEASURABLE_STATUSES
        ]

        if degraded:
            if self.fail_streak == 0:
                self.incident_start_ts = ts
            self.fail_streak += 1
            if self.fail_streak >= self.threshold:
                self.in_incident = True
                cooldown_ok = self.last_alert_ts == 0 or (ts - self.last_alert_ts) >= self.cooldown
                if not self.alert_delivered and cooldown_ok:
                    summary = ", ".join(degraded)
                    title = "Leitungsmonitor · Störung erkannt"
                    msg = f"Seit {self.fail_streak} Messrunden gestört: {summary}"
                    if _post_webhook(self.url, "incident", title, msg, ts):
                        self.alert_delivered = True
                        self.last_alert_ts = ts
        else:
            if self.in_incident:
                duration_s = max(STEP, ts - self.incident_start_ts)
                offline_note = (
                    " (Versand während des Ausfalls war offline blockiert)"
                    if not self.alert_delivered
                    else ""
                )
                title = "Leitungsmonitor · Störung behoben"
                msg = f"Alle messbaren Ziele wieder OK nach ca. {duration_s} s{offline_note}."
                _post_webhook(self.url, "resolved", title, msg, ts)
            self.fail_streak = 0
            self.incident_start_ts = 0
            self.in_incident = False
            self.alert_delivered = False


# ---------------------------------------------------------------------------
# SQLite Persistence, Target-Change Tracking & Querying
# ---------------------------------------------------------------------------

def open_db(db_path: str | None = None) -> sqlite3.Connection:
    """Open a SQLite connection with a busy timeout for safe multi-thread access."""
    target = DB if db_path is None else db_path
    if target != ":memory:" and not target.startswith("file:"):
        Path(target).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target, timeout=10.0)
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def init_db(db_path: str | None = None) -> None:
    """Initialize schema, enable WAL mode, and record target fingerprint changes in `meta`."""
    global _config_changed_at
    target = DB if db_path is None else db_path
    try:
        with closing(open_db(target)) as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
            conn.execute("CREATE TABLE IF NOT EXISTS samples(t INTEGER PRIMARY KEY, v TEXT)")
            conn.execute("CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT)")

            cfg_now = _current_config_json()
            cfg_row = conn.execute("SELECT v FROM meta WHERE k = 'config'").fetchone()
            chg_row = conn.execute("SELECT v FROM meta WHERE k = 'config_changed_at'").fetchone()
            changed_at = int(chg_row[0]) if (chg_row and str(chg_row[0]).isdigit()) else 0

            if cfg_row is None:
                conn.execute("INSERT OR REPLACE INTO meta VALUES ('config', ?)", (cfg_now,))
                conn.execute("INSERT OR REPLACE INTO meta VALUES ('config_changed_at', '0')")
                changed_at = 0
            elif cfg_row[0] != cfg_now:
                max_row = conn.execute("SELECT MAX(t) FROM samples").fetchone()
                latest_ts = int(max_row[0]) if (max_row and max_row[0] is not None) else 0
                if latest_ts > 0:
                    changed_at = max(int(time.time()), latest_ts + 1)
                    conn.execute(
                        "INSERT OR REPLACE INTO meta VALUES ('prev_config', ?)", (cfg_row[0],)
                    )
                    conn.execute("INSERT OR REPLACE INTO meta VALUES ('config', ?)", (cfg_now,))
                    conn.execute(
                        "INSERT OR REPLACE INTO meta VALUES ('config_changed_at', ?)",
                        (str(changed_at),),
                    )
                    print(
                        "[leitungsmonitor] target configuration changed over existing database; "
                        "older rows will be flagged in the dashboard.",
                        file=sys.stderr,
                    )
                else:
                    conn.execute("INSERT OR REPLACE INTO meta VALUES ('config', ?)", (cfg_now,))
                    conn.execute("INSERT OR REPLACE INTO meta VALUES ('config_changed_at', '0')")
                    changed_at = 0

            conn.commit()
            _config_changed_at = changed_at
    except (PermissionError, sqlite3.OperationalError) as exc:
        print(
            f"[leitungsmonitor] cannot write database at {target!r}: {exc}\n"
            "Hint: If upgrading an existing root-owned Docker volume to non-root UID 10001, run:\n"
            "  docker compose run --rm --entrypoint '' -u 0 monitor chown -R 10001:10001 /data",
            file=sys.stderr,
        )
        raise


def collect(stop_event: Event | None = None) -> None:
    """Main measurement loop: sample all 5 targets in parallel every `STEP` seconds."""
    global last, _last_values
    stopper = stop_event or Event()
    alerter = AlertTracker(ALERT_URL, threshold=ALERT_THRESHOLD, cooldown=ALERT_COOLDOWN)
    with ThreadPoolExecutor(len(TARGETS)) as pool, closing(open_db()) as db:
        while not stopper.is_set():
            start = time.monotonic()
            ts = int(time.time())
            try:
                values = list(pool.map(sample, range(len(TARGETS))))
                encoded = json.dumps(values, separators=(",", ":"))
                cutoff = ts - DAYS * 86400
                with db:
                    db.execute("INSERT OR REPLACE INTO samples VALUES (?,?)", (ts, encoded))
                    db.execute("DELETE FROM samples WHERE t < ?", (cutoff,))
                last = ts
                _last_values = values
                alerter.observe(ts, values)
            except Exception as exc:
                # Log transient failures without crashing the daemon; /health turns 503
                # automatically if `last` stops advancing for 3 intervals.
                print(f"[leitungsmonitor] collection error at {ts}: {exc}", file=sys.stderr)
            elapsed = time.monotonic() - start
            stopper.wait(max(0.0, STEP - elapsed))


def rows(hours: int, now: int | None = None) -> list[list[Any]]:
    """Return parsed `[timestamp, values]` rows within the last `hours` hours."""
    current = int(time.time()) if now is None else now
    cutoff = current - hours * 3600
    with closing(open_db()) as db:
        return [
            [t, json.loads(v)]
            for t, v in db.execute(
                "SELECT t, v FROM samples WHERE t >= ? ORDER BY t", (cutoff,)
            )
        ]


def payload_json(hours: int, since: int | None = None, now: int | None = None) -> bytes:
    """Build `/data` JSON payload directly from stored JSON rows without re-parsing.

    Supports optional `since` timestamp for incremental delta polling (transfers ~200 B
    every 15s instead of megabytes on 7-day / 30-day views) while returning `total` so the
    client can verify cache consistency and self-heal if the DB was reset.
    """
    current = int(time.time()) if now is None else now
    cutoff = current - hours * 3600
    config_change_in_window = 0

    with closing(open_db()) as db:
        if since is not None and since >= cutoff:
            raw_rows = db.execute(
                "SELECT t, v FROM samples WHERE t >= ? AND t > ? ORDER BY t",
                (cutoff, since),
            ).fetchall()
            (total,) = db.execute(
                "SELECT COUNT(*) FROM samples WHERE t >= ?", (cutoff,)
            ).fetchone()
        else:
            raw_rows = db.execute(
                "SELECT t, v FROM samples WHERE t >= ? ORDER BY t", (cutoff,)
            ).fetchall()
            total = len(raw_rows)

        if _config_changed_at > cutoff:
            has_old = db.execute(
                "SELECT 1 FROM samples WHERE t >= ? AND t < ? LIMIT 1",
                (cutoff, _config_changed_at),
            ).fetchone()
            if has_old is not None:
                config_change_in_window = _config_changed_at

    rows_fragment = "[" + ",".join(f"[{int(t)},{v}]" for t, v in raw_rows) + "]"
    meta = json.dumps(
        {
            "labels": LABELS,
            "targets": TARGETS,
            "host": HOST,
            "step": STEP,
            "now": current,
            "total": total,
            "config_changed_at": config_change_in_window,
        },
        separators=(",", ":"),
    )
    # Splice pre-encoded `rows` array into metadata JSON object without decoding rows.
    return (f'{{"rows":{rows_fragment},' + meta[1:]).encode("utf-8")


# ---------------------------------------------------------------------------
# Prometheus Metrics, CSV Export & HTTP Server
# ---------------------------------------------------------------------------

def _prom_escape(val: str) -> str:
    """Escape a string for Prometheus label values."""
    return val.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def metrics_text(now: int | None = None) -> bytes:
    """Render latest probe state in Prometheus text exposition format (0.0.4)."""
    current = int(time.time()) if now is None else now
    healthy = 1 if (last > 0 and (current - last) < STEP * 3) else 0
    values = _last_values
    if values is None and last > 0:
        with closing(open_db()) as db:
            latest_row = db.execute(
                "SELECT v FROM samples ORDER BY t DESC LIMIT 1"
            ).fetchone()
            if latest_row is not None:
                values = json.loads(latest_row[0])

    lines = [
        "# HELP leitungsmonitor_healthy 1 if latest sample is fresher than 3 intervals.",
        "# TYPE leitungsmonitor_healthy gauge",
        f"leitungsmonitor_healthy {healthy}",
        "# HELP leitungsmonitor_last_sample_timestamp_seconds Unix timestamp of latest sample.",
        "# TYPE leitungsmonitor_last_sample_timestamp_seconds gauge",
        f"leitungsmonitor_last_sample_timestamp_seconds {last}",
        "# HELP leitungsmonitor_collection_interval_seconds Configured probe interval in seconds.",
        "# TYPE leitungsmonitor_collection_interval_seconds gauge",
        f"leitungsmonitor_collection_interval_seconds {STEP}",
        "# HELP leitungsmonitor_config_changed_timestamp_seconds Timestamp of last target change over existing DB.",
        "# TYPE leitungsmonitor_config_changed_timestamp_seconds gauge",
        f"leitungsmonitor_config_changed_timestamp_seconds {_config_changed_at}",
    ]

    if values is not None and len(values) == len(TARGETS):
        lines.extend([
            "# HELP leitungsmonitor_target_up 1 if target status is OK, else 0.",
            "# TYPE leitungsmonitor_target_up gauge",
            "# HELP leitungsmonitor_target_degraded 1 if target has partial packet loss, else 0.",
            "# TYPE leitungsmonitor_target_degraded gauge",
            "# HELP leitungsmonitor_target_rtt_ms Latest round-trip or DNS query latency in ms.",
            "# TYPE leitungsmonitor_target_rtt_ms gauge",
            "# HELP leitungsmonitor_target_loss_percent Latest ICMP packet loss percentage.",
            "# TYPE leitungsmonitor_target_loss_percent gauge",
        ])
        for i, v in enumerate(values):
            status, ms, loss, _answer = v
            probe_type = "icmp" if i < 3 else "dns"
            lbl = (
                f'index="{i}",label="{_prom_escape(LABELS[i])}",'
                f'target="{_prom_escape(TARGETS[i])}",type="{probe_type}"'
            )
            lines.append(f"leitungsmonitor_target_up{{{lbl}}} {1 if status == 'OK' else 0}")
            lines.append(
                f"leitungsmonitor_target_degraded{{{lbl}}} {1 if status == 'Verlust' else 0}"
            )
            if ms is not None:
                lines.append(f"leitungsmonitor_target_rtt_ms{{{lbl}}} {ms}")
            if loss is not None:
                lines.append(f"leitungsmonitor_target_loss_percent{{{lbl}}} {loss}")

    return ("\n".join(lines) + "\n").encode("utf-8")


def _safe_csv_cell(value: Any) -> Any:
    """Prevent CSV formula injection when opening exports in Excel / LibreOffice."""
    if isinstance(value, str) and value.startswith(_CSV_FORMULA_PREFIXES):
        return f"'{value}"
    return value


def export(data: Sequence[Sequence[Any]]) -> bytes:
    """Serialize measurement rows to semicolon-delimited UTF-8 CSV (with BOM for Excel)."""
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow(["Zeit UTC", "Messpunkt", "Ziel", "AFTR", "Status", "ms", "Verlust %", "AAAA"])
    for t, values in data:
        iso_utc = datetime.fromtimestamp(t, timezone.utc).isoformat()
        for i, v in enumerate(values):
            row = [
                iso_utc,
                LABELS[i],
                TARGETS[i],
                HOST if i >= 3 else "",
                *(_safe_csv_cell(cell) for cell in v),
            ]
            writer.writerow(row)
    return buf.getvalue().encode("utf-8-sig")


def _read_page() -> bytes:
    """Return `index.html` bytes using an mtime+size cache."""
    global _page_cache
    st = PAGE.stat()
    cached = _page_cache
    if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
        return cached[2]
    content = PAGE.read_bytes()
    _page_cache = (st.st_mtime_ns, st.st_size, content)
    return content


def _parse_hours(query: str) -> tuple[int, int | None]:
    """Parse `?h=<hours>&since=<timestamp>` query parameters with safe defaults."""
    params = parse_qs(query)
    raw_h = params.get("h", ["1"])[0]
    hours = int(raw_h) if raw_h.isdigit() and int(raw_h) in ALLOWED_HOURS else 1

    raw_since = params.get("since", [None])[0]
    since: int | None = None
    if raw_since is not None and raw_since.isdigit():
        since = int(raw_since)
    return hours, since


class Handler(BaseHTTPRequestHandler):
    """Minimal thread-safe HTTP handler serving dashboard HTML, JSON API, CSV, metrics, and health."""

    _CSP = (
        "default-src 'none'; "
        "script-src 'unsafe-inline'; "
        "style-src 'unsafe-inline'; "
        "img-src 'self' data:; "
        "connect-src 'self'; "
        "base-uri 'none'; "
        "form-action 'none'; "
        "frame-ancestors 'none'"
    )

    def do_GET(self) -> None:
        Handler._serve(self, send_body=True)

    def do_HEAD(self) -> None:
        Handler._serve(self, send_body=False)

    @staticmethod
    def _serve(handler: BaseHTTPRequestHandler, *, send_body: bool) -> None:
        url = urlsplit(handler.path)
        code = 200
        extra_headers: list[tuple[str, str]] = []

        if url.path == "/":
            body = _read_page()
            mime = "text/html; charset=utf-8"
            extra_headers.append(("Content-Security-Policy", Handler._CSP))
        elif url.path == "/health":
            healthy = last > 0 and (time.time() - last) < STEP * 3
            code = 200 if healthy else 503
            body = str(last).encode("ascii")
            mime = "text/plain; charset=utf-8"
        elif url.path == "/metrics":
            body = metrics_text()
            mime = "text/plain; version=0.0.4; charset=utf-8"
        elif url.path in ("/data", "/messungen.csv"):
            now = int(time.time())
            hours, since = _parse_hours(url.query)
            if url.path == "/data":
                body = payload_json(hours, since=since, now=now)
                mime = "application/json; charset=utf-8"
            else:
                body = export(rows(hours, now=now))
                mime = "text/csv; charset=utf-8"
                extra_headers.append(
                    ("Content-Disposition", f'attachment; filename="messungen-{hours}h.csv"')
                )
        else:
            handler.send_error(404)
            return

        # Compress payloads >= 1 KB when the client advertises gzip support.
        req_headers = getattr(handler, "headers", None)
        accept_enc = req_headers.get("Accept-Encoding", "") if req_headers is not None else ""
        if len(body) >= 1024 and isinstance(accept_enc, str) and "gzip" in accept_enc.lower():
            body = gzip.compress(body, compresslevel=1)
            extra_headers.append(("Content-Encoding", "gzip"))
            extra_headers.append(("Vary", "Accept-Encoding"))

        handler.send_response(code)
        handler.send_header("Content-Type", mime)
        handler.send_header("Cache-Control", "no-store")
        handler.send_header("X-Content-Type-Options", "nosniff")
        handler.send_header("X-Frame-Options", "DENY")
        handler.send_header("Referrer-Policy", "no-referrer")
        for key, value in extra_headers:
            handler.send_header(key, value)
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()

        if send_body:
            try:
                handler.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                # Client aborted fetch or closed tab mid-transfer; safe to ignore.
                pass

    def log_message(self, fmt: str, *args: Any) -> None:
        """Suppress high-frequency HTTP 200 poll logs unless LOG_HTTP=1 or status >= 400."""
        status_arg = str(args[1]) if len(args) > 1 else ""
        if LOG_HTTP or (status_arg.isdigit() and int(status_arg) >= 400):
            super().log_message(fmt, *args)


def main() -> None:
    """Initialize SQLite WAL storage, start HTTP server, and run collector until stopped."""
    init_db()
    stop_event = Event()

    def _request_shutdown(signum: int, _frame: Any) -> None:
        stop_event.set()

    signal.signal(signal.SIGTERM, _request_shutdown)
    signal.signal(signal.SIGINT, _request_shutdown)

    server = ThreadingHTTPServer((BIND, PORT), Handler)
    http_thread = Thread(target=server.serve_forever, name="http-server", daemon=True)
    http_thread.start()
    try:
        collect(stop_event)
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
