# Contributing to Leitungsmonitor

## Personal Project Scope

**Leitungsmonitor** was built for a very specific **personal use case**: diagnosing recurring packet loss, latency spikes, DNS hiccups, and DS-Lite / AFTR tunnel bottlenecks on my own **O₂ Cable internet connection behind a FRITZ!Box**.

The repository is published as open source (MIT) so the methodology is transparent and anyone dealing with the same O₂ Cable / DS-Lite symptoms can use or adapt it. Because it is a personal diagnostic tool rather than a general-purpose monitoring suite:

- **In scope:** Bug fixes, security hardening, resource efficiency improvements, documentation clarity, and reliability fixes for Linux/Ubuntu, macOS, and Docker.
- **Out of scope:** External Python/JS dependencies, multi-tenant user accounts, cloud SaaS integrations, router web-scraping / TR-064 credential storage, or broad multi-ISP feature bloat.
- **Non-affiliation:** This project is completely independent and is not affiliated with, endorsed by, or supported by Telefónica Germany (O₂) or AVM (FRITZ!Box).

## Development Constraints

1. **Zero external runtime dependencies:**
   - Backend (`monitor.py`): Python 3.10+ standard library only, invoking system `ping` / `ping6` and `dig`.
   - Frontend (`index.html`): Single self-contained HTML file with vanilla CSS and JavaScript.
2. **Backward-compatible SQLite storage:**
   - Keep `samples(t INTEGER PRIMARY KEY, v TEXT)` and the 5-element positional measurement array intact so existing `messdaten` Docker volumes continue working without data loss.
3. **Language convention:**
   - User-facing dashboard strings, status codes (`OK`, `Verlust`, `Timeout`, `Keine Route`, `Messfehler`, `Kein AAAA`), `README.md`, and `docs/` are in **German**.
   - Code identifiers, docstrings, comments, and `AGENTS.md` are in **English**.

## Verification Before Submitting Changes

Run the offline verification checks locally:

```sh
python3 -W error -m unittest -v
python3 -m py_compile monitor.py test_monitor.py
bash -n start.sh
zsh -n Start.command
```

If you edit `docs/` or `mkdocs.yml` and have `mkdocs-material` installed locally, verify strict documentation builds with:

```sh
mkdocs build --strict
```

See `AGENTS.md` for full architectural details and platform quirks.
