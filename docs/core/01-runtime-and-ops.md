# 01 — Runtime and operations

> How to run, test, and operate OQB2 on the host it actually lives on. Read this before running any command. The safety NEVER/ALWAYS list is in [`.cursor/rules/safety-ops.mdc`](../../.cursor/rules/safety-ops.mdc).

## The environment you are in

| Fact | Value |
|---|---|
| OS | Windows (PowerShell shell) |
| Repo | `D:\oqb2` (git, branch `main`) |
| Interpreter | System Python 3.14 — `C:\Users\admin\AppData\Local\Programs\Python\Python314\python.exe`. **No virtualenv exists**; `venv/` and `.venv/` are absent. `python` on PATH is the right one. Do not conclude deps are missing because a venv is absent. |
| Dependencies | `requirements.txt` installed into system Python. `pytest` is **not** installed; tests use `unittest`. |
| Database | One MariaDB database (`DB_NAME` from `.env`) — **live production data**. There is no test database. |
| Data roots | `SOURCE_PATH=D:\oqb_data\Source` (question assets), `STORAGE_PATH=D:\oqb_data\Storage` (Shared / System / User). Both from `.env`. |
| Dev server | `python run.py` from `D:\oqb2` → Flask server on `0.0.0.0:5000`. **Reloader on, threaded, interactive debugger off** (`debug=True, use_debugger=False, threaded=True` in `run.py`). One process and one worker: System Settings, the SSE cancel registry, and the Word COM lock stay in-process, and preview-image requests overlap. Windows starts it at boot with the scheduled task **OQB2 Server**, including before anyone signs in. A `dev-server.bat` window may still be the listener until the next boot. Do not pass `use_debugger=True`: `/console` is a code-execution shell, and this process is reachable from the internet through the reverse proxy. |
| External binaries | Microsoft Word (COM, required for DOC merge / PDF / DOC thumbnails), pandoc (MD → docx), Tesseract (optional OCR). |

## Live vs disposable

| Resource | Live? | Notes |
|---|---|---|
| MariaDB `DB_NAME` | **Live** | Only database. Every `create_app()` call connects and runs boot patches. |
| `D:\oqb_data\Source` | **Live** | Teachers' question library. Ingest is additive; `sync --no-dry-run` deletes DB rows for missing files. |
| `D:\oqb_data\Storage\User\<name>\generated` | **Live** | Users' generated documents; rows in `generated_files`. |
| `D:\oqb_data\Storage\System\` | Semi-disposable | Caches (DOC thumbnails), PDF Import + Toolbox staging. Safe to clear when no job is running; thumbnails regenerate lazily. |
| `output/` in repo | Legacy | Fallback for pre-migration generated files; gitignored. |
| `/tmp`-style scratch | Disposable | Use `$env:TEMP` for throwaway scripts; never write scratch files into the repo. |

## Running things

```powershell
cd D:\oqb2

# Dev server (the boot task normally already has it; do not start a second one on :5000)
python run.py

# Tests (unittest; fast; no network)
python -m unittest discover -s tests
python -m unittest tests.test_sorting -v          # one module
python -m unittest tests.test_hierarchy -v        # QNO grammar / sort / render plan / grouping / split-box (no live DB)
python -m unittest tests.test_question_combine -v # WHOLE filenames, combine planner, whole_source_crops (no live DB)

