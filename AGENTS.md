# AGENTS.md — Developer & AI Contributor Guide

## Project Overview

**Leitungsmonitor** is a self-contained, zero-dependency network quality monitor tailored for German **O₂ Cable connections using DS-Lite** (IPv6 native + IPv4-in-IPv6 CGNAT tunnel via an AFTR gateway).

Design philosophy:
- **Zero external Python or JS dependencies**: stdlib Python 3.10+ (`monitor.py`) + vanilla HTML/CSS/Canvas (`index.html`), relying only on system `ping`/`ping6` and `dig`.
- **Tiny footprint**: Runs 24/7 on Ubuntu/Linux servers, Raspberry Pi, or macOS (Docker or native) with minimal CPU, RAM, disk I/O, and network overhead.
- **German UI & domain terms**: User-facing strings, status codes (`OK`, `Verlust`, `Timeout`, `Keine Route`, `Messfehler`, `Kein AAAA`), and `README.md` are in German; code identifiers, docstrings, comments, and this guide are in English.

## File Map

- `monitor.py` — Backend daemon: config validation, parallel subprocess probes (`ping`/`ping6`/`dig`), SQLite WAL storage & `meta` target-change tracking, retention pruning, stateful `AlertTracker` webhooks, Prometheus `/metrics`, CSV exporter, and `ThreadingHTTPServer`.
- `index.html` — Single-file frontend dashboard: KPI cards (availability %, P95/max RTT, DS-Lite bottleneck correlation), 1-click O₂ support report copy, AFTR failover tracking, dark mode, HiDPI Canvas availability bars & pixel-bucketed 30-day latency chart with optional DNS overlay, filterable incident table, O(log N) hover tooltip, and `?since=` delta polling.
- `test_monitor.py` — Offline `unittest` suite covering parsers, canonical AAAA sorting, platform CLI flags, socket error classification, subprocess timeout `SIGINT` handling, CSV formula sanitization, 30-day/delta/gzip HTTP API, `/metrics`, `meta` target-change detection, `AlertTracker` offline recovery, and DB pruning.
- `Dockerfile`, `compose.yaml`, `compose.host.yaml` — Hardened non-root (`UID/GID 10001`) container image (`python:3.15-slim-trixie` + `iputils-ping` + `bind9-dnsutils`), IPv6 bridge Compose stack, and Linux localhost-bound `network_mode: host` fallback stack.
- `start.sh` — Ubuntu/Linux launcher performing IPv6 route & `accept_ra` preflight checks, automatic legacy volume UID permission migration, readiness polling, and bridge-IPv6 diagnostics.
- `Start.command` — Double-clickable macOS zsh launcher.
- `mkdocs.yml` & `docs/` — Comprehensive German GitHub Pages documentation site (`index.md`, `installation.md`, `diagnose.md`, `konfiguration.md`, `architektur.md`) plus interactive client-side dashboard preview (`docs/assets/demo.html`).
- `.github/workflows/ci.yml` & `.github/workflows/pages.yml` — Automated CI checks and GitHub Pages deployment via MkDocs Material.
- `LICENSE`, `CONTRIBUTING.md`, `SECURITY.md` — MIT license, personal-use project boundaries, and security disclosure policy.

## Data Model & Invariants (Keep Backward-Compatible!)

### SQLite Schema (`samples` and `meta`)

```sql
CREATE TABLE IF NOT EXISTS samples(t INTEGER PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
```

- `samples.t`: Unix epoch timestamp in seconds (`int`).
- `samples.v`: Compact JSON array of **5 positional measurement tuples**, matching `TARGETS` / `LABELS`:
  - Index `0`: `ROUTER` (`FRITZ!Box`) — ICMP ping
  - Index `1`: `PING4` (`Internet IPv4`, default `1.1.1.1`) — ICMP ping
  - Index `2`: `PING6` (`Internet IPv6`, default `2606:4700:4700::1111`) — ICMP ping
  - Index `3`: `DNS1` (`AFTR · DNS 1`, default `2a01:c30::531`) — DNS `AAAA` query for `HOST`
  - Index `4`: `DNS2` (`AFTR · DNS 2`, default `2a01:c30::530`) — DNS `AAAA` query for `HOST`
- Each of the 5 elements is `[status, ms, loss, answer]`:
  - `status` (`str`): `"OK"`, `"Verlust"`, `"Timeout"`, `"Keine Route"`, `"Messfehler"`, `"Kein AAAA"`, or DNS RCODE (`"SERVFAIL"`, `"NXDOMAIN"`, `"REFUSED"`, etc.).
  - `ms` (`float | int | None`): Mean RTT in ms for answered pings, query time in ms for DNS, or `None` when unanswered.
  - `loss` (`int | None`): Packet loss percentage (`0`, `33`, `67`, `100`) for ICMP probes (`None` for local error/no route and for DNS probes).
  - `answer` (`str`): Canonicalized, deduplicated, sorted space-separated `AAAA` IPv6 addresses for DNS probes (`""` for ICMP probes). Sorting prevents round-robin DNS order shuffling from triggering false AFTR failover events.
