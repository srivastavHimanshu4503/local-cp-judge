# Changelog

All notable changes to **Local CP Judge** are documented here.

## [1.4.0] - 2026-12-21
### Added
- **Custom CP Snippet Library** (`d1a66d2`): Per-user isolated `snippets.json` storage, CSRF-protected `GET/POST/PUT/DELETE /api/snippets` API, language-filtered `+ Snippet` dropdown, **Manage My Snippets…** modal (search, language filter pills, create/edit/delete, JSON import/export), and `Ctrl+K` shortcut.
- **Operational Readiness (Phase 1)**:
  - Canonical `app.__version__ = "1.4.0"`
  - FastAPI `lifespan` startup/shutdown hook (purges expired/revoked `auth_sessions` rows, cleans stale `build/` scratch dirs >24h and abandoned anonymous `u_*` guest dirs >30d)
  - Zero-subprocess `GET /healthz`, SQLite + workspace + cached toolchain `GET /readyz`, and 30s TTL cache on `check_toolchains` (`?refresh=1` bypass)
  - `X-Request-ID` correlation header and structured latency logging (`>= 400` or `>= 2000ms`)
  - Bounded `asyncio.Semaphore` concurrency gate (`max_concurrent_runs` in `config.json`, default `2`) across judge SSE, custom run, and stress tests
  - `offline_mode` config flag & centralized `app/core/http_client.py` with retry/backoff
  - `launch_desktop.py` updated to poll `/healthz`
- **Testing & Quality Gates (Phase 2)**:
  - `pyproject.toml` (`pytest`, `ruff`, `mypy`) + `local-cp-judge/requirements-dev.txt`
  - Offline deterministic `local-cp-judge/tests/` suite (`comparator`, `parser`, `importers`, `runner`, `core_ops`)
  - GitHub Actions CI updated with `ruff check` and `pytest tests -m "not live" --cov=app`
- **Architecture & Frontend Hardening (Phases 3–4)**:
  - Extracted modular `app/routers/system.py` router using DI callables (zero URL/schema changes)
  - Added shared `window.apiFetch` helper with `AbortController` timeout and replaced silent empty `catch {}` blocks in session/CSRF helpers with structured debug logging
  - Suppressed expected synthetic traceback noise inside `test_security_owasp.py`

### Fixed
- Resolved latent `F821` undefined `Any` annotations, `B023` loop-variable closure binding in `app/main.py`, unused imports/variables, and `zip(..., strict=True)` in `app/practice.py`.

## [1.3.0] - 2026-12-21
- **Stress Testing UI Upgrades** (`35f61e7`): Seeded custom generator editor (`gen.py`/`gen.cpp`/`Gen.java`, `argv[1]`), full-file disk diff (fixing 500-byte preview truncation), reference-less custom checker & interactive stress testing, Replay Seed, and interaction transcript panel.
- **UI Polish** (`a15fb93`): Interactive modal toolbar alignment, dark/light transcript & generator badge contrast, and `1280×720` console tab spacing.

## [1.2.0] - 2026-12-21
- **AtCoder & CodeChef Importers** (`e4bfa15`): Token-gated bookmarklet + Paste HTML/Text parsers with `.lang-ja` stripping, platform URL normalization, and CORS/PNA tests.
- **Interactive Problem Support** (`ce85aa3`): Bidirectional relay-thread interactor runner (`standard` & `domjudge`), deadlock/idleness `TLE`, `WA`-over-`BrokenPipeError` precedence, bounded `I→S`/`S→I` transcript panel.

## [1.1.0] - 2026-12-21
- **Topic & SM-2 Analytics Dashboard** (`543866f`): Offline `GET /api/analytics` + Checklist modal Analytics tab + cross-user isolation tests.
- Upgraded CI GitHub Actions to Node 24-compatible major versions (`cf6ee52`).

## [1.0.0] - 2026-12-19
- OWASP A01–A10 hardening, offline vendored assets with SRI, custom checkers (`standard` & `domjudge`), SM-2 review queue, cross-platform launchers (`run.bat`/`run.sh`/`launch_desktop.py`), portable release packager, and dual-OS CI.