# CLI
python cli.py ingest                              # additive scan of SOURCE_PATH into the live DB
python cli.py ingest --source-path "D:\other"
python cli.py sync                                # DRY RUN: list orphaned DB rows (safe)
python cli.py sync --no-dry-run [--force]         # DELETES orphaned rows - only when the user asks
python cli.py migrate-storage --dry-run           # storage tree migration preview (idempotent)
python cli.py set-block-end <block_qid> <end|none> # DRY RUN: parts a shared-block end would move
python cli.py set-block-end --from-csv ends.csv   # DRY RUN for block_qid,end_part rows; --no-dry-run applies (only on request)
```

Test caveats:
- `tests/test_llm_client.py` calls `create_app()` in `setUp`, which **connects to the live DB and runs boot patches**. Prefer not to run it casually; run targeted modules instead.
- `tests/test_hierarchy.py` is pure logic (no `create_app()`). Use it when changing QNO grammar, `resolve_render_plan`, dashboard grouping, or split-box labels.
- `tests/test_question_combine.py` is pure logic (no `create_app()`). Use it when changing Combine modes, `collapse_maximal_stems`, WHOLE filenames, or `whole_source_crops`.
- Tests import `app.*` directly; run from the repo root so `app` is importable.
- There is no coverage tooling or CI. Add a `tests/test_<module>.py` with the change when you touch pure logic (sorting, parsers, layout helpers, prompt builders).
- DB-backed tests (`tests/dbcase.py` → `test_scope_gaps.py`, `test_schema_patches.py`) run **only** when `OQB_TEST_DB_GUARD=oqb_sso_test` and `DB_NAME=oqb_sso_test` are set by the SMS worktree launcher (`tools/run_tests.py`, outside this repo). They check both values and `SELECT DATABASE()` before dropping or creating anything, and skip otherwise — so on this host, with the live `.env`, they always skip. Never point them at another database.
- SMS sign-in tests: the official SMS contract fixtures are a byte copy in `tests/fixtures/sms/` (`cases.json`, tokens, snapshots, **contract-test** keys including private ones — public on purpose, dev / CI only, never trusted in production; `.gitattributes` keeps them byte-exact). `tests/test_sms_fixtures.py` runs all 31 cases (`test_case_<name>`) against OQB's verifier with the clock frozen to each `verify_at` (`app/sms_clock.frozen`); `tests/test_sms_routes_fixtures.py` and `tests/test_sms_acceptance.py` run the token cases through `POST /sso/sms` on the test DB, `tests/test_sms_feed.py` runs the 8 snapshot cases in order through `POST /api/sms/directory`, and `tests/test_sms_workshop_window.py` rehearses the contract 2a test window with the fixture workshop stand-in key. Tests never fetch JWKS (`dbcase` stubs the fetcher). DB route tests sign clients in with `dbcase.sign_in` (writes the `oqb_auth` session marker) and `FreshGClient` sends the CSRF token on POSTs automatically; `tests/test_csrf_routes.py` turns that off.
- `scripts/sms_contract_mint.py --key <private.pem> --kid <kid> --iss <issuer> --purpose handoff|snapshot --claims claims.json [--now N] [--lifetime S] [--out file]` mints a token for manual tests (no app import, no DB). It refuses an issuer that does not end in `.invalid` unless `--allow-issuer` is given.

## Boot side effects of `create_app()`

Anything that imports and calls `create_app()` (server, `init_db.py`, `cli.py`, `test_llm_client`) will, in order:

1. `load_dotenv(.env, override=True)` and build the DB URI.
2. `ensure_storage_tree()` — creates `Shared/ System/ User/` dirs if missing.
3. Mark stale `generated_files` rows (`pending`/`generating`) as `failed`.
4. Run idempotent schema patches (`CREATE TABLE ... checkfirst`, `INFORMATION_SCHEMA`-guarded `ALTER TABLE`) — see [03-data-model-and-migrations.md](03-data-model-and-migrations.md). The `users` account-state patch and the SMS sign-in tables (`app/sso_schema.py`) run first, before the storage tree, and set `SMS_SCHEMA_READY`; then `sms_trust.seed_defaults()` inserts the live / workshop trust entries if absent (no key is ever pinned automatically).
5. `ai_prompts.ensure_seeded()` — insert built-in prompt variant rows if missing.
6. `subject_snapshot.ensure_baselines()` — insert one `baseline` restore point for any subject that has none (no-op once every subject has a point).
7. `settings.load_all(app)` — overlay DB-backed tunables onto `app.config`.

All steps swallow exceptions so the app boots on a broken DB; you will see fallbacks, not crashes.

## Scripts at the repo root

| Script | Status | Run it? |
|---|---|---|
| `run.py` | current | Yes (if not already running) |
| `cli.py` | current | `ingest` / `sync` (dry) / `set-block-end` (dry) are safe; `sync --no-dry-run`, `migrate-storage --no-dry-run` and `set-block-end --no-dry-run` only on request |
| `init_db.py` | current bootstrap | **Never on the live DB.** Creates tables (no-op if present) and, if `subjects` is empty, seeds subjects + `admin/admin123` + sample topics. |
| `test_db.py` | diagnostic | Read-only connectivity check using `.env` |
| `debug_env.py` | leftover | **Do not run** — prints `.env` values and contains a hardcoded password. Pending deletion (see STATUS). |
| `migrate_versions.py`, `migrate_starring.py`, `migrate_md_format.py` | historical one-offs | No — superseded by boot patches |
| `import_dse_p2.py`, `tag_topics.py` | historical one-off data scripts with hardcoded `Q:\Temp` paths | No |
| `oqb.bat`, `scripts/oqb-server.ps1` | operator console and boot supervisor | Not from an agent session. `Status` / `Health` / `Logs` are read-only. Start, stop, restart, install, and remove change the live site or boot. |
| `dev-server.bat`, `quickstart.bat` | human helpers | Not from an agent session. Do not run `dev-server.bat` while the boot task is already serving port 5000. |

## Boot start and the operator console

The scheduled task **OQB2 Server** starts the site about 15 seconds after Windows boots, whether or not anyone is signed in. The task runs `scripts/oqb-server.ps1 -Command Serve` as the Windows account that installed it, with no window (a window cannot exist at the sign-in screen). The supervisor waits until MariaDB accepts TCP connections (up to two minutes; this host's `mysql` service is Automatic), then runs `python -u run.py` — reloader on, interactive debugger off, same as a terminal. If that process exits, the supervisor starts it again after a few seconds. If port 5000 is already taken, the supervisor logs that and exits. It does not start a second server.

Word runs in the same Windows session as the server. The task's process is in **session 0** (the non-interactive session, because it can start before sign-in), and hidden Word started from there is unreliable: on 2026-12-03 `Documents.Open` returned nothing for every file for minutes at a time (thumbnails, Generate IMG), while the same file opened at once from the signed-in console session. Microsoft does not support Office automation outside an interactive session. Moving the server into the signed-in session (for example a task trigger "at log on" with "Run only when user is logged on") is the user's call, because it means a restart and no site before sign-in. See [../modules/doc-format.md](../modules/doc-format.md) gotcha 19.

`oqb.bat` (desktop shortcut **OQB Server**) opens the operator console:

| Choice | What it does |
|---|---|
| Status | Boot task, listener pid, what started it, uptime, login-page health, database port, log path |
| Check health | `GET http://127.0.0.1:5000/login` plus a TCP check of `DB_HOST` port 3306. No sign-in. |
| View / follow log | `STORAGE_PATH\System\logs\oqb-server.log` (rotated at 10 MB, three older files). Not a cache. The supervisor appends it with the file shared, so the console can write a line while the server is running. |
| Start | Starts the boot task, or a this-sign-in-only process if the task is missing. Refuses when port 5000 is taken. |
| Stop | Stops the site until the next reboot or a manual start. Asks first. The boot task stays installed. |
| Restart | Stop then start. Asks first. Short outage for LAN users. |
| Install or repair | Registers the boot task. Can store the Windows password in Task Scheduler so Word has a fuller profile. The password is not written into the repo. |
| Remove | Deletes the boot task so the next boot does not start the server. |

