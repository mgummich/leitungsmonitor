# Security Policy

## Security Model & Intended Deployment

Leitungsmonitor is a **personal local-network diagnostic tool** designed to run inside a hardened Docker container (or natively on localhost) within a trusted home network:

- **No authentication by design:** The web dashboard (`index.html`), JSON API (`/data`), CSV export (`/messungen.csv`), and Prometheus metrics (`/metrics`) do **not** implement user authentication.
- **Strict localhost binding (`127.0.0.1:8787`):** Both `compose.yaml` (`ports: ["127.0.0.1:8787:8787"]`) and `compose.host.yaml` (`BIND: "127.0.0.1"`) bind exclusively to the loopback interface. **Never expose port `8787` directly to the public internet or untrusted networks.** Use SSH port forwarding (`ssh -L 8787:127.0.0.1:8787 user@host`) for remote access.
- **No router credentials:** The tool performs standard ICMP echo requests and DNS `AAAA` queries only; it never stores or uses FRITZ!Box or O₂ credentials.
- **Hardened runtime:**
  - Non-root container execution (`UID/GID 10001`).
  - Read-only root filesystem (`read_only: true`), `cap_drop: [ALL]`, and `no-new-privileges:true`.
  - Strict input validation on IP literals, RFC 1123 hostnames, and HTTP(S) webhook URLs (preventing CLI argument injection and `file://` SSRF).
  - Strict `Content-Security-Policy` headers and spreadsheet formula-injection escaping in CSV exports.

## Reporting a Vulnerability

If you discover a security issue (e.g., command injection, XSS/CSP bypass, SSRF, or container privilege escalation), please open a GitHub Security Advisory on the repository (or contact the maintainer privately via GitHub) with minimal reproduction steps before disclosing it publicly.