- `meta`: Stores `config` (canonical JSON of `TARGETS` + `HOST`), `prev_config`, and `config_changed_at` (epoch seconds when config changed over a non-empty `samples` table).

> **Important:** Do not alter column names or the 5-tuple array layout in `samples.v` without migrating existing `/data/monitor.db` Docker volumes (`messdaten`).

### HTTP Endpoints & Incremental Delta Polling

- `GET /` — Dashboard HTML (`Content-Security-Policy` locked down).
- `GET /data?h=<1|6|24|168|720>[&since=<unix_ts>]` — Time-series JSON:
  ```json
  {
    "rows": [[1700000000, [["OK", 1.2, 0, ""], ...]]],
    "labels": ["FRITZ!Box", "Internet IPv4", "Internet IPv6", "AFTR · DNS 1", "AFTR · DNS 2"],
    "targets": ["10.10.10.1", "1.1.1.1", "2606:4700:4700::1111", "2a01:c30::531", "2a01:c30::530"],
    "host": "b-vulk.bsr.telefonica.de",
    "step": 15,
    "now": 1700000015,
    "total": 240,
    "config_changed_at": 0
  }
  ```
  - `payload_json()` splices pre-serialized `samples.v` JSON strings directly into `"rows"` without decoding up to 172,800 rows (30 days).
  - When `since` is supplied, `"rows"` contains only samples with `t > since` inside `[now - h*3600, now]`, while `"total"` always reports total count in `[now - h*3600, now]`. The frontend verifies `merged.length === total` and self-heals with a full reload on mismatch.
- `GET /messungen.csv?h=<1|6|24|168|720>` — Semicolon-delimited UTF-8-BOM CSV with spreadsheet formula-injection escaping.
- `GET /metrics` — Prometheus text exposition format (`0.0.4`), served from in-memory `_last_values` with zero SQLite queries during live operation.
- `GET /health` & `HEAD /health` — `200` if `last > 0` and `(now - last) < 3 * STEP`, else `503`.

## Platform, Container & Networking Quirks

1. **macOS `ping6` vs Linux `iputils-ping` (`_ping_args`)**:
   - Linux `iputils-ping` handles both IPv4 and IPv6 via `ping` and takes `-W <seconds>`.
   - macOS IPv4 `ping` takes `-W <milliseconds>` (`1500`).
   - macOS BSD `ping6` has **no** `-W <waittime>` option (`-W` is a boolean flag for old-draft ICMPv6 Node Information queries!). Never add `-W <num>` to `ping6` on `darwin`.
2. **Non-Root Container ICMP (`UID/GID 10001`)**:
   - `Dockerfile` runs as `10001:10001` (`monitor`), and `compose.yaml` sets `net.ipv4.ping_group_range=0 2147483647` (which Linux uses for **both** IPv4 `IPPROTO_ICMP` and IPv6 `IPPROTO_ICMPV6` datagram echo sockets) so `ping` works under `no-new-privileges:true` without root privileges.
   - `start.sh` and `Start.command` migrate any legacy `root`-owned `/data` files before startup, falling back to `chmod` if `CAP_CHOWN` is dropped by `cap_drop: [ALL]`.
3. **Subprocess Timeout Flushing (`command`)**:
   - `command()` sends `SIGINT` (0.3s grace) before `SIGKILL` on timeout so `ping`/`ping6` flushes partial echo replies instead of losing stdio buffers.
4. **Zero-Packet IPv6 Route Pre-Check (`sample`)**:
   - Calling `connect((ip, 53))` on an `AF_INET6` `SOCK_DGRAM` socket transmits zero packets; it performs a synchronous kernel route/source-address check so unrouted containers fail immediately with `"Keine Route"`.
5. **Unit Test `Handler` Mocking**:
   - `Handler.do_GET` / `do_HEAD` route through static method `Handler._serve(self, ...)` and type-check `headers.get("Accept-Encoding")` with `isinstance(..., str)` so unit tests can invoke `Handler.do_GET(Mock(path=..., wfile=BytesIO()))` directly without starting a socket server.

## Verification Commands

Always run all checks with warnings elevated to errors before finishing changes:

```sh
python3 -W error -m unittest -v
bash -n start.sh
zsh -n Start.command
```