Read-only check, safe while users are on the site: `powershell -NoProfile -ExecutionPolicy Bypass -File D:\oqb2\scripts\oqb-server.ps1 -Command Status`

Word and PDF run inside this process. Before anyone is signed in, the process has no interactive desktop, and Microsoft Word sometimes fails there. If a signed-out PDF export fails, open the console, choose **Install or repair**, and store the Windows password. Do not put that password in a file. The stored password is used the next time the server starts, not by the process that is already running.

Agents do not start, stop, restart, install, or remove the task unless the user asked to operate the server. That includes `oqb.bat`, `Stop-ScheduledTask`, and `Start-ScheduledTask`.

## Deployment shape

Single Flask process (reloader on, threaded, interactive debugger off) behind the LAN, and — when the operator publishes it — a reverse proxy. Threading overlaps requests inside that one process. The proxy must send `X-Real-IP` or append `X-Forwarded-For`, and `proxy_buffering off` for SSE. Login throttling trusts that client IP only from `TRUSTED_PROXIES` (see [02-auth-and-permissions.md](02-auth-and-permissions.md)). Production guidance (in [`docs/manuals/ADMIN_GUIDE.md`](../manuals/ADMIN_GUIDE.md)): keep the debugger off, strong `SECRET_KEY`, a WSGI server with **one worker** (hot-reload of System Settings, the SSE cancel registry, and the Word COM lock are all in-process), regular DB + `Storage` backups.

Sessions and CSRF (from the SMS sign-in branch, [ADR-018](../decisions/ADR-018-sessions-csrf-and-headers.md)): the cookies are `oqb_session` / `oqb_remember`, so merging that branch signs **everyone** out once (announce it). With `PUBLIC_ORIGIN=https://…`, `SESSION_COOKIE_SECURE=auto` makes the cookies `Secure` — plain-HTTP LAN access (`http://host:5000`) then cannot stay signed in, so move LAN users to the HTTPS name first or set `SESSION_COOKIE_SECURE=false` for the transition. HTTPS / HSTS are the reverse proxy's job (OQB sends no `Strict-Transport-Security`). Every POST needs the CSRF token; deploy with `CSRF_MODE=report`, grep the server log for `csrf_failed` per endpoint for a few days, then set `enforce` (Admin → System Settings → Sign-in and sessions). Runbook: [../manuals/SMS_SSO_DEPLOYMENT.md](../manuals/SMS_SSO_DEPLOYMENT.md).

## Backups and recovery (do not touch prod to "fix" things)

- Bad tag / topic / chapter edits in one subject: the user restores a point from **Admin → Restore Points** (per subject, previewed, undoable). This is the first answer to "can we roll back MATC?"; a full dump is for everything else. MariaDB's binary log is **off** on this host, so there is no point-in-time recovery. See [../modules/subject-snapshots.md](../modules/subject-snapshots.md).
- DB: `mysqldump` of `DB_NAME`; restore into a **new** database name and point a copy of `.env` at it if you need to experiment.
- Files: `SOURCE_PATH` and `STORAGE_PATH` are plain trees; copy them.
- If a boot patch or script misbehaved: stop, report, and let the user restore from backup. Do not attempt schema rollbacks by hand against the live DB.
- Word COM stuck: there is **no enforced per-job watchdog** (`WORD_COM_TIMEOUT` is registered but unused); `word_session` cleans up its own `WINWORD.EXE` on exit, and a wedged instance is ended by the user from Task Manager. Never kill the Flask server PID to "reset" Word.

## Scenario to keep in mind

The dev server is the production instance for a school department on the LAN (request logs show other machines' IPs), started at boot by the task **OQB2 Server**. An agent that "restarts the server to pick up changes" or runs `init_db.py` "to make sure tables exist" would be acting on live data with real users connected. Flask's debug reloader already picks up Python changes; templates reload on request. There is nothing to restart.

The reloader has a sharp edge: `run.py` calls `create_app()` at import, and if the reloaded child fails to import (e.g. a model that uses `MEDIUMTEXT` saved one edit before `from sqlalchemy.dialects.mysql import MEDIUMTEXT` was added — this happened on 2026-10-06), Werkzeug **exits instead of waiting for the next save**. The boot supervisor (or `dev-server.bat`, if that window is the parent) starts `run.py` again after a few seconds, and a still-broken import fails again. Fix the file; do not kill or restart the server yourself. Add imports first, then the code that uses them; write new modules completely before anything imports them; and after editing an imported module, check `python -m py_compile <file>` and `scripts/oqb-server.ps1 -Command Status` (or the terminal tail, when the server is still the `dev-server.bat` window).
